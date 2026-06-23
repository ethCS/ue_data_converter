"""
Smoke / Air Quality Data Converter — CSV / delimited format
============================================================
Converts tabular smoke and air quality observation or forecast data (PM2.5,
PM10, optical depth, etc.) into Unreal Engine-ready per-frame NDJSON files.

Supported input
---------------
- Single CSV/TSV/TXT file
- Directory of CSV files

Required columns (flexible matching)
-------------------------------------
  datetime  : date/time string (ISO-8601 or common formats)
  lat       : decimal latitude
  lon       : decimal longitude
  pm25  OR  pm2_5 : PM2.5 concentration (μg/m³)  ← primary pollutant

Optional columns
----------------
  pm10             : PM10 concentration (μg/m³)
  aod / aot        : aerosol optical depth (dimensionless)
  height / top     : smoke plume top height (m)
  base             : smoke plume base height (m)
  mass             : smoke column mass (g/m²)
  source_id        : fire or emission source identifier
  aqi              : air quality index (computed if absent)

Output layout
-------------
<output_dir>/
  metadata.json
  frames/
    YYYY-MM-DD_HHMM.ndjson    – one line per observation per frame
  index/
    temporal_index.json
  summary/
    daily_stats.ndjson        – daily PM2.5 stats + worst AQI category
"""

from __future__ import annotations

import csv
import io
import json
import math
import traceback
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

from .base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate
from .registry import ConverterRegistry


# ── Column aliases ────────────────────────────────────────────────────────────

_DATETIME_ALIASES = {"datetime", "date_time", "time", "timestamp", "date", "valid_time",
                     "obs_time", "forecast_time", "valid"}
_LAT_ALIASES      = {"lat", "latitude", "y", "lat_dd"}
_LON_ALIASES      = {"lon", "longitude", "long", "x", "lon_dd"}
_PM25_ALIASES     = {"pm25", "pm2_5", "pm2.5", "pm25_ugm3", "pm2_5_ugm3", "conc_pm25",
                     "pm2_5_conc", "smoke_pm25", "ug_m3", "ugm3"}
_PM10_ALIASES     = {"pm10", "pm10_ugm3", "pm10_conc"}
_AOD_ALIASES      = {"aod", "aot", "aerosol_optical_depth", "optical_depth",
                     "smoke_aod", "total_aod"}
_HEIGHT_ALIASES   = {"height", "plume_height", "smoke_height", "top_height",
                     "smoke_top", "top", "ceiling_m"}
_BASE_ALIASES     = {"base", "plume_base", "smoke_base", "base_height", "bottom"}
_MASS_ALIASES     = {"mass", "smoke_mass", "column_mass", "mass_loading", "loading"}
_SRC_ALIASES      = {"source_id", "source", "fire_id", "event_id", "station_id", "site_id"}
_AQI_ALIASES      = {"aqi", "air_quality_index"}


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
    for fmt in [
        "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%MZ", "%Y-%m-%dT%H:%M",
        "%Y-%m-%d", "%m/%d/%Y %H:%M", "%m/%d/%Y",
        "%Y%m%d%H%M", "%Y%m%d_%H%M", "%Y%m%d",
    ]:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _frame_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d_%H%M")


# ── EPA PM2.5 → AQI conversion ────────────────────────────────────────────────

_PM25_BREAKPOINTS = [
    (0.0,   12.0,   0,   50,  "Good"),
    (12.1,  35.4,   51,  100, "Moderate"),
    (35.5,  55.4,  101,  150, "Unhealthy for Sensitive Groups"),
    (55.5, 150.4,  151,  200, "Unhealthy"),
    (150.5, 250.4, 201,  300, "Very Unhealthy"),
    (250.5, 350.4, 301,  400, "Hazardous"),
    (350.5, 500.4, 401,  500, "Hazardous"),
]


def _pm25_to_aqi(pm25: float) -> tuple[int, str]:
    """Return (AQI integer, category string) for a PM2.5 concentration."""
    pm25 = min(max(pm25, 0.0), 500.4)
    for c_lo, c_hi, i_lo, i_hi, cat in _PM25_BREAKPOINTS:
        if c_lo <= pm25 <= c_hi:
            aqi = round(((i_hi - i_lo) / (c_hi - c_lo)) * (pm25 - c_lo) + i_lo)
            return aqi, cat
    return 500, "Hazardous"


def _detect_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t|;")
    except csv.Error:
        return csv.excel


def _iter_csv_files(input_path: Path) -> Iterator[Path]:
    if input_path.is_file() and input_path.suffix.lower() in (".csv", ".tsv", ".txt", ".dat"):
        yield input_path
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


# ── Converter ─────────────────────────────────────────────────────────────────

class SmokeCSVConverter(DataConverter):
    name = "Smoke / Air Quality (CSV)"
    description = (
        "Converts smoke and air quality observation or forecast CSV files into "
        "Unreal Engine-ready per-frame NDJSON files. Computes EPA AQI from "
        "PM2.5 concentrations automatically."
    )
    version = "1.0.0"
    supported_extensions = [".csv", ".tsv", ".txt"]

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
                "key": "compute_aqi",
                "label": "Compute EPA AQI from PM2.5 (US standard)",
                "type": "bool",
                "default": True,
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
                "key": "concentration_unit",
                "label": "Input PM2.5 / PM10 unit",
                "type": "choice",
                "default": "ugm3",
                "choices": [
                    ("μg/m³  (micrograms per cubic metre)", "ugm3"),
                    ("mg/m³  (milligrams per cubic metre)", "mgm3"),
                    ("ppb  (parts per billion, approx)", "ppb"),
                ],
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
        compute_aqi = options.get("compute_aqi", True)
        prec_str = options.get("round_precision", "4")
        coord_prec = None if prec_str == "full" else int(prec_str)
        conc_unit = options.get("concentration_unit", "ugm3")

        # Convert to μg/m³
        unit_factor = {"ugm3": 1.0, "mgm3": 1000.0, "ppb": 1.8}  # ppb ≈ 1.8 for PM2.5
        to_ugm3 = unit_factor.get(conc_unit, 1.0)

        try:
            return self._run(
                input_path, output_dir, compute_aqi, coord_prec, to_ugm3,
                progress_cb, cancelled, result,
            )
        except Exception as exc:
            result.success = False
            result.message = f"Unexpected error: {exc}"
            result.errors.append(traceback.format_exc())
            return result

    def _run(
        self, input_path, output_dir, compute_aqi, coord_prec, to_ugm3,
        progress_cb, cancelled, result,
    ) -> ConversionResult:

        progress_cb(ProgressUpdate(0.0, "Scanning input files…"))
        csv_files = list(_iter_csv_files(input_path))
        if not csv_files:
            result.message = "No CSV/TSV/TXT files found."
            return result

        progress_cb(ProgressUpdate(0.02, f"Found {len(csv_files)} file(s), counting rows…"))
        total_lines = sum(_count_lines(p) for p in csv_files)
        progress_cb(ProgressUpdate(0.04, f"Estimated {total_lines:,} data rows."))

        frames_dir   = output_dir / "frames"
        index_dir    = output_dir / "index"
        summary_dir  = output_dir / "summary"
        for d in [frames_dir, index_dir, summary_dir]:
            d.mkdir(parents=True, exist_ok=True)

        frame_handles: dict[str, io.TextIOWrapper] = {}
        frame_times: dict[str, datetime] = {}
        daily_stats: dict[str, dict] = defaultdict(lambda: {
            "count": 0, "pm25_sum": 0.0, "pm25_max": 0.0, "pm25_min": float("inf"),
            "worst_aqi": 0, "worst_category": "Good",
        })

        lat_min = float("inf"); lat_max = float("-inf")
        lon_min = float("inf"); lon_max = float("-inf")
        time_min: Optional[datetime] = None
        time_max: Optional[datetime] = None
        records_written = 0
        lines_processed = 0
        warnings: list[str] = []

        PROCESS_END = 0.88

        try:
            for csv_path in csv_files:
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
                    col_dt   = _match_col(hdrs, _DATETIME_ALIASES)
                    col_lat  = _match_col(hdrs, _LAT_ALIASES)
                    col_lon  = _match_col(hdrs, _LON_ALIASES)
                    col_pm25 = _match_col(hdrs, _PM25_ALIASES)
                    col_pm10 = _match_col(hdrs, _PM10_ALIASES)
                    col_aod  = _match_col(hdrs, _AOD_ALIASES)
                    col_top  = _match_col(hdrs, _HEIGHT_ALIASES)
                    col_base = _match_col(hdrs, _BASE_ALIASES)
                    col_mass = _match_col(hdrs, _MASS_ALIASES)
                    col_src  = _match_col(hdrs, _SRC_ALIASES)
                    col_aqi_in = _match_col(hdrs, _AQI_ALIASES)

                    if col_lat is None or col_lon is None:
                        warnings.append(f"Skipped {csv_path.name}: no lat/lon columns. Found: {hdrs}")
                        continue
                    if col_pm25 is None and col_aod is None:
                        warnings.append(
                            f"Skipped {csv_path.name}: no PM2.5 or AOD column. Found: {hdrs}"
                        )
                        continue

                    for row in reader:
                        lines_processed += 1
                        if lines_processed % 5000 == 0:
                            frac = 0.04 + (lines_processed / total_lines) * (PROCESS_END - 0.04)
                            progress_cb(ProgressUpdate(
                                min(frac, PROCESS_END),
                                "Processing smoke records…",
                                f"{lines_processed:,} / {total_lines:,}",
                            ))
                            if cancelled():
                                result.message = "Cancelled by user."
                                return result

                        lat = _safe_float(row.get(col_lat, ""))
                        lon = _safe_float(row.get(col_lon, ""))
                        if lat is None or lon is None:
                            continue

                        pm25_raw = _safe_float(row.get(col_pm25, "") if col_pm25 else "")
                        pm25 = (pm25_raw * to_ugm3) if pm25_raw is not None else None
                        if pm25 is None and col_aod is None:
                            continue

                        dt_raw = row.get(col_dt, "").strip() if col_dt else ""
                        dt = _parse_datetime(dt_raw) if dt_raw else None
                        fkey = _frame_key(dt) if dt else "unknown_time"

                        def _r(v):
                            return round(v, coord_prec) if coord_prec is not None else v

                        record: dict = {
                            "lat": _r(lat),
                            "lon": _r(lon),
                        }

                        if pm25 is not None:
                            record["pm25_ugm3"] = round(pm25, 4)
                            if compute_aqi:
                                aqi_val, aqi_cat = _pm25_to_aqi(pm25)
                                record["aqi"] = aqi_val
                                record["aqi_category"] = aqi_cat

                        # Optional columns
                        pm10_raw = _safe_float(row.get(col_pm10, "") if col_pm10 else "")
                        if pm10_raw is not None:
                            record["pm10_ugm3"] = round(pm10_raw * to_ugm3, 4)

                        aod = _safe_float(row.get(col_aod, "") if col_aod else "")
                        if aod is not None:
                            record["aerosol_optical_depth"] = round(aod, 6)

                        top = _safe_float(row.get(col_top, "") if col_top else "")
                        if top is not None:
                            record["plume_top_m"] = round(top, 1)

                        base = _safe_float(row.get(col_base, "") if col_base else "")
                        if base is not None:
                            record["plume_base_m"] = round(base, 1)

                        mass = _safe_float(row.get(col_mass, "") if col_mass else "")
                        if mass is not None:
                            record["column_mass_gm2"] = round(mass, 6)

                        src = (row.get(col_src, "") or "").strip() if col_src else ""
                        if src:
                            record["source_id"] = src

                        # Pre-supplied AQI (use if not computing from PM2.5)
                        if not compute_aqi and col_aqi_in:
                            aqi_pre = _safe_float(row.get(col_aqi_in, ""))
                            if aqi_pre is not None:
                                record["aqi"] = int(aqi_pre)

                        # Write to frame
                        if fkey not in frame_handles:
                            frame_handles[fkey] = open(
                                frames_dir / f"{fkey}.ndjson", "w", encoding="utf-8"
                            )
                            if dt:
                                frame_times[fkey] = dt

                        frame_handles[fkey].write(
                            json.dumps(record, separators=(",", ":")) + "\n"
                        )

                        lat_min = min(lat_min, lat); lat_max = max(lat_max, lat)
                        lon_min = min(lon_min, lon); lon_max = max(lon_max, lon)
                        if dt:
                            time_min = dt if time_min is None else min(time_min, dt)
                            time_max = dt if time_max is None else max(time_max, dt)

                        if dt and pm25 is not None:
                            dkey = dt.strftime("%Y-%m-%d")
                            ds = daily_stats[dkey]
                            ds["count"] += 1
                            ds["pm25_sum"] += pm25
                            ds["pm25_max"] = max(ds["pm25_max"], pm25)
                            ds["pm25_min"] = min(ds["pm25_min"], pm25)
                            aqi_v, aqi_c = _pm25_to_aqi(pm25)
                            if aqi_v > ds["worst_aqi"]:
                                ds["worst_aqi"] = aqi_v
                                ds["worst_category"] = aqi_c

                        records_written += 1

        finally:
            for fh in frame_handles.values():
                try: fh.close()
                except Exception: pass

        if records_written == 0:
            result.message = (
                "No valid smoke records found. "
                "Ensure columns include lat, lon, and at least pm25 or aod."
            )
            result.warnings = warnings
            return result

        progress_cb(ProgressUpdate(PROCESS_END, f"Processed {records_written:,} smoke records"))

        # ── Temporal index ──────────────────────────────────────────────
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

        # ── Daily stats ─────────────────────────────────────────────────
        progress_cb(ProgressUpdate(0.93, "Writing daily statistics…"))
        stats_path = summary_dir / "daily_stats.ndjson"
        with open(stats_path, "w", encoding="utf-8") as f:
            for dkey in sorted(daily_stats.keys()):
                ds = daily_stats[dkey]
                count = ds["count"]
                rec = {
                    "date":           dkey,
                    "obs_count":      count,
                    "avg_pm25_ugm3":  round(ds["pm25_sum"] / count, 4) if count else 0.0,
                    "max_pm25_ugm3":  round(ds["pm25_max"], 4),
                    "min_pm25_ugm3":  round(ds["pm25_min"], 4) if ds["pm25_min"] != float("inf") else 0.0,
                    "worst_aqi":      ds["worst_aqi"],
                    "worst_category": ds["worst_category"],
                }
                f.write(json.dumps(rec, separators=(",", ":")) + "\n")
        result.output_files.append(stats_path)
        result.output_files.extend(frames_dir / f"{k}.ndjson" for k in sorted(frame_handles))

        # ── Metadata ────────────────────────────────────────────────────
        progress_cb(ProgressUpdate(0.96, "Writing metadata…"))
        metadata = {
            "data_type":         "smoke",
            "converter":         self.name,
            "converter_version": self.version,
            "source_files":      [str(p) for p in csv_files],
            "records":           records_written,
            "frames":            len(frame_handles),
            "bounds": {
                "lat_min": lat_min, "lat_max": lat_max,
                "lon_min": lon_min, "lon_max": lon_max,
            },
            "time_range": {
                "start": time_min.strftime("%Y-%m-%dT%H:%M:%S") if time_min else None,
                "end":   time_max.strftime("%Y-%m-%dT%H:%M:%S") if time_max else None,
            },
            "units": {
                "pm25_ugm3":            "μg/m³ (micrograms per cubic metre)",
                "pm10_ugm3":            "μg/m³",
                "aerosol_optical_depth": "dimensionless (0.0 – ~5.0)",
                "plume_top_m":          "metres above ground",
                "plume_base_m":         "metres above ground",
                "column_mass_gm2":      "g/m²",
            },
            "aqi_standard": "EPA US AQI (computed from PM2.5 breakpoints)" if True else "none",
            "output_schema": {
                "frames/": "Per-time-step NDJSON — one line per observation",
                "index/temporal_index.json": "Sorted list of frame files",
                "summary/daily_stats.ndjson": "Daily PM2.5 + AQI statistics",
                "metadata.json": "This file",
            },
        }
        meta_path = output_dir / "metadata.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2)
        result.output_files.append(meta_path)

        progress_cb(ProgressUpdate(1.0, "Smoke conversion complete.", f"{records_written:,} records"))

        result.success = True
        result.records_processed = records_written
        result.warnings = warnings
        result.message = (
            f"Converted {records_written:,} smoke/air quality observations "
            f"into {len(frame_handles)} time frame(s)."
        )
        return result


ConverterRegistry.register(SmokeCSVConverter)
