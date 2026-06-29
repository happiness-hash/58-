from __future__ import annotations

import time
from typing import Any

import requests

from .config import SCRAPE_CITY_CODE, SCRAPE_CITY_NAME
from .utils import clean_text


GEOCODE_API = "https://restapi.amap.com/v3/geocode/geo"
WALKING_API = "https://restapi.amap.com/v3/direction/walking"
TRANSIT_API = "https://restapi.amap.com/v3/direction/transit/integrated"
AMAP_AROUND_API = "https://restapi.amap.com/v3/place/around"


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    return session


def geocode_address(session: requests.Session, api_key: str, address: str) -> tuple[str, str]:
    response = session.get(
        GEOCODE_API,
        params={
            "key": api_key,
            "address": address,
            "city": SCRAPE_CITY_NAME,
            "output": "JSON",
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("status")) != "1" or int(payload.get("count", 0)) < 1:
        raise ValueError(f"地理编码失败: {address} | {payload}")
    geocode = payload["geocodes"][0]
    location = clean_text(geocode.get("location"))
    formatted_address = clean_text(geocode.get("formatted_address") or address)
    if not location:
        raise ValueError(f"缺少坐标: {address} | {payload}")
    return location, formatted_address


def seconds_to_minutes(value: Any) -> float | None:
    text = clean_text(value)
    if not text.isdigit():
        return None
    return round(int(text) / 60, 1)


def get_walking_route_with_process(
    session: requests.Session,
    api_key: str,
    origin: str,
    destination: str,
) -> tuple[int | None, float | None, str]:
    response = session.get(
        WALKING_API,
        params={
            "key": api_key,
            "origin": origin,
            "destination": destination,
            "output": "JSON",
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("status")) != "1":
        raise ValueError(f"步行路径失败: {payload}")

    paths = (payload.get("route") or {}).get("paths") or []
    if not paths:
        return None, None, ""

    path = paths[0]
    distance = path.get("distance")
    duration = path.get("duration")
    steps = path.get("steps") or []
    process_parts: list[str] = []
    for step in steps[:20]:
        instruction = clean_text(step.get("instruction"))
        step_distance = clean_text(step.get("distance"))
        if instruction:
            process_parts.append(f"{instruction}({step_distance}米)" if step_distance else instruction)
    return (
        int(distance) if clean_text(distance).isdigit() else None,
        seconds_to_minutes(duration),
        " -> ".join(process_parts),
    )


def get_transit_route_with_process(
    session: requests.Session,
    api_key: str,
    origin: str,
    destination: str,
) -> tuple[int | None, float | None, str, str, str]:
    response = session.get(
        TRANSIT_API,
        params={
            "key": api_key,
            "origin": origin,
            "destination": destination,
            "city": SCRAPE_CITY_CODE,
            "cityd": SCRAPE_CITY_CODE,
            "strategy": 0,
            "nightflag": 0,
            "output": "JSON",
        },
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("status")) != "1":
        raise ValueError(f"公交路径失败: {payload}")

    transits = (payload.get("route") or {}).get("transits") or []
    if not transits:
        return None, None, "", "", ""

    best = transits[0]
    distance = best.get("distance")
    duration = best.get("duration")
    cost = clean_text(best.get("cost"))
    segments = best.get("segments") or []
    process_parts: list[str] = []
    route_names: list[str] = []

    for segment in segments:
        bus = segment.get("bus") or {}
        buslines = bus.get("buslines") or []
        if buslines:
            line = buslines[0]
            name = clean_text(line.get("name")).split("(")[0]
            departure = clean_text((line.get("departure_stop") or {}).get("name"))
            arrival = clean_text((line.get("arrival_stop") or {}).get("name"))
            via_num = clean_text(line.get("via_num"))
            if name:
                route_names.append(name)
                text = name
                if departure or arrival:
                    text += f" {departure}->{arrival}"
                if via_num:
                    text += f" 经过{via_num}站"
                process_parts.append(text.strip())

    return (
        int(distance) if clean_text(distance).isdigit() else None,
        seconds_to_minutes(duration),
        cost,
        " -> ".join(route_names),
        " | ".join(process_parts),
    )


def get_amap_nearby_pois(
    session: requests.Session,
    api_key: str,
    target_location: str,
    *,
    radii: list[int],
    max_pages: int,
    offset: int,
    poi_types: str,
    gap_seconds: float,
) -> list[dict[str, object]]:
    seen: set[str] = set()
    pois: list[dict[str, object]] = []
    for radius in radii:
        for page in range(1, max_pages + 1):
            params = {
                "key": api_key,
                "location": target_location,
                "radius": radius,
                "types": poi_types,
                "sortrule": "distance",
                "offset": offset,
                "page": page,
                "extensions": "base",
                "output": "JSON",
            }
            payload = None
            for retry in range(1, 6):
                response = session.get(AMAP_AROUND_API, params=params, timeout=20)
                response.raise_for_status()
                payload = response.json()
                if str(payload.get("status")) == "1":
                    break
                if payload.get("infocode") == "10021":
                    sleep_seconds = retry * 3
                    print(f"[warn] 高德POI限流，等待 {sleep_seconds}s 后重试 radius={radius} page={page}")
                    time.sleep(sleep_seconds)
                    continue
                break
            time.sleep(gap_seconds)
            if payload is None:
                break
            if str(payload.get("status")) != "1":
                raise ValueError(f"高德周边POI失败: {payload}")
            page_pois = payload.get("pois") or []
            if not page_pois:
                break
            for poi in page_pois:
                name = clean_text(poi.get("name"))
                address = clean_text(poi.get("address"))
                location = clean_text(poi.get("location"))
                if not name:
                    continue
                key = f"{name}|{address}|{location}"
                if key in seen:
                    continue
                seen.add(key)
                pois.append(
                    {
                        "poi_name": name,
                        "poi_address": address,
                        "poi_type": clean_text(poi.get("type")),
                        "poi_distance_m": clean_text(poi.get("distance")),
                        "poi_location": location,
                        "poi_radius_m": radius,
                    }
                )
    return pois
