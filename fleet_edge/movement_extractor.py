"""Movement history parser for official CSV/XLSX exports and DOM tables (Section 12)."""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import openpyxl

from core.business_contract import IST, MovementPoint
from core.vehicle_master import normalize_registration

TIMESTAMP_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)


def parse_timestamp(raw: Any) -> Optional[datetime]:
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=IST) if raw.tzinfo is None else raw.astimezone(IST)
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
    except ValueError:
        pass
    for fmt in TIMESTAMP_FORMATS:
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=IST)
        except ValueError:
            continue
    return None


def parse_movement_csv(csv_path: Path, expected_registration: str) -> list[MovementPoint]:
    points: list[MovementPoint] = []
    exp_reg = normalize_registration(expected_registration)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            pt = _row_dict_to_point(row, exp_reg)
            if pt is not None:
                points.append(pt)
    return points


def parse_movement_xlsx(xlsx_path: Path, expected_registration: str) -> list[MovementPoint]:
    points: list[MovementPoint] = []
    exp_reg = normalize_registration(expected_registration)
    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    try:
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            return []
        headers = [str(h or "").strip() for h in rows[0]]
        for r in rows[1:]:
            row_dict = {headers[i]: r[i] for i in range(min(len(headers), len(r)))}
            pt = _row_dict_to_point(row_dict, exp_reg)
            if pt is not None:
                points.append(pt)
    finally:
        wb.close()
    return points


def _find_col(row: dict[str, Any], candidates: tuple[str, ...]) -> Any:
    lower_map = {k.strip().lower(): v for k, v in row.items() if k}
    for c in candidates:
        for k, v in lower_map.items():
            if c in k:
                return v
    return None


def _row_dict_to_point(row: dict[str, Any], expected_reg: str) -> Optional[MovementPoint]:
    raw_ts = _find_col(row, ("timestamp", "date time", "datetime", "gps time", "time"))
    raw_lat = _find_col(row, ("latitude", "lat"))
    raw_lon = _find_col(row, ("longitude", "lon", "lng"))
    raw_reg = _find_col(row, ("registration", "vehicle", "truck"))

    ts = parse_timestamp(raw_ts)
    if ts is None or raw_lat is None or raw_lon is None:
        return None
    try:
        lat = float(raw_lat)
        lon = float(raw_lon)
    except (TypeError, ValueError):
        return None

    reg = normalize_registration(str(raw_reg)) if raw_reg else expected_reg
    raw_speed = _find_col(row, ("speed",))
    raw_odo = _find_col(row, ("odometer", "distance"))
    raw_fuel = _find_col(row, ("fuel", "diesel"))

    def _opt_float(val: Any) -> Optional[float]:
        if val is None or str(val).strip() == "":
            return None
        try:
            return float(val)
        except (TypeError, ValueError):
            return None

    try:
        return MovementPoint(
            vehicle_registration=reg,
            timestamp=ts,
            latitude=lat,
            longitude=lon,
            speed_kmph=_opt_float(raw_speed),
            odometer_km=_opt_float(raw_odo),
            cumulative_fuel_litres=_opt_float(raw_fuel),
        )
    except ValueError:
        return None
