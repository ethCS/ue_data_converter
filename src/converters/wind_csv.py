"""
Wind Data Converter — CSV / delimited format
=============================================
Converts tabular wind observation or forecast data into Unreal Engine-ready
NDJSON files organized by time frame.

Supported input
---------------
- A single CSV/TSV/TXT file
- A directory of CSV files (one per time step, or all-in-one)

Required columns (flexible header matching)
-------------------------------------------
  datetime  : ISO-8601 or common date/time string
  lat       : decimal latitude
  lon       : decimal longitude
  u  OR  u_ms : eastward wind component (m/s)
  v  OR  v_ms : northward wind component (m/s)

Optional columns
----------------
  speed / wind_speed : wind speed (m/s) — computed if absent
  direction / dir    : meteorological wind direction (° from N) — computed
  elevation / height / alt : height above ground (m)
  pressure / level   : pressure level (hPa)

Output layout
-------------
<output_dir>/
  metadata.json                   – dataset info, bounds, time range, units
  frames/
    YYYY-MM-DD_HHMM.ndjson        – one line per observation point per frame
  index/
    temporal_index.json           – sorted list of frames with time ranges
  summary/
    daily_stats.ndjson            – daily max/avg/min wind per day
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import traceback
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

from .base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate
from .registry import ConverterRegistry


# ── Column name aliases ───────────────────────────────────────────────────────

_DATETIME_ALIASES = {"datetime", "date_time", "time", "timestamp", "date", "valid_time",
                     "obs_time", "forecast_time", "valid"}
_LAT_ALIASES      = {"lat", "latitude", "y", "lat_dd", "latitude_dd"}
_LON_ALIASES      = {"lon", "longitude", "long", "x", "lon_dd", "longitude_dd"}
_U_ALIASES        = {"u", "u_ms", "u_wind", "uwnd", "eastward_wind", "u10", "u_component",
                     "u_component_of_wind"}
_V_ALIASES        = {"v", "v_ms", "v_wind", "vwnd", "northward_wind", "v10", "v_component",
                     "v_component_of_wind"}
_SPEED_ALIASES    = {"speed", "wind_speed", "wspd", "ws", "windspeed", "spd"}
_DIR_ALIASES      = {"direction", "dir", "wind_dir", "wdir", "wind_direction", "dir_deg"}
_ELEV_ALIASES     = {"elevation", "height", "alt", "altitude", "elev", "height_m", "z"}
_PRES_ALIASES     = {"pressure", "level", "pres", "pressure_hpa", "press_hpa"}


def _match_col(headers: list[str], aliases: set[str]) -> Optional[str]:
    for h in headers:
        if h.lower().strip() in aliases:
            return h
    return None


def _safe_float(val, default: Optional[float] = None) -> Optional[float]:
    try:
        v = float(str(val).strip())
        return v if math.isfinite(v) else default
    except (ValueError, TypeError):
        return default


def _parse_datetime(raw: str) -> Optional[datetime]:
    raw = raw.strip()
    formats = [
        "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M",
        "%Y-%m-%d", "%m/%d/%Y %H:%M", "%m/%d/%Y",
        "%Y%m%d%H%M", "%Y%m%d_%H%M", "%Y%m%d",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _frame_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d_%H%M")


def _compute_speed(u: float, v: float) -> float:
    return round(math.sqrt(u * u + v * v), 4)


def _compute_direction(u: float, v: float) -> float:
    """Meteorological wind direction: direction FROM which wind blows, 0=N, 90=E."""
    deg = math.degrees(math.atan2(-u, -v)) % 360
    return round(deg, 2)


def _aqi_category(speed_ms: float) -> str:
    """Map wind speed to Beaufort scale description."""
    bft = [
        (0.5, "Calm"), (1.5, "Light air"), (3.3, "Light breeze"),
        (5.4, "Gentle breeze"), (7.9, "Moderate breeze"), (10.7, "Fresh breeze"),
        (13.8, "Strong breeze"), (17.1, "Near gale"), (20.7, "Gale"),
        (24.4, "Strong gale"), (28.4, "Storm"), (32.6, "Violent storm"),
    ]
    for threshold, label in bft:
        if speed_ms <= threshold:
            return label
    return "Hurricane force"


# ── CSV reader ────────────────────────────────────────────────────────────────

def _detect_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t|;")
    except csv.Error:
        return csv.excel


def _iter_csv_files(input_path: Path) -> Iterator[Path]:
    if input_path.is_file():
        if input_path.suffix.lower() in (".csv", ".tsv", ".txt", ".dat"):
            yield input_path
        elif input_path.suffix.lower() == ".zip":
            # Will be handled by caller
            pass
    elif input_path.is_dir():
        for p in sorted(input_path.rglob("*")):
            if p.suffix.lower() in (".csv", ".tsv", ".txt", ".dat"):
                yield p


def _count_lines(path: Path) -> int:
    count = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            count += chunk.count(b"\n")
    return max(count, 1)


# ── Main converter ────────────────────────────────────────────────────────────

class WindCSVConverter(DataConverter):
    name = "Wind Data (CSV)"
    description = (
        "Converts tabular wind observation or model-output CSV files into "
        "Unreal Engine-ready per-frame NDJSON files with wind vectors, speed, "
        "direction, and Beaufort scale annotations."
    )
    version = "1.0.0"
    supported_extensions = [".csv", ".tsv", ".txt", ".zip"]

    @classmethod
    def can_handle(cls, input_path: Path) -> bool:
        if not input_path.exists():
            return False
        if input_path.is_file():
            return input_path.suffix.lower() in (".csv", ".tsv", ".txt", ".dat")
        if input_path.is_dir():
            return any(
                p.suffix.lower() in (".csv", ".tsv", ".txt", ".dat")
                for p in input_path.rglob("*")
            )
        return False

    @classmethod
    def get_options_schema(cls) -> list[dict]:
        return [
            {
                "key": "speed_unit",
                "label": "Input speed unit (if speed column present)",
                "type": "choice",
                "default": "ms",
                "choices": [
                    ("m/s  (metres per second)", "ms"),
                    ("knots", "knots"),
                    ("mph  (miles per hour)", "mph"),
                    ("km/h  (kilometres per hour)", "kmh"),
                ],
            },
            {
                "key": "round_precision",
                "label": "Coordinate precision",
                "type": "choice",
                "default": "4",
                "choices": [
                    ("Full precision", "full"),
                    ("4 decimal places (~11 m)", "4"),
                    ("3 decimal places (~111 m)", "3"),
                    ("2 decimal places (~1 km)", "2"),
                ],
            },
            {
                "key": "include_beaufort",
                "label": "Include Beaufort scale label",
                "type": "bool",
                "default": True,
            },
        ]

    def convert(
        self,
        input_path: Path,
        options: ConversionOptions,
        progress_cb: Callable[[ProgressUpdate], None],
        cancelled: Callable[[], bool],
    ) -> ConversionResult:
        result = ConversionResult(success=False, message="")
        output_dir = options.output_dir
        speed_unit = options.get("speed_unit", "ms")
        prec_str = options.get("round_precision", "4")
        coord_prec = None if prec_str == "full" else int(prec_str)
        include_beaufort = options.get("include_beaufort", True)

        unit_factor = {"ms": 1.0, "knots": 0.514444, "mph": 0.44704, "kmh": 0.277778}
        to_ms = unit_factor.get(speed_unit, 1.0)

        try:
            return self._run(
                input_path, output_dir, to_ms, coord_prec, include_beaufort,
                progress_cb, cancelled, result,
            )
        except Exception as exc:
            result.success = False
            result.message = f"Unexpected error: {exc}"
            result.errors.append(traceback.format_exc())
            return result

    def _run(
        self, input_path, output_dir, to_ms, coord_prec, include_beaufort,
        progress_cb, cancelled, result,
    ) -> ConversionResult:

        progress_cb(ProgressUpdate(0.0, "Scanning input files…"))

        csv_files = list(_iter_csv_files(input_path))
        if not csv_files:
            result.message = "No CSV/TSV/TXT files found in the input path."
            return result

        # Estimate total lines for progress
        progress_cb(ProgressUpdate(0.02, f"Found {len(csv_files)} file(s), counting rows…"))
        total_lines = sum(_count_lines(p) for p in csv_files)
        progress_cb(ProgressUpdate(0.04, f"Estimated {total_lines:,} data rows to process."))

        frames_dir = output_dir / "frames"
        index_dir = output_dir / "index"
        summary_dir = output_dir / "summary"
        for d in [frames_dir, index_dir, summary_dir]:
            d.mkdir(parents=True, exist_ok=True)

        # frame_key → open file handle
        frame_handles: dict[str, io.TextIOWrapper] = {}
        # frame_key → datetime
        frame_times: dict[str, datetime] = {}
        # date_str → {count, speed_sum, speed_max, speed_min}
        daily_stats: dict[str, dict] = defaultdict(lambda: {
            "count": 0, "speed_sum": 0.0, "speed_max": 0.0, "speed_min": float("inf"),
        })

        # Metadata accumulators
        lat_min = float("inf"); lat_max = float("-inf")
        lon_min = float("inf"); lon_max = float("-inf")
        time_min: Optional[datetime] = None
        time_max: Optional[datetime] = None
        records_written = 0
        lines_processed = 0
        warnings: list[str] = []

        PROCESS_END = 0.88

        try:
            for file_idx, csv_path in enumerate(csv_files):
                if cancelled():
                    result.message = "Cancelled by user."
                    return result

                with open(csv_path, "r", encoding="utf-8-sig", errors="replace") as f:
                    sample = f.read(4096)
                    f.seek(0)
                    dialect = _detect_dialect(sample)
                    reader = csv.DictReader(f, dialect=dialect)

                    if reader.fieldnames is None:
                        warnings.append(f"Skipped {csv_path.name}: no header row")
                        continue

                    hdrs = list(reader.fieldnames)
                    col_dt    = _match_col(hdrs, _DATETIME_ALIASES)
                    col_lat   = _match_col(hdrs, _LAT_ALIASES)
                    col_lon   = _match_col(hdrs, _LON_ALIASES)
                    col_u     = _match_col(hdrs, _U_ALIASES)
                    col_v     = _match_col(hdrs, _V_ALIASES)
                    col_spd   = _match_col(hdrs, _SPEED_ALIASES)
                    col_dir   = _match_col(hdrs, _DIR_ALIASES)
                    col_elev  = _match_col(hdrs, _ELEV_ALIASES)
                    col_pres  = _match_col(hdrs, _PRES_ALIASES)

                    if col_lat is None or col_lon is None:
                        warnings.append(f"Skipped {csv_path.name}: no lat/lon columns found")
                        continue
                    if col_u is None or col_v is None:
                        warnings.append(
                            f"Skipped {csv_path.name}: no u/v wind component columns. "
                            f"Available: {hdrs}"
                        )
                        continue

                    for row_idx, row in enumerate(reader):
                        lines_processed += 1

                        if lines_processed % 5000 == 0:
                            frac = 0.04 + (lines_processed / total_lines) * (PROCESS_END - 0.04)
                            progress_cb(ProgressUpdate(
                                min(frac, PROCESS_END),
                                "Processing wind records…",
                                f"{lines_processed:,} / {total_lines:,}",
                            ))
                            if cancelled():
                                result.message = "Cancelled by user."
                                return result

                        lat = _safe_float(row.get(col_lat, ""))
                        lon = _safe_float(row.get(col_lon, ""))
                        u_raw = _safe_float(row.get(col_u, ""))
                        v_raw = _safe_float(row.get(col_v, ""))

                        if lat is None or lon is None or u_raw is None or v_raw is None:
                            continue

                        u_ms = u_raw * to_ms
                        v_ms = v_raw * to_ms

                        speed_raw = _safe_float(row.get(col_spd, "") if col_spd else "")
                        speed_ms = (speed_raw * to_ms) if speed_raw is not None \
                            else _compute_speed(u_ms, v_ms)

                        dir_deg = _safe_float(row.get(col_dir, "") if col_dir else "")
                        if dir_deg is None:
                            dir_deg = _compute_direction(u_ms, v_ms)

                        # Date handling
                        dt_raw = row.get(col_dt, "").strip() if col_dt else ""
                        dt = _parse_datetime(dt_raw) if dt_raw else None

                        fkey = _frame_key(dt) if dt else "unknown_time"

                        # Coordinate precision
                        def _r(v):
                            return round(v, coord_prec) if coord_prec is not None else v

                        record: dict = {
                            "lat":          _r(lat),
                            "lon":          _r(lon),
                            "u_ms":         round(u_ms, 4),
                            "v_ms":         round(v_ms, 4),
                            "speed_ms":     round(speed_ms, 4),
                            "direction_deg": dir_deg,
                        }

                        if include_beaufort:
                            record["beaufort"] = _aqi_category(speed_ms)

                        elev = _safe_float(row.get(col_elev, "") if col_elev else "")
                        if elev is not None:
                            record["elevation_m"] = elev

                        pres = _safe_float(row.get(col_pres, "") if col_pres else "")
                        if pres is not None:
                            record["pressure_hpa"] = pres

                        # Open/reuse frame file
                        if fkey not in frame_handles:
                            frame_handles[fkey] = open(
                                frames_dir / f"{fkey}.ndjson", "w", encoding="utf-8"
                            )
                            if dt:
                                frame_times[fkey] = dt

                        frame_handles[fkey].write(
                            json.dumps(record, separators=(",", ":")) + "\n"
                        )

                        # Update metadata accumulators
                        lat_min = min(lat_min, lat); lat_max = max(lat_max, lat)
                        lon_min = min(lon_min, lon); lon_max = max(lon_max, lon)
                        if dt:
                            time_min = dt if time_min is None else min(time_min, dt)
                            time_max = dt if time_max is None else max(time_max, dt)

                        # Daily stats
                        if dt:
                            dkey = dt.strftime("%Y-%m-%d")
                            ds = daily_stats[dkey]
                            ds["count"] += 1
                            ds["speed_sum"] += speed_ms
                            ds["speed_max"] = max(ds["speed_max"], speed_ms)
                            ds["speed_min"] = min(ds["speed_min"], speed_ms)

                        records_written += 1

        finally:
            for fh in frame_handles.values():
                try: fh.close()
                except Exception: pass

        if records_written == 0:
            result.message = "No valid wind records found. Check column names match expected format."
            result.warnings = warnings
            return result

        progress_cb(ProgressUpdate(PROCESS_END, f"Processed {records_written:,} wind records"))

        # ── Write temporal index ────────────────────────────────────────
        progress_cb(ProgressUpdate(0.90, "Writing temporal index…"))
        temporal_index = []
        for fkey in sorted(frame_times.keys()):
            dt = frame_times[fkey]
            fpath = frames_dir / f"{fkey}.ndjson"
            temporal_index.append({
                "frame":     fkey,
                "datetime":  dt.strftime("%Y-%m-%dT%H:%M:%S"),
                "file":      str(fpath.relative_to(output_dir).as_posix()),
                "size_bytes": fpath.stat().st_size if fpath.exists() else 0,
            })
        index_path = index_dir / "temporal_index.json"
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(temporal_index, f, indent=2)
        result.output_files.append(index_path)

        # ── Write daily stats ───────────────────────────────────────────
        progress_cb(ProgressUpdate(0.93, "Writing daily statistics…"))
        stats_path = summary_dir / "daily_stats.ndjson"
        with open(stats_path, "w", encoding="utf-8") as f:
            for dkey in sorted(daily_stats.keys()):
                ds = daily_stats[dkey]
                count = ds["count"]
                rec = {
                    "date":         dkey,
                    "obs_count":    count,
                    "avg_speed_ms": round(ds["speed_sum"] / count, 4) if count else 0.0,
                    "max_speed_ms": round(ds["speed_max"], 4),
                    "min_speed_ms": round(ds["speed_min"], 4) if ds["speed_min"] != float("inf") else 0.0,
                }
                f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        result.output_files.append(stats_path)
        result.output_files.extend(frames_dir / f"{k}.ndjson" for k in sorted(frame_handles))

        # ── Write metadata ──────────────────────────────────────────────
        progress_cb(ProgressUpdate(0.96, "Writing metadata…"))
        metadata = {
            "data_type":        "wind",
            "converter":        self.name,
            "converter_version": self.version,
            "source_files":     [str(p) for p in csv_files],
            "records":          records_written,
            "frames":           len(frame_handles),
            "bounds": {
                "lat_min": lat_min, "lat_max": lat_max,
                "lon_min": lon_min, "lon_max": lon_max,
            },
            "time_range": {
                "start": time_min.strftime("%Y-%m-%dT%H:%M:%S") if time_min else None,
                "end":   time_max.strftime("%Y-%m-%dT%H:%M:%S") if time_max else None,
            },
            "units": {
                "u_ms":         "m/s (eastward wind component)",
                "v_ms":         "m/s (northward wind component)",
                "speed_ms":     "m/s",
                "direction_deg": "degrees (meteorological, from N)",
                "elevation_m":  "metres above ground (if present)",
                "pressure_hpa": "hectopascals (if present)",
            },
            "output_schema": {
                "frames/": "Per-time-step NDJSON — one line per observation point",
                "index/temporal_index.json": "Sorted list of frame files",
                "summary/daily_stats.ndjson": "Daily wind statistics",
                "metadata.json": "This file",
            },
        }
        meta_path = output_dir / "metadata.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2)
        result.output_files.append(meta_path)

        progress_cb(ProgressUpdate(1.0, "Wind conversion complete.", f"{records_written:,} records"))

        result.success = True
        result.records_processed = records_written
        result.warnings = warnings
        result.message = (
            f"Converted {records_written:,} wind observations "
            f"into {len(frame_handles)} time frame(s)."
        )
        return result


ConverterRegistry.register(WindCSVConverter)
