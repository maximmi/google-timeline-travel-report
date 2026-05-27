#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
import urllib.request
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

WARSAW_TZ = ZoneInfo("Europe/Warsaw")
ANALYSIS_START_DATE = "2022-04-21"
DEFAULT_HOME_COUNTRY = "PL"
COUNTRIES_GEOJSON_URL = (
    "https://raw.githubusercontent.com/datasets/geo-countries/master/data/countries.geojson"
)
LATLNG_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)°?\s*,\s*([+-]?\d+(?:\.\d+)?)°?\s*$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="List days since start date with time spent outside home country."
    )
    parser.add_argument(
        "--timeline",
        default="timeline.json",
        help="Path to Google Maps Timeline export JSON.",
    )
    parser.add_argument(
        "--home-country",
        default=DEFAULT_HOME_COUNTRY,
        help="Home country ISO2 code (e.g. PL, DE, US).",
    )
    parser.add_argument(
        "--start-date",
        default=ANALYSIS_START_DATE,
        help="First calendar day to include (YYYY-MM-DD, Europe/Warsaw midnight).",
    )
    parser.add_argument(
        "--countries-geojson",
        default="countries.geojson",
        help="Local cache path for world countries GeoJSON.",
    )
    parser.add_argument(
        "--days-output",
        default="outside_home_days.csv",
        help="CSV output with one row per day.",
    )
    parser.add_argument(
        "--intervals-output",
        default="outside_home_intervals.csv",
        help="CSV output with outside intervals for audit.",
    )
    parser.add_argument(
        "--trips-output",
        default="outside_home_trips.csv",
        help="CSV output with consecutive outside-Poland trips.",
    )
    parser.add_argument(
        "--report-output",
        default="outside_home_trips_report.csv",
        help="CSV output with report-friendly trip summary.",
    )
    return parser.parse_args()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_latlng(value: str | None) -> tuple[float, float] | None:
    if not value:
        return None
    match = LATLNG_RE.match(value.strip())
    if not match:
        return None
    lat = float(match.group(1))
    lng = float(match.group(2))
    return lat, lng


def parse_start_date(value: str) -> datetime:
    parsed = date.fromisoformat(value)
    return datetime.combine(parsed, time.min, tzinfo=WARSAW_TZ)


def download_if_missing(url: str, path: Path) -> None:
    if path.exists():
        return
    with urllib.request.urlopen(url, timeout=30) as response:
        path.write_bytes(response.read())


def extract_polygons(geometry: dict) -> list[dict]:
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    polygons: list[dict] = []
    if kind == "Polygon":
        polygons.append(build_polygon(coords))
    elif kind == "MultiPolygon":
        for polygon_coords in coords:
            polygons.append(build_polygon(polygon_coords))
    return polygons


def build_polygon(rings: list[list[list[float]]]) -> dict:
    if not rings:
        raise ValueError("Polygon without rings.")
    outer = [tuple(point) for point in rings[0]]
    holes = [[tuple(point) for point in hole] for hole in rings[1:]]
    xs = [point[0] for point in outer]
    ys = [point[1] for point in outer]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    return {"outer": outer, "holes": holes, "bbox": bbox}


def point_in_ring(lng: float, lat: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    for idx in range(len(ring)):
        x1, y1 = ring[idx]
        x2, y2 = ring[(idx + 1) % len(ring)]
        if on_segment(lng, lat, x1, y1, x2, y2):
            return True
        intersects = ((y1 > lat) != (y2 > lat)) and (
            lng < (x2 - x1) * (lat - y1) / (y2 - y1) + x1
        )
        if intersects:
            inside = not inside
    return inside


def on_segment(
    lng: float,
    lat: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    epsilon: float = 1e-12,
) -> bool:
    cross = (lat - y1) * (x2 - x1) - (lng - x1) * (y2 - y1)
    if abs(cross) > epsilon:
        return False
    dot = (lng - x1) * (lng - x2) + (lat - y1) * (lat - y2)
    return dot <= epsilon


def point_in_polygon(lat: float, lng: float, polygon: dict) -> bool:
    min_x, min_y, max_x, max_y = polygon["bbox"]
    if not (min_x <= lng <= max_x and min_y <= lat <= max_y):
        return False
    if not point_in_ring(lng, lat, polygon["outer"]):
        return False
    for hole in polygon["holes"]:
        if point_in_ring(lng, lat, hole):
            return False
    return True


def point_in_polygons(lat: float, lng: float, polygons: list[dict]) -> bool:
    return any(point_in_polygon(lat, lng, polygon) for polygon in polygons)


def merge_bbox(polygons: list[dict]) -> tuple[float, float, float, float]:
    min_x = min(polygon["bbox"][0] for polygon in polygons)
    min_y = min(polygon["bbox"][1] for polygon in polygons)
    max_x = max(polygon["bbox"][2] for polygon in polygons)
    max_y = max(polygon["bbox"][3] for polygon in polygons)
    return (min_x, min_y, max_x, max_y)


def load_countries(path: Path) -> tuple[list[dict], dict[str, list[dict]]]:
    geojson = json.loads(path.read_text())
    countries: list[dict] = []
    polygons_by_code: dict[str, list[dict]] = {}
    for feature in geojson.get("features", []):
        geometry = feature.get("geometry") or {}
        polygons = extract_polygons(geometry)
        if not polygons:
            continue
        props = feature.get("properties") or {}
        code = props.get("ISO3166-1-Alpha-2") or feature.get("id")
        name = props.get("name") or code or "Unknown"
        if code:
            polygons_by_code[str(code)] = polygons
        country = {
            "code": code,
            "name": name,
            "polygons": polygons,
            "bbox": merge_bbox(polygons),
        }
        countries.append(country)
    if not countries:
        raise ValueError("No countries found in countries GeoJSON.")
    return countries, polygons_by_code


def bbox_contains(bbox: tuple[float, float, float, float], lat: float, lng: float) -> bool:
    min_x, min_y, max_x, max_y = bbox
    return min_x <= lng <= max_x and min_y <= lat <= max_y


def lookup_country(
    lat: float,
    lng: float,
    countries: list[dict],
    cache: dict[tuple[float, float], tuple[str | None, str | None]],
) -> tuple[str | None, str | None]:
    key = (round(lat, 6), round(lng, 6))
    cached = cache.get(key)
    if cached is not None:
        return cached
    result = (None, None)
    for country in countries:
        if not bbox_contains(country["bbox"], lat, lng):
            continue
        if point_in_polygons(lat, lng, country["polygons"]):
            result = (country["code"], country["name"])
            break
    cache[key] = result
    return result


def split_time_by_day(start: datetime, end: datetime) -> Iterable[tuple[str, float]]:
    current = start.astimezone(WARSAW_TZ)
    end_warsaw = end.astimezone(WARSAW_TZ)
    while current.date() < end_warsaw.date():
        next_midnight = datetime.combine(
            current.date() + timedelta(days=1), time.min, tzinfo=WARSAW_TZ
        )
        yield current.date().isoformat(), (
            next_midnight - current
        ).total_seconds() / 3600
        current = next_midnight
    yield current.date().isoformat(), (end_warsaw - current).total_seconds() / 3600


def add_interval(
    start: datetime,
    end: datetime,
    day_hours: dict[str, float],
    day_country_hours: dict[str, dict[str, float]],
    interval_rows: list[dict[str, str | float]],
    label: str,
    country_name: str,
) -> None:
    if end <= start:
        return
    start_warsaw = start.astimezone(WARSAW_TZ)
    end_warsaw = end.astimezone(WARSAW_TZ)
    hours = (end_warsaw - start_warsaw).total_seconds() / 3600
    interval_rows.append(
        {
            "start_warsaw": start_warsaw.isoformat(),
            "end_warsaw": end_warsaw.isoformat(),
            "hours": hours,
            "source": label,
            "country": country_name,
        }
    )
    for day, day_part_hours in split_time_by_day(start, end):
        day_hours[day] += day_part_hours
        day_country_hours[day][country_name] += day_part_hours


def fill_unknown_interval_countries(
    interval_rows: list[dict[str, str | float]],
) -> int:
    changed = 0
    idx = 0
    while idx < len(interval_rows):
        if interval_rows[idx]["country"] != "Unknown":
            idx += 1
            continue
        start = idx
        while idx + 1 < len(interval_rows) and interval_rows[idx + 1]["country"] == "Unknown":
            idx += 1
        end = idx
        prev_country = (
            str(interval_rows[start - 1]["country"]) if start > 0 else None
        )
        next_country = (
            str(interval_rows[end + 1]["country"]) if end + 1 < len(interval_rows) else None
        )
        if (
            prev_country
            and next_country
            and prev_country == next_country
            and prev_country != "Unknown"
        ):
            for row_idx in range(start, end + 1):
                interval_rows[row_idx]["country"] = prev_country
                changed += 1
        idx += 1

    return changed


def rebuild_day_country_hours(
    interval_rows: list[dict[str, str | float]],
) -> dict[str, dict[str, float]]:
    day_country_hours: dict[str, dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for row in interval_rows:
        start = parse_time(str(row["start_warsaw"]))
        end = parse_time(str(row["end_warsaw"]))
        country = str(row["country"])
        if not start or not end or end <= start:
            continue
        for day, day_part_hours in split_time_by_day(start, end):
            day_country_hours[day][country] += day_part_hours
    return day_country_hours


def add_span_with_location(
    start: datetime,
    start_in_poland: bool,
    start_country: str,
    end: datetime,
    end_in_poland: bool,
    end_country: str,
    day_hours: dict[str, float],
    day_country_hours: dict[str, dict[str, float]],
    interval_rows: list[dict[str, str | float]],
    label: str,
) -> None:
    if end <= start:
        return
    if start_in_poland == end_in_poland and start_country == end_country:
        if not start_in_poland:
            add_interval(
                start,
                end,
                day_hours,
                day_country_hours,
                interval_rows,
                label,
                start_country,
            )
        return
    midpoint = start + (end - start) / 2
    if not start_in_poland:
        add_interval(
            start,
            midpoint,
            day_hours,
            day_country_hours,
            interval_rows,
            label,
            start_country,
        )
    if not end_in_poland:
        add_interval(
            midpoint,
            end,
            day_hours,
            day_country_hours,
            interval_rows,
            label,
            end_country,
        )


def collect_path_points(
    segments: Iterable[dict],
    cutoff: datetime,
    countries: list[dict],
    poland_polygons: list[dict],
    country_cache: dict[tuple[float, float], tuple[str | None, str | None]],
) -> tuple[list[datetime], list[bool], list[str]]:
    points: list[tuple[datetime, bool, str]] = []
    for segment in segments:
        for item in segment.get("timelinePath") or []:
            when = parse_time(item.get("time"))
            coords = parse_latlng(item.get("point"))
            if not when or not coords or when < cutoff:
                continue
            lat, lng = coords
            in_poland = point_in_polygons(lat, lng, poland_polygons)
            _, country_name = lookup_country(lat, lng, countries, country_cache)
            points.append((when, in_poland, country_name or "Unknown"))
    points.sort(key=lambda row: row[0])
    dedup_times: list[datetime] = []
    dedup_in_poland: list[bool] = []
    dedup_countries: list[str] = []
    for when, in_poland, country_name in points:
        if dedup_times and dedup_times[-1] == when:
            dedup_in_poland[-1] = in_poland
            dedup_countries[-1] = country_name
        else:
            dedup_times.append(when)
            dedup_in_poland.append(in_poland)
            dedup_countries.append(country_name)
    return dedup_times, dedup_in_poland, dedup_countries


def slice_path_points(
    point_times: list[datetime],
    point_in_poland: list[bool],
    point_countries: list[str],
    start: datetime,
    end: datetime,
) -> list[tuple[datetime, bool, str]]:
    left = bisect_right(point_times, start)
    right = bisect_left(point_times, end)
    return list(
        zip(
            point_times[left:right],
            point_in_poland[left:right],
            point_countries[left:right],
        )
    )


def format_country_hours(country_hours: dict[str, float]) -> str:
    items = sorted(country_hours.items(), key=lambda row: (-row[1], row[0]))
    return "; ".join(f"{country}:{hours:.2f}" for country, hours in items)


def build_day_rows(
    day_hours: dict[str, float],
    day_country_hours: dict[str, dict[str, float]],
) -> list[dict[str, str | float]]:
    rows: list[dict[str, str | float]] = []
    for day in sorted(day_hours):
        total_hours = day_hours[day]
        if total_hours <= 0:
            continue
        countries = day_country_hours.get(day, {})
        items = sorted(countries.items(), key=lambda row: (-row[1], row[0]))
        rows.append(
            {
                "date": day,
                "hours_outside_poland": total_hours,
                "primary_country": items[0][0] if items else "Unknown",
                "countries_outside_poland": "; ".join(country for country, _ in items),
                "country_hours": format_country_hours(countries),
            }
        )
    return rows


def build_trip_rows(day_rows: list[dict[str, str | float]]) -> list[dict[str, str | float]]:
    trips: list[dict[str, str | float]] = []
    current: dict[str, str | float] | None = None
    previous_day: date | None = None
    for row in day_rows:
        current_day = date.fromisoformat(str(row["date"]))
        row_hours = float(row["hours_outside_poland"])
        row_country_hours = parse_country_hours(str(row["country_hours"]))
        if current and previous_day and current_day == previous_day + timedelta(days=1):
            current["end_date"] = row["date"]
            current["day_count"] = int(current["day_count"]) + 1
            current["total_hours_outside_poland"] = (
                float(current["total_hours_outside_poland"]) + row_hours
            )
            trip_country_hours = current["country_hours_map"]
            assert isinstance(trip_country_hours, dict)
            for country, hours in row_country_hours.items():
                trip_country_hours[country] += hours
        else:
            current = {
                "start_date": row["date"],
                "end_date": row["date"],
                "day_count": 1,
                "total_hours_outside_poland": row_hours,
                "country_hours_map": defaultdict(float, row_country_hours),
            }
            trips.append(current)
        previous_day = current_day
    for trip in trips:
        country_hours_map = trip.pop("country_hours_map")
        assert isinstance(country_hours_map, dict)
        items = sorted(country_hours_map.items(), key=lambda row: (-row[1], row[0]))
        trip["primary_country"] = items[0][0] if items else "Unknown"
        trip["countries_outside_poland"] = "; ".join(country for country, _ in items)
        trip["country_hours"] = format_country_hours(country_hours_map)
    return trips


def parse_country_hours(value: str) -> dict[str, float]:
    result: dict[str, float] = defaultdict(float)
    if not value:
        return result
    for part in value.split(";"):
        cleaned = part.strip()
        if not cleaned or ":" not in cleaned:
            continue
        country, hours = cleaned.rsplit(":", 1)
        result[country.strip()] += float(hours.strip())
    return result


def escape_md_cell(value: object) -> str:
    text = str(value).replace("\n", " ").replace("|", "\\|")
    return text


def write_markdown_table(
    path: Path,
    title: str,
    headers: list[str],
    table_rows: list[list[object]],
    summary_lines: list[str] | None = None,
) -> None:
    lines = [f"# {title}", ""]
    if summary_lines:
        lines.extend([*summary_lines, ""])
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for row in table_rows:
        lines.append(
            "| " + " | ".join(escape_md_cell(cell) for cell in row) + " |"
        )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_days_csv(path: Path, rows: list[dict[str, str | float]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "date",
                "hours_outside_poland",
                "primary_country",
                "countries_outside_poland",
                "country_hours",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["date"],
                    f"{float(row['hours_outside_poland']):.2f}",
                    row["primary_country"],
                    row["countries_outside_poland"],
                    row["country_hours"],
                ]
            )


def write_days_md(
    path: Path,
    rows: list[dict[str, str | float]],
    analysis_start: str,
    home_country: str,
) -> None:
    write_markdown_table(
        path,
        "Days outside home country",
        [
            "date",
            "hours_outside_home",
            "primary_country",
            "countries_outside_home",
            "country_hours",
        ],
        [
            [
                row["date"],
                f"{float(row['hours_outside_poland']):.2f}",
                row["primary_country"],
                row["countries_outside_poland"],
                row["country_hours"],
            ]
            for row in rows
        ],
        summary_lines=[
            f"Analysis start date: **{analysis_start}** (Europe/Warsaw).",
            f"Home country: **{home_country}**.",
            f"Total days: **{len(rows)}**.",
        ],
    )


def write_intervals_csv(path: Path, rows: list[dict[str, str | float]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["start_warsaw", "end_warsaw", "hours", "source", "country"])
        for row in rows:
            writer.writerow(
                [
                    row["start_warsaw"],
                    row["end_warsaw"],
                    f"{float(row['hours']):.4f}",
                    row["source"],
                    row["country"],
                ]
            )


def write_trips_csv(path: Path, rows: list[dict[str, str | float]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "start_date",
                "end_date",
                "day_count",
                "total_hours_outside_poland",
                "primary_country",
                "countries_outside_poland",
                "country_hours",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["start_date"],
                    row["end_date"],
                    row["day_count"],
                    f"{float(row['total_hours_outside_poland']):.2f}",
                    row["primary_country"],
                    row["countries_outside_poland"],
                    row["country_hours"],
                ]
            )


def write_trips_md(
    path: Path,
    rows: list[dict[str, str | float]],
    analysis_start: str,
    home_country: str,
) -> None:
    write_markdown_table(
        path,
        "Trips outside home country",
        [
            "start_date",
            "end_date",
            "day_count",
            "total_hours_outside_home",
            "primary_country",
            "countries_outside_home",
            "country_hours",
        ],
        [
            [
                row["start_date"],
                row["end_date"],
                row["day_count"],
                f"{float(row['total_hours_outside_poland']):.2f}",
                row["primary_country"],
                row["countries_outside_poland"],
                row["country_hours"],
            ]
            for row in rows
        ],
        summary_lines=[
            f"Analysis start date: **{analysis_start}** (Europe/Warsaw).",
            f"Home country: **{home_country}**.",
            f"Total trips: **{len(rows)}**.",
        ],
    )


def build_trip_report_rows(
    trip_rows: list[dict[str, str | float]],
    interval_rows: list[dict[str, str | float]],
) -> list[dict[str, str | float]]:
    parsed_intervals: list[tuple[datetime, datetime]] = []
    for row in interval_rows:
        start = parse_time(str(row["start_warsaw"]))
        end = parse_time(str(row["end_warsaw"]))
        if not start or not end or end <= start:
            continue
        parsed_intervals.append((start, end))

    report_rows: list[dict[str, str | float]] = []
    for trip_idx, trip in enumerate(trip_rows, start=1):
        start_date = date.fromisoformat(str(trip["start_date"]))
        end_date = date.fromisoformat(str(trip["end_date"]))
        matching: list[tuple[datetime, datetime]] = []
        for start, end in parsed_intervals:
            start_day = start.astimezone(WARSAW_TZ).date()
            end_day = end.astimezone(WARSAW_TZ).date()
            if end_day < start_date or start_day > end_date:
                continue
            matching.append((start, end))
        if not matching:
            continue
        first_outside = min(start for start, _ in matching).astimezone(WARSAW_TZ)
        last_outside = max(end for _, end in matching).astimezone(WARSAW_TZ)
        total_hours = float(trip["total_hours_outside_poland"])
        report_rows.append(
            {
                "trip_id": trip_idx,
                "start_date": trip["start_date"],
                "end_date": trip["end_date"],
                "first_outside_warsaw": first_outside.isoformat(),
                "last_outside_warsaw": last_outside.isoformat(),
                "calendar_days_with_any_time_outside_poland": trip["day_count"],
                "total_hours_outside_poland": total_hours,
                "equivalent_24h_days": total_hours / 24,
                "primary_country": trip["primary_country"],
                "countries_outside_poland": trip["countries_outside_poland"],
                "country_hours": trip["country_hours"],
            }
        )
    return report_rows


def write_report_csv(path: Path, rows: list[dict[str, str | float]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "trip_id",
                "start_date",
                "end_date",
                "first_outside_warsaw",
                "last_outside_warsaw",
                "calendar_days_with_any_time_outside_poland",
                "total_hours_outside_poland",
                "equivalent_24h_days",
                "primary_country",
                "countries_outside_poland",
                "country_hours",
            ]
        )
        for row in rows:
            writer.writerow(
                [
                    row["trip_id"],
                    row["start_date"],
                    row["end_date"],
                    row["first_outside_warsaw"],
                    row["last_outside_warsaw"],
                    row["calendar_days_with_any_time_outside_poland"],
                    f"{float(row['total_hours_outside_poland']):.2f}",
                    f"{float(row['equivalent_24h_days']):.2f}",
                    row["primary_country"],
                    row["countries_outside_poland"],
                    row["country_hours"],
                ]
            )


def write_report_md(
    path: Path,
    rows: list[dict[str, str | float]],
    analysis_start: str,
    home_country: str,
) -> None:
    write_markdown_table(
        path,
        "Trips outside home country (report)",
        [
            "trip_id",
            "start_date",
            "end_date",
            "first_outside_warsaw",
            "last_outside_warsaw",
            "calendar_days",
            "total_hours_outside_home",
            "equivalent_24h_days",
            "primary_country",
            "countries_outside_home",
            "country_hours",
        ],
        [
            [
                row["trip_id"],
                row["start_date"],
                row["end_date"],
                row["first_outside_warsaw"],
                row["last_outside_warsaw"],
                row["calendar_days_with_any_time_outside_poland"],
                f"{float(row['total_hours_outside_poland']):.2f}",
                f"{float(row['equivalent_24h_days']):.2f}",
                row["primary_country"],
                row["countries_outside_poland"],
                row["country_hours"],
            ]
            for row in rows
        ],
        summary_lines=[
            f"Analysis start date: **{analysis_start}** (Europe/Warsaw).",
            f"Home country: **{home_country}**.",
            f"Total trips: **{len(rows)}**.",
        ],
    )


def main() -> None:
    args = parse_args()
    timeline_path = Path(args.timeline)
    countries_geojson_path = Path(args.countries_geojson)
    download_if_missing(COUNTRIES_GEOJSON_URL, countries_geojson_path)
    countries, polygons_by_code = load_countries(countries_geojson_path)
    home_country = str(args.home_country).upper()
    home_polygons = polygons_by_code.get(home_country)
    if not home_polygons:
        raise SystemExit(
            f"Home country not found in countries GeoJSON: {home_country}"
        )
    country_cache: dict[tuple[float, float], tuple[str | None, str | None]] = {}

    with timeline_path.open("r") as handle:
        data = json.load(handle)

    segments = data.get("semanticSegments") or []
    cutoff = parse_start_date(args.start_date)

    point_times, point_in_poland, point_countries = collect_path_points(
        segments,
        cutoff,
        countries,
        home_polygons,
        country_cache,
    )

    typed_segments = []
    for segment in segments:
        start = parse_time(segment.get("startTime"))
        end = parse_time(segment.get("endTime"))
        if not start or not end or end <= cutoff:
            continue
        if "visit" in segment or "activity" in segment:
            typed_segments.append((start, end, segment))
    typed_segments.sort(key=lambda row: row[0])

    day_hours: dict[str, float] = defaultdict(float)
    day_country_hours: dict[str, dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    interval_rows: list[dict[str, str | float]] = []
    stats: dict[str, float] = defaultdict(float)
    cursor: datetime | None = None

    for raw_start, raw_end, segment in typed_segments:
        start = max(raw_start, cutoff)
        end = raw_end
        if cursor and start < cursor:
            start = cursor
        if end <= start:
            continue
        cursor = end if cursor is None or end > cursor else cursor
        duration_hours = (end - start).total_seconds() / 3600

        if "visit" in segment:
            coords = parse_latlng(
                (
                    ((segment.get("visit") or {}).get("topCandidate") or {})
                    .get("placeLocation", {})
                    .get("latLng")
                )
            )
            if not coords:
                stats["skipped_visit_hours"] += duration_hours
                continue
            lat, lng = coords
            in_home = point_in_polygons(lat, lng, home_polygons)
            _, country_name = lookup_country(lat, lng, countries, country_cache)
            if not in_home:
                add_interval(
                    start,
                    end,
                    day_hours,
                    day_country_hours,
                    interval_rows,
                    "visit",
                    country_name or "Unknown",
                )
                stats["outside_visit_hours"] += duration_hours
            stats["visit_hours"] += duration_hours
            continue

        activity = segment.get("activity") or {}
        start_coords = parse_latlng((activity.get("start") or {}).get("latLng"))
        end_coords = parse_latlng((activity.get("end") or {}).get("latLng"))
        path_points = slice_path_points(
            point_times,
            point_in_poland,
            point_countries,
            start,
            end,
        )

        start_in_poland = None
        start_country = None
        if start_coords:
            lat, lng = start_coords
            start_in_poland = point_in_polygons(lat, lng, home_polygons)
            _, start_country = lookup_country(lat, lng, countries, country_cache)

        end_in_poland = None
        end_country = None
        if end_coords:
            lat, lng = end_coords
            end_in_poland = point_in_polygons(lat, lng, home_polygons)
            _, end_country = lookup_country(lat, lng, countries, country_cache)

        if start_in_poland is None and path_points:
            start_in_poland = path_points[0][1]
            start_country = path_points[0][2]
        if end_in_poland is None and path_points:
            end_in_poland = path_points[-1][1]
            end_country = path_points[-1][2]
        if start_in_poland is None and end_in_poland is not None:
            start_in_poland = end_in_poland
        if end_in_poland is None and start_in_poland is not None:
            end_in_poland = start_in_poland
        if start_country is None and end_country is not None:
            start_country = end_country
        if end_country is None and start_country is not None:
            end_country = start_country
        if start_in_poland is None or end_in_poland is None:
            stats["skipped_activity_hours"] += duration_hours
            continue

        timeline = [
            (start, start_in_poland, start_country or "Unknown"),
            *path_points,
            (end, end_in_poland, end_country or "Unknown"),
        ]
        for idx in range(len(timeline) - 1):
            left_time, left_in_poland, left_country = timeline[idx]
            right_time, right_in_poland, right_country = timeline[idx + 1]
            add_span_with_location(
                left_time,
                left_in_poland,
                left_country,
                right_time,
                right_in_poland,
                right_country,
                day_hours,
                day_country_hours,
                interval_rows,
                "activity",
            )
        stats["activity_hours"] += duration_hours

    normalized_unknown_rows = fill_unknown_interval_countries(interval_rows)
    day_country_hours = rebuild_day_country_hours(interval_rows)
    day_rows = build_day_rows(day_hours, day_country_hours)
    trip_rows = build_trip_rows(day_rows)
    report_rows = build_trip_report_rows(trip_rows, interval_rows)

    days_output = Path(args.days_output)
    intervals_output = Path(args.intervals_output)
    trips_output = Path(args.trips_output)
    report_output = Path(args.report_output)
    analysis_start = cutoff.date().isoformat()
    days_md_output = days_output.with_suffix(".md")
    trips_md_output = trips_output.with_suffix(".md")
    report_md_output = report_output.with_suffix(".md")

    write_days_csv(days_output, day_rows)
    write_days_md(days_md_output, day_rows, analysis_start, home_country)
    write_intervals_csv(intervals_output, interval_rows)
    write_trips_csv(trips_output, trip_rows)
    write_trips_md(trips_md_output, trip_rows, analysis_start, home_country)
    write_report_csv(report_output, report_rows)
    write_report_md(report_md_output, report_rows, analysis_start, home_country)

    total_hours = sum(day_hours.values())
    total_days = len(day_rows)
    print(f"Analysis start (Warsaw): {cutoff.date().isoformat()}")
    print(f"Timeline path points used: {len(point_times)}")
    print(f"Country cache size: {len(country_cache)}")
    print(f"Unknown interval rows normalized: {normalized_unknown_rows}")
    print(f"Home country: {home_country}")
    print(f"Days outside home country: {total_days}")
    print(f"Trips outside home country: {len(trip_rows)}")
    print(f"Total hours outside home country: {total_hours:.2f}")
    print(f"Skipped visit hours: {stats['skipped_visit_hours']:.2f}")
    print(f"Skipped activity hours: {stats['skipped_activity_hours']:.2f}")
    print(f"Days CSV: {days_output}")
    print(f"Days MD: {days_md_output}")
    print(f"Intervals CSV: {intervals_output}")
    print(f"Trips CSV: {trips_output}")
    print(f"Trips MD: {trips_md_output}")
    print(f"Report CSV: {report_output}")
    print(f"Report MD: {report_md_output}")


if __name__ == "__main__":
    main()
