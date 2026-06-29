from __future__ import annotations

import base64
import json
import os
import random
import re
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError, sync_playwright

try:
    from fontTools.ttLib import TTFont
except Exception:
    TTFont = None

from .amap import (
    build_session,
    geocode_address,
    get_amap_nearby_pois,
    get_transit_route_with_process,
    get_walking_route_with_process,
)
from .config import (
    AMAP_API_KEY_ENV,
    ARTIFACTS_DIR,
    POI_OUTPUT_FILE,
    SCRAPE_58_START_URL,
    STREAM_OUTPUT_FILE,
    TARGET_PLACE,
    env_flag,
)
from .excel_writer import StreamingExcelWriter
from .utils import clean_text, needs_manual_intervention, random_wait, safe_screenshot, wait_for_manual_resume


BRAND_APARTMENT_KEYWORDS_58 = (
    "品牌公寓",
    "相寓",
    "自如",
    "泊寓",
    "冠寓",
    "魔方公寓",
    "安歆公寓",
    "朗诗寓",
)


def decode_58_font(page_source: str, raw_value: str) -> str:
    if not raw_value or TTFont is None:
        return raw_value
    matched = re.findall(r"charset=utf-8;base64,(.*?)'\)", page_source)
    if not matched:
        return raw_value
    try:
        font = TTFont(BytesIO(base64.decodebytes(matched[0].encode())))
        cmap = font["cmap"].tables[0].ttFont.tables["cmap"].tables[0].cmap
        decoded: list[str] = []
        for char in raw_value:
            codepoint = ord(char)
            if codepoint in cmap:
                glyph_name = cmap[codepoint]
                decoded.append(str(int(glyph_name[-2:]) - 1))
            else:
                decoded.append(char)
        return "".join(decoded)
    except Exception:
        return raw_value


def parse_price_any(text: str) -> int | None:
    match = re.search(r"(\d+(?:\.\d+)?)\s*元/月", text)
    if match:
        return int(float(match.group(1)))
    match = re.search(r"月租\s*[:：]?\s*(\d+(?:\.\d+)?)", text)
    return int(float(match.group(1))) if match else None


def normalize_label(label: str) -> str:
    label = clean_text(label).strip("：: ")
    label = re.sub(r"\s+", "", label)
    return label[:40]


def is_bad_detail_address(value) -> bool:
    text = clean_text(value)
    if len(text) < 3:
        return True
    bad_markers = (
        "中介费",
        "服务费",
        "押金",
        "租金",
        "付款",
        "月付",
        "季付",
        "半年付",
        "年付",
        "元",
        "电话",
        "联系",
        "查看地图",
    )
    return any(marker in text for marker in bad_markers)


def set_display_field(row: dict, label: str, value) -> None:
    label = normalize_label(label)
    value = clean_text(value)
    if not label or not value:
        return
    if label == "详细地址" and is_bad_detail_address(value):
        return
    current = clean_text(row.get(label))
    if not current or (label == "详细地址" and is_bad_detail_address(current)):
        row[label] = value


def add_display_pairs(row: dict, text: str) -> None:
    lines = [clean_text(line) for line in text.splitlines() if clean_text(line)]
    for idx, line in enumerate(lines[:-1]):
        label = normalize_label(line)
        if label in {"租赁方式", "房屋类型", "付款方式", "所属小区", "详细地址", "区域", "商圈", "联系人"}:
            set_display_field(row, label, lines[idx + 1])
    for line in lines:
        if "：" in line:
            label, value = line.split("：", 1)
        elif ":" in line:
            label, value = line.split(":", 1)
        else:
            continue
        if len(normalize_label(label)) <= 20:
            set_display_field(row, label, value)


def parse_json4fe_fields(page_source: str, row: dict) -> None:
    match = re.search(r"____json4fe\s*=\s*(\{.*?\});\s*____json4fe\.modules", page_source, re.S)
    if not match:
        return
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError:
        return

    if payload.get("linkman"):
        row["contact_name"] = clean_text(payload.get("linkman"))
    if payload.get("infoid"):
        row["infoid"] = clean_text(str(payload.get("infoid")))
    if payload.get("houseId"):
        row["house_id"] = clean_text(str(payload.get("houseId")))

    xiaoqu = payload.get("xiaoqu") or {}
    if isinstance(xiaoqu, dict):
        if xiaoqu.get("name"):
            row["xiaoqu_name"] = clean_text(xiaoqu.get("name"))
            set_display_field(row, "所属小区", xiaoqu.get("name"))
        if xiaoqu.get("dizhi"):
            row["xiaoqu_address"] = clean_text(xiaoqu.get("dizhi"))
            set_display_field(row, "详细地址", xiaoqu.get("dizhi"))
        if xiaoqu.get("lon") is not None:
            row["xiaoqu_lon"] = xiaoqu.get("lon")
        if xiaoqu.get("lat") is not None:
            row["xiaoqu_lat"] = xiaoqu.get("lat")


def parse_dfs_valid_info(page, row: dict) -> None:
    try:
        data = page.evaluate(
            """() => {
                const root = document.querySelector('.main-wrap') || document.body;
                const result = { pairs: {}, contacts: [], images: [] };
                const clean = (value) => (value || '').replace(/\\s+/g, ' ').trim();
                const put = (label, value) => {
                    label = clean(label).replace(/[：: ]+$/g, '');
                    value = clean(value);
                    if (!label || !value || value === label) return;
                    if (label.length > 30 || value.length > 1200) return;
                    if (!result.pairs[label]) result.pairs[label] = value;
                };
                const nodes = root.querySelectorAll('*');
                for (const el of nodes) {
                    const text = clean(el.innerText || el.textContent || '');
                    if (!text) continue;
                    const spans = Array.from(el.querySelectorAll(':scope > span'));
                    if (spans.length >= 2) put(spans[0].innerText, spans.slice(1).map((x) => x.innerText).join(' '));
                    if (/agent-name/.test(el.className || '')) {
                        result.contacts.push(text.replace(/手机已认证/g, '').trim());
                    }
                    if (el.tagName === 'IMG') {
                        const src = el.currentSrc || el.src || '';
                        if (src && !result.images.includes(src)) result.images.push(src);
                    }
                }
                return result;
            }"""
        )
    except PlaywrightError:
        return

    for label, value in (data.get("pairs") or {}).items():
        set_display_field(row, label, value)
    contacts = [clean_text(item) for item in data.get("contacts", []) if clean_text(item)]
    images = [clean_text(item) for item in data.get("images", []) if clean_text(item)]
    if contacts:
        row["contact_action"] = "、".join(dict.fromkeys(contacts))
    if images:
        row["image_urls"] = " | ".join(images[:30])
    row["dfs_all_valid_info"] = json.dumps(data, ensure_ascii=False)


def collect_58_detail_links(page) -> list[str]:
    hrefs: list[str] = []
    for anchor in page.locator("a").all():
        href = anchor.get_attribute("href") or ""
        if href and re.search(r"/(chuzu|hezu)/\d+x\.shtml", href):
            hrefs.append(urljoin(page.url, href))
    return list(dict.fromkeys(hrefs))


def build_58_page_url(list_url: str, page_no: int) -> str:
    if page_no <= 1:
        return list_url
    return f"{list_url.rstrip('/')}/pn{page_no}/"


def build_address_query(row: dict) -> str:
    parts = []
    city = os.getenv("SCRAPE_CITY_NAME", "").strip()
    if city:
        parts.append(f"{city}市")
    for key in ("详细地址", "所属小区", "区域", "商圈", "title"):
        text = clean_text(row.get(key))
        if text and text not in parts:
            parts.append(text)
    return " ".join(parts)


def to_float(value) -> float | None:
    text = clean_text(value)
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def apply_target_filters(row: dict, max_rent: int, max_commute_minutes: float) -> bool:
    options: list[tuple[str, float, float]] = []
    walking_distance = to_float(row.get("walking_distance_m"))
    walking_duration = to_float(row.get("walking_duration_min"))
    transit_distance = to_float(row.get("transit_distance_m"))
    transit_duration = to_float(row.get("transit_duration_min"))
    if walking_distance is not None and walking_duration is not None:
        options.append(("步行", walking_distance, walking_duration))
    if transit_distance is not None and transit_duration is not None:
        options.append(("公交/轨道+步行", transit_distance, transit_duration))

    if options:
        best = sorted(options, key=lambda item: (item[1], item[2]))[0]
        fastest = sorted(options, key=lambda item: (item[2], item[1]))[0]
        row["best_commute_mode"] = best[0]
        row["best_commute_distance_m"] = int(best[1])
        row["best_commute_duration_min"] = best[2]
        row["fastest_commute_mode"] = fastest[0]
        row["fastest_commute_distance_m"] = int(fastest[1])
        row["fastest_commute_duration_min"] = fastest[2]

    reasons: list[str] = []
    price = to_float(row.get("price_yuan_per_month"))
    if price is None:
        reasons.append("缺少月租")
    elif price > max_rent:
        reasons.append(f"月租>{max_rent}")

    fastest_duration = to_float(row.get("fastest_commute_duration_min"))
    if fastest_duration is None:
        reasons.append("缺少高德通勤")
    elif fastest_duration > max_commute_minutes:
        reasons.append(f"通勤>{max_commute_minutes:g}分钟")

    row["qualified"] = "是" if not reasons else "否"
    row["disqualify_reason"] = "；".join(reasons)
    return not reasons


def sort_qualified_rows(rows: list[dict]) -> list[dict]:
    return sorted(
        rows,
        key=lambda row: (
            to_float(row.get("best_commute_distance_m")) if to_float(row.get("best_commute_distance_m")) is not None else 10**12,
            to_float(row.get("best_commute_duration_min")) if to_float(row.get("best_commute_duration_min")) is not None else 10**12,
            to_float(row.get("price_yuan_per_month")) if to_float(row.get("price_yuan_per_month")) is not None else 10**12,
        ),
    )


def enrich_row_with_amap(row: dict, session, api_key: str, target_location: str, target_address: str) -> None:
    row["target_place"] = TARGET_PLACE
    row["target_location"] = target_location
    row["target_amap_address"] = target_address
    row["address_query"] = build_address_query(row)
    try:
        listing_location, amap_address = geocode_address(session, api_key, row["address_query"])
        row["listing_location"] = listing_location
        row["amap_listing_address"] = amap_address
        walking_distance, walking_duration, walking_process = get_walking_route_with_process(
            session,
            api_key,
            target_location,
            listing_location,
        )
        transit_distance, transit_duration, transit_cost, route_summary, transit_process = get_transit_route_with_process(
            session,
            api_key,
            target_location,
            listing_location,
        )
        row["walking_distance_m"] = walking_distance
        row["walking_duration_min"] = walking_duration
        row["walking_route_process"] = walking_process
        row["transit_distance_m"] = transit_distance
        row["transit_duration_min"] = transit_duration
        row["transit_cost_yuan"] = transit_cost
        row["transit_route_summary"] = route_summary
        row["transit_route_process"] = transit_process
        row["amap_error"] = ""
    except Exception as exc:
        row["amap_error"] = str(exc)


def parse_58_detail_as_display_row(page, detail_url: str, list_page_url: str) -> dict | None:
    try:
        page.goto(detail_url, wait_until="domcontentloaded", timeout=40000)
        random_wait(
            page,
            int(os.getenv("SCRAPE_58_DETAIL_WAIT_MIN_MS", "1200")),
            int(os.getenv("SCRAPE_58_DETAIL_WAIT_MAX_MS", "2800")),
            "58详情页加载",
        )
    except Exception:
        return None

    body_text = page.locator("body").inner_text()
    if "验证码" in body_text or "访问过于频繁" in body_text:
        return None
    if any(keyword in body_text for keyword in BRAND_APARTMENT_KEYWORDS_58):
        return None

    page_source = page.content()
    title = clean_text(page.locator("h1").first.inner_text()) if page.locator("h1").count() else ""
    title = clean_text(decode_58_font(page_source, title))
    if not title:
        return None

    row = {
        "source": "58同城",
        "page_url": detail_url,
        "list_page_url": list_page_url,
        "title": title,
        "page_text": clean_text(body_text)[:6000],
    }

    if page.locator(".house-pay-way b").count():
        try:
            price_text = decode_58_font(page_source, clean_text(page.locator(".house-pay-way b").first.inner_text(timeout=1000)))
            if price_text.isdigit():
                row["price_yuan_per_month"] = int(price_text)
        except PlaywrightError:
            pass
    if not row.get("price_yuan_per_month"):
        row["price_yuan_per_month"] = parse_price_any(body_text)
    if not row.get("price_yuan_per_month"):
        return None

    if page.locator(".house-pay-way .instructions").count():
        try:
            row["payment_method"] = clean_text(page.locator(".house-pay-way .instructions").first.inner_text(timeout=1000))
            set_display_field(row, "付款方式", row["payment_method"])
        except PlaywrightError:
            pass

    parse_json4fe_fields(page_source, row)
    parse_dfs_valid_info(page, row)
    add_display_pairs(row, body_text)
    return row


def launch_context(playwright, headed: bool, persistent_profile: bool):
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-dev-shm-usage",
        "--ignore-certificate-errors",
    ]
    context_options = {
        "viewport": {"width": 1440, "height": 1200},
        "user_agent": user_agent,
        "locale": "zh-CN",
        "ignore_https_errors": True,
    }
    browser = None
    if persistent_profile:
        profile_dir = Path(os.getenv("SCRAPE_58_PROFILE_DIR", "playwright_profile_58"))
        profile_dir.mkdir(exist_ok=True)
        context = playwright.chromium.launch_persistent_context(
            str(profile_dir),
            headless=not headed,
            args=launch_args,
            **context_options,
        )
    else:
        browser = playwright.chromium.launch(headless=not headed, args=launch_args)
        context = browser.new_context(**context_options)
    return context, browser


def parse_list_urls() -> list[str]:
    raw = os.getenv("SCRAPE_58_LIST_URLS", "").strip()
    if not raw:
        return [SCRAPE_58_START_URL]
    return [item.strip() for item in re.split(r"[,，\n]", raw) if item.strip()]


def run_stream_by_list() -> None:
    api_key = os.getenv(AMAP_API_KEY_ENV, "").strip()
    if not api_key:
        raise SystemExit(f"缺少环境变量 {AMAP_API_KEY_ENV}")

    max_rent = int(os.getenv("MAX_RENT", "1000"))
    max_commute_minutes = float(os.getenv("MAX_COMMUTE_MINUTES", "30"))
    target_count = int(os.getenv("TARGET_RENTAL_COUNT", "100"))
    max_pages = int(os.getenv("SCRAPE_58_MAX_PAGES", "20"))
    detail_limit_per_page = int(os.getenv("SCRAPE_58_DETAIL_LIMIT_PER_PAGE", "30"))
    manual_wait_ms = int(os.getenv("SCRAPE_58_MANUAL_WAIT_MS", "240000"))
    headed = env_flag("SCRAPE_58_HEADED", default=True)
    manual_login = env_flag("SCRAPE_58_MANUAL_LOGIN", default=True)
    manual_captcha = env_flag("SCRAPE_58_MANUAL_CAPTCHA", default=True)
    persistent_profile = env_flag("SCRAPE_58_PERSISTENT_PROFILE", default=True)

    session = build_session()
    target_location, target_address = geocode_address(session, api_key, TARGET_PLACE)
    writer = StreamingExcelWriter(STREAM_OUTPUT_FILE, sheet_name="全部抓取")
    qualified_rows: list[dict] = []
    seen_links: set[str] = set()
    total_rows = 0

    with sync_playwright() as playwright:
        context, browser = launch_context(playwright, headed=headed, persistent_profile=persistent_profile)
        list_page = context.new_page()
        detail_page = context.new_page()
        try:
            for list_url in parse_list_urls():
                if len(qualified_rows) >= target_count:
                    break
                for page_no in range(1, max_pages + 1):
                    page_url = build_58_page_url(list_url, page_no)
                    print(f"[info] 抓取列表页: {page_url}")
                    list_page.goto(page_url, wait_until="domcontentloaded", timeout=40000)
                    random_wait(
                        list_page,
                        int(os.getenv("SCRAPE_58_LIST_WAIT_MIN_MS", "1500")),
                        int(os.getenv("SCRAPE_58_LIST_WAIT_MAX_MS", "3500")),
                        f"58列表第{page_no}页加载",
                    )
                    body_text = list_page.locator("body").inner_text()
                    safe_screenshot(list_page, ARTIFACTS_DIR / f"58_stream_page_{page_no}.png")

                    if ("验证码" in body_text or "访问过于频繁" in body_text) and manual_captcha:
                        body_text = wait_for_manual_resume(list_page, ARTIFACTS_DIR, 1, f"58分页第{page_no}页验证码", manual_wait_ms)
                    if needs_manual_intervention(body_text, list_page.url) and manual_login:
                        body_text = wait_for_manual_resume(list_page, ARTIFACTS_DIR, 1, f"58分页第{page_no}页登录", manual_wait_ms)

                    detail_links = [link for link in collect_58_detail_links(list_page) if link not in seen_links]
                    random.shuffle(detail_links)
                    for link in detail_links:
                        seen_links.add(link)
                    if not detail_links:
                        print(f"[warn] 第{page_no}页未发现详情链接")
                        continue

                    for detail_url in detail_links[:detail_limit_per_page]:
                        row = parse_58_detail_as_display_row(detail_page, detail_url, page_url)
                        if row is None:
                            continue
                        enrich_row_with_amap(row, session, api_key, target_location, target_address)
                        qualified = apply_target_filters(row, max_rent, max_commute_minutes)
                        writer.append(row, sheet_name="全部抓取")
                        total_rows += 1
                        if qualified:
                            qualified_rows.append(row)
                            qualified_rows = sort_qualified_rows(qualified_rows)
                            writer.rewrite(qualified_rows, sheet_name="符合条件")
                        print(
                            f"[info] 已写入 {total_rows} 条 | 符合 {len(qualified_rows)}/{target_count} | "
                            f"{row.get('fastest_commute_duration_min')}分钟 | {row.get('price_yuan_per_month')}元/月 | "
                            f"{row.get('title')}"
                        )
                        if len(qualified_rows) >= target_count:
                            break
                    if len(qualified_rows) >= target_count:
                        break
            print(f"[info] 列表流式抓取完成: {STREAM_OUTPUT_FILE.resolve()}")
        finally:
            detail_page.close()
            list_page.close()
            context.close()
            if browser is not None:
                browser.close()


def build_58_search_urls(pois: list[dict[str, object]]) -> list[tuple[str, dict[str, object]]]:
    max_seed_count = int(os.getenv("AMAP_POI_MAX_SEARCH_SEEDS", "120"))
    urls: list[tuple[str, dict[str, object]]] = []
    seen_keywords: set[str] = set()
    for poi in pois[:max_seed_count]:
        candidates = [clean_text(poi.get("poi_name"))]
        address = clean_text(poi.get("poi_address"))
        if address and len(address) <= 30:
            candidates.append(address)
        for keyword in candidates:
            if keyword and keyword not in seen_keywords:
                seen_keywords.add(keyword)
                urls.append((f"{SCRAPE_58_START_URL}?key={quote(keyword)}", poi))
    return urls


def run_stream_by_poi() -> None:
    api_key = os.getenv(AMAP_API_KEY_ENV, "").strip()
    if not api_key:
        raise SystemExit(f"缺少环境变量 {AMAP_API_KEY_ENV}")

    target_count = int(os.getenv("TARGET_RENTAL_COUNT", "100"))
    max_rent = int(os.getenv("MAX_RENT", "1000"))
    max_commute_minutes = float(os.getenv("MAX_COMMUTE_MINUTES", "30"))
    manual_wait_ms = int(os.getenv("SCRAPE_58_MANUAL_WAIT_MS", "240000"))

    session = build_session()
    target_location, target_address = geocode_address(session, api_key, TARGET_PLACE)
    pois = get_amap_nearby_pois(
        session,
        api_key,
        target_location,
        radii=[int(item) for item in os.getenv("AMAP_POI_RADII", "800,1500,2500,4000,5500").split(",") if item.strip()],
        max_pages=int(os.getenv("AMAP_POI_MAX_PAGES_PER_RADIUS", "3")),
        offset=int(os.getenv("AMAP_POI_OFFSET", "25")),
        poi_types=os.getenv("AMAP_POI_TYPES", "120000|120100|120200|120300|141200|150700"),
        gap_seconds=float(os.getenv("AMAP_POI_REQUEST_GAP_SECONDS", "2.5")),
    )
    search_urls = build_58_search_urls(pois)

    writer = StreamingExcelWriter(POI_OUTPUT_FILE, sheet_name="全部抓取")
    writer.rewrite(pois, sheet_name="高德POI种子")
    qualified_rows: list[dict] = []
    seen_links: set[str] = set()
    total_rows = 0

    with sync_playwright() as playwright:
        context, browser = launch_context(playwright, headed=True, persistent_profile=True)
        list_page = context.new_page()
        detail_page = context.new_page()
        try:
            list_page.goto(SCRAPE_58_START_URL, wait_until="domcontentloaded", timeout=40000)
            random_wait(list_page, 2500, 6000, "58入口页加载")
            body_text = list_page.locator("body").inner_text()
            if needs_manual_intervention(body_text, list_page.url):
                wait_for_manual_resume(list_page, ARTIFACTS_DIR, 1, "58登录/验证", manual_wait_ms)

            for search_url, poi in search_urls:
                if len(qualified_rows) >= target_count:
                    break
                keyword = clean_text(poi.get("poi_name"))
                print(f"[info] 高德POI种子搜索58: {keyword} | {search_url}")
                list_page.goto(search_url, wait_until="domcontentloaded", timeout=40000)
                random_wait(list_page, 1800, 4200, "58 POI搜索页加载")
                body_text = list_page.locator("body").inner_text()
                safe_screenshot(list_page, ARTIFACTS_DIR / f"58_amap_poi_{quote(keyword)[:40]}.png")
                if needs_manual_intervention(body_text, list_page.url):
                    wait_for_manual_resume(list_page, ARTIFACTS_DIR, 1, f"58搜索 {keyword} 登录/验证", manual_wait_ms)

                links = [link for link in collect_58_detail_links(list_page) if link not in seen_links]
                for link in links:
                    seen_links.add(link)
                if not links:
                    print(f"[warn] POI {keyword} 未发现58详情链接")
                    continue

                for detail_url in links[: int(os.getenv("AMAP_POI_DETAIL_LIMIT_PER_SEED", "12"))]:
                    row = parse_58_detail_as_display_row(detail_page, detail_url, search_url)
                    if row is None:
                        continue
                    row.update(
                        {
                            "seed_poi_name": poi.get("poi_name"),
                            "seed_poi_address": poi.get("poi_address"),
                            "seed_poi_distance_m": poi.get("poi_distance_m"),
                            "seed_poi_location": poi.get("poi_location"),
                            "seed_search_url": search_url,
                            "target_amap_address": target_address,
                        }
                    )
                    enrich_row_with_amap(row, session, api_key, target_location, target_address)
                    qualified = apply_target_filters(row, max_rent, max_commute_minutes)
                    writer.append(row, sheet_name="全部抓取")
                    total_rows += 1
                    if qualified:
                        qualified_rows.append(row)
                        qualified_rows = sort_qualified_rows(qualified_rows)
                        writer.rewrite(qualified_rows, sheet_name="符合条件")
                    print(
                        f"[info] 已写入 {total_rows} 条 | 符合 {len(qualified_rows)}/{target_count} | "
                        f"{row.get('fastest_commute_duration_min')}分钟 | {row.get('price_yuan_per_month')}元/月 | "
                        f"{row.get('title')}"
                    )
                    if len(qualified_rows) >= target_count:
                        break
            print(f"[info] POI流式抓取完成: {POI_OUTPUT_FILE.resolve()}")
        finally:
            detail_page.close()
            list_page.close()
            context.close()
            if browser is not None:
                browser.close()
