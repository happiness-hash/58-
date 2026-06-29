from __future__ import annotations

import os
from pathlib import Path


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS_DIR = PROJECT_ROOT / "artifacts"
OUTPUT_DIR = PROJECT_ROOT / "output"
ARTIFACTS_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

AMAP_API_KEY_ENV = "AMAP_API_KEY"
SCRAPE_CITY_NAME = os.getenv("SCRAPE_CITY_NAME", "乌鲁木齐").strip() or "乌鲁木齐"
SCRAPE_CITY_CODE = os.getenv("SCRAPE_CITY_CODE", "650100").strip() or "650100"
SCRAPE_58_START_URL = os.getenv("SCRAPE_58_START_URL", "https://xj.58.com/chuzu/").strip()
TARGET_PLACE = os.getenv("TARGET_PLACE", f"{SCRAPE_CITY_NAME}高新人才大厦").strip()

STREAM_OUTPUT_FILE = PROJECT_ROOT / os.getenv("STREAM_58_OUTPUT", "output/58_stream_output.xlsx")
POI_OUTPUT_FILE = PROJECT_ROOT / os.getenv("AMAP_POI_58_OUTPUT", "output/58_poi_output.xlsx")

BASE_COLUMNS = [
    "source",
    "page_url",
    "list_page_url",
    "title",
    "price_yuan_per_month",
    "payment_method",
    "contact_name",
    "contact_phone",
    "contact_phone_note",
    "contact_action",
    "wechat_contact_note",
    "dfs_all_valid_info",
    "image_urls",
    "infoid",
    "house_id",
    "xiaoqu_name",
    "xiaoqu_address",
    "xiaoqu_lon",
    "xiaoqu_lat",
    "address_query",
    "target_place",
    "target_location",
    "target_amap_address",
    "amap_listing_address",
    "listing_location",
    "walking_distance_m",
    "walking_duration_min",
    "walking_route_process",
    "transit_distance_m",
    "transit_duration_min",
    "transit_cost_yuan",
    "transit_route_summary",
    "transit_route_process",
    "best_commute_mode",
    "best_commute_distance_m",
    "best_commute_duration_min",
    "fastest_commute_mode",
    "fastest_commute_distance_m",
    "fastest_commute_duration_min",
    "qualified",
    "disqualify_reason",
    "amap_error",
    "page_text",
]
