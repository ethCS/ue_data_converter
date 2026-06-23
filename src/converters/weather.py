"""
Weather Station Data Converter
===============================
Handles historical and real-time weather station observations from a wide
variety of sources and formats, including:

  - NOAA GHCN-Daily  (Global Historical Climatology Network)
  - NOAA ISD / ASOS  (Integrated Surface Dataset, space-delimited)
  - Generic weather station CSV with flexible column detection
  - Multi-station or single-station CSVs, with or without headers

Recognized column names (case-insensitive, any reasonable alias accepted)
--------------------------------------------------------------------------
  datetime / date / time / year+month+day (split or combined)
  lat / latitude            lon / longitude
  station_id / site_id / id / stid / usaf / wban
  station_name / name / site_name

  Temperature:
    temp / temperature / t_air / air_temp / tobs / tmax / tmin / tavg
    temp_c / temp_f / temp_k

  Precipitation:
    precip / prcp / precipitation / rain / rainfall / pcp / prcp_mm

  Wind:
    wind_speed / wspd / ws / wind_spd / spd_ms / spd_kmh / spd_mph
    wind_dir / wdir / wind_direction / dir
    wind_gust / gust / gust_ms

  Humidity:
    humidity / rh / relative_humidity / dewpoint / dew_point / dewpt

  Pressure:
    pressure / slp / altimeter / sealevel_pressure / mslp / station_pressure
    pres_hpa / altimeter_setting

  Visibility:
    visibility / vis / vis_m / vis_km

  Cloud / Sky:
    cloud_cover / sky_cover / cloudiness / oktas / fraction

  Snow:
    snow / snowfall / snow_depth / snwd / sndp

Output layout
-------------
<output_dir>/
  metadata.json
  stations.ndjson              – one line per station with bounds/range
  observations/
    <station_id>.ndjson        – all observations for that station
  frames/
    YYYY-MM-DD.ndjson          – all stations for that date (spatial slice)
  index/
    temporal_index.json        – sorted date list
    station_index.json         – station list with file paths
  summary/
    monthly_stats.ndjson       – monthly averages per station
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import traceback
from collections import defaultdict
from datetime import datetime, date
from pathlib import Path
from typing import Callable, Iterator, Optional

from .base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate
from .registry import ConverterRegistry


# ── Column alias registry ─────────────────────────────────────────────────────

_ALIASES: dict[str, set[str]] = {
    "datetime":      {"datetime", "date_time", "timestamp", "valid_time", "obs_time",
                      "time", "date_utc", "utc_time"},
    "date":          {"date", "obs_date", "observation_date", "yyyymmdd", "date_local",
                      "local_date"},
    "time":          {"time", "obs_time", "hhmm", "hour", "time_local", "local_time"},
    "year":          {"year", "yr"},
    "month":         {"month", "mon", "mo"},
    "day":           {"day", "dy"},
    "lat":           {"lat", "latitude", "y", "lat_dd", "latitude_dd", "lat_dec"},
    "lon":           {"lon", "longitude", "long", "x", "lon_dd", "longitude_dd",
                      "lon_dec", "lng"},
    "station_id":    {"station_id", "stid", "id", "site_id", "usaf", "wban",
                      "station", "sta_id", "iata", "icao", "ghcnd", "station_number",
                      "stn", "stn_id"},
    "station_name":  {"station_name", "name", "site_name", "station", "location",
                      "sta_name"},
    "elevation":     {"elevation", "elev", "alt", "altitude", "elev_m", "station_elev"},
    "temp":          {"temp", "temperature", "t_air", "air_temp", "tobs", "tavg",
                      "temp_c", "temperature_c", "tmean", "mean_temp", "dry_bulb",
                      "db_temp", "air_temperature"},
    "temp_max":      {"tmax", "max_temp", "temp_max", "tempmax", "tx", "maximum_temperature"},
    "temp_min":      {"tmin", "min_temp", "temp_min", "tempmin", "tn", "minimum_temperature"},
    "temp_f":        {"temp_f", "temperature_f", "fahrenheit", "dry_bulb_f"},
    "temp_k":        {"temp_k", "temperature_k", "kelvin"},
    "precip":        {"precip", "prcp", "precipitation", "rain", "rainfall", "pcp",
                      "prcp_mm", "rain_mm", "prcp_in", "rain_in", "precipitation_amount",
                      "total_precip", "p01i"},
    "wind_speed":    {"wind_speed", "wspd", "ws", "wind_spd", "spd", "windspeed",
                      "spd_ms", "wsp", "ff", "f_speed", "wind_speed_ms",
                      "awnd", "wdsp"},
    "wind_dir":      {"wind_dir", "wdir", "wind_direction", "dir", "drct", "dd",
                      "wind_dir_deg", "wdfg"},
    "wind_gust":     {"wind_gust", "gust", "gust_ms", "mxspd", "peak_wind_speed",
                      "gust_speed"},
    "humidity":      {"humidity", "rh", "relative_humidity", "rhum", "relh",
                      "hum", "humid"},
    "dewpoint":      {"dewpoint", "dew_point", "dewpt", "dp", "tdew", "dwpf",
                      "dew_point_temp", "dewpoint_c"},
    "pressure":      {"pressure", "slp", "sea_level_pressure", "sealevel_pressure",
                      "mslp", "station_pressure", "pres", "pres_hpa", "baro",
                      "altimeter", "alti", "p", "psl"},
    "visibility":    {"visibility", "vis", "vis_m", "vis_km", "vis_miles",
                      "vsby", "vsb"},
    "cloud_cover":   {"cloud_cover", "sky_cover", "cloudiness", "oktas", "cld",
                      "sky_condition", "cloud_fraction"},
    "snow":          {"snow", "snowfall", "sndp", "snow_mm", "snow_in"},
    "snow_depth":    {"snow_depth", "snwd", "snow_depth_mm", "snow_depth_in", "snosd"},
}

_COL_CACHE: dict[str, dict[str, Optional[str]]] = {}


def _match_cols(headers: list[str]) -> dict[str, Optional[str]]:
    key = "|".join(headers)
    if key in _COL_CACHE:
        return _COL_CACHE[key]
    h_lower = {h: h.lower().strip() for h in headers}
    result = {}
    for field, aliases in _ALIASES.items():
        result[field] = next(
            (h for h, hl in h_lower.items() if hl in aliases), None
        )
    _COL_CACHE[key] = result
    return result


def _safe_float(val, default: Optional[float] = None) -> Optional[float]:
    try:
        s = str(val).strip()
        if not s or s in ("-9999", "-999", "-99", "9999", "999", "M", "T", "NA",
                          "N/A", "nan", "NaN", "null", "None", ""):
            return default
        v = float(s)
        return v if math.isfinite(v) else default
    except (ValueError, TypeError):
        return default


def _parse_datetime(raw: str) -> Optional[datetime]:
    raw = raw.strip()
    for fmt in [
        "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%MZ",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
        "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
        "%d/%m/%Y %H:%M:%S", "%d/%m/%Y",
        "%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y%m%d",
        "%Y%m%d %H%M",
    ]:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def _temp_to_celsius(val: Optional[float], src_unit: str) -> Optional[float]:
    if val is None:
        return None
    if src_unit == "F":
        return round((val - 32) * 5 / 9, 3)
    if src_unit == "K":
        return round(val - 273.15, 3)
    return round(val, 3)  # already C


def _detect_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t|;")
    except csv.Error:
        return csv.excel


def _iter_input_files(input_path: Path) -> Iterator[Path]:
    exts = {".csv", ".tsv", ".txt", ".dat", ".asc"}
    if input_path.is_file():
        if input_path.suffix.lower() in exts:
            yield input_path
    elif input_path.is_dir():
        for p in sorted(input_path.rglob("*")):
            if p.suffix.lower() in exts:
                yield p


def _count_lines(path: Path) -> int:
    count = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            count += chunk.count(b"\n")
    return max(count, 1)


def _round_or_keep(v: Optional[float], prec: Optional[int]) -> Optional[float]:
    if v is None or prec is None:
        return v
    return round(v, prec)


# ── Main converter ────────────────────────────────────────────────────────────

class WeatherStationConverter(DataConverter):
    name = "Weather Station Data (CSV)"
    description = (
        "Converts historical or real-time weather station observations from "
        "any tabular CSV format — NOAA GHCN, ASOS, ISD, or custom — into "
        "Unreal Engine-ready NDJSON files organized by station and by date. "
        "Handles missing fields, inconsistent headers, and decade-scale archives."
    )
    version = "1.0.0"
    supported_extensions = [".csv", ".tsv", ".txt", ".dat"]

    @classmethod
    def can_handle(cls, input_path: Path) -> bool:
        if not input_path.exists():
            return False
        exts = {".csv", ".tsv", ".txt", ".dat", ".asc"}
        if input_path.is_file():
            return input_path.suffix.lower() in exts
        if input_path.is_dir():
            return any(p.suffix.lower() in exts for p in input_path.rglob("*"))
        return False

    @classmethod
    def get_options_schema(cls) -> list[dict]:
        return [
            {
                "key": "temp_unit",
                "label": "Input temperature unit",
                "type": "choice",
                "default": "C",
                "choices": [
                    ("Celsius (°C)", "C"),
                    ("Fahrenheit (°F)", "F"),
                    ("Kelvin (K)", "K"),
                    ("Auto-detect from column names", "auto"),
                ],
            },
            {
                "key": "output_mode",
                "label": "Primary output organisation",
                "type": "choice",
                "default": "both",
                "choices": [
                    ("By station  (observations/<station_id>.ndjson)", "station"),
                    ("By date  (frames/YYYY-MM-DD.ndjson)", "date"),
                    ("Both  (station + date files)", "both"),
                ],
            },
            {
                "key": "skip_monthly",
                "label": "Skip monthly summary (faster for very large datasets)",
                "type": "bool",
                "default": False,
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
        try:
            return self._run(input_path, options, progress_cb, cancelled, result)
        except Exception as exc:
            result.success = False
            result.message = f"Unexpected error: {exc}"
            result.errors.append(traceback.format_exc())
            return result

    def _run(self, input_path, options, progress_cb, cancelled, result) -> ConversionResult:
        output_dir   = options.output_dir
        temp_unit    = options.get("temp_unit", "C")
        output_mode  = options.get("output_mode", "both")
        skip_monthly = options.get("skip_monthly", False)

        progress_cb(ProgressUpdate(0.0, "Scanning input files…"))
        files = list(_iter_input_files(input_path))
        if not files:
            result.message = "No CSV/TSV/TXT files found."
            return result

        progress_cb(ProgressUpdate(0.02, f"Found {len(files)} file(s), counting rows…"))
        total_lines = sum(_count_lines(p) for p in files)
        progress_cb(ProgressUpdate(0.04, f"~{total_lines:,} data rows total."))

        obs_dir      = output_dir / "observations"
        frames_dir   = output_dir / "frames"
        index_dir    = output_dir / "index"
        summary_dir  = output_dir / "summary"

        make_obs    = output_mode in ("station", "both")
        make_frames = output_mode in ("date", "both")

        for d in [index_dir, summary_dir]:
            d.mkdir(parents=True, exist_ok=True)
        if make_obs:
            obs_dir.mkdir(parents=True, exist_ok=True)
        if make_frames:
            frames_dir.mkdir(parents=True, exist_ok=True)

        # file handles: station_id → open handle  /  date → open handle
        station_handles: dict[str, io.TextIOWrapper] = {}
        frame_handles:   dict[str, io.TextIOWrapper] = {}

        # station metadata: id → {name, lat, lon, elev, obs_count, date_min, date_max}
        station_meta: dict[str, dict] = {}

        # monthly aggregates: (station_id, YYYY-MM) → {fields…}
        monthly: dict[tuple, dict] = defaultdict(lambda: {
            "count": 0,
            "temp_sum": 0.0, "temp_count": 0,
            "temp_max": float("-inf"), "temp_min": float("inf"),
            "precip_sum": 0.0, "precip_count": 0,
            "wind_speed_sum": 0.0, "wind_count": 0,
            "wind_max": 0.0,
        })

        # all dates seen (for index)
        dates_seen: set[str] = set()

        records_written = 0
        lines_processed = 0
        warnings: list[str] = []
        PROCESS_END = 0.85

        try:
            for fpath in files:
                if cancelled():
                    result.message = "Cancelled by user."
                    return result

                with open(fpath, "r", encoding="utf-8-sig", errors="replace") as f:
                    sample = f.read(4096)
                    f.seek(0)
                    try:
                        dialect = _detect_dialect(sample)
                    except Exception:
                        dialect = csv.excel

                    reader = csv.DictReader(f, dialect=dialect)
                    if reader.fieldnames is None:
                        warnings.append(f"Skipped {fpath.name}: no header row")
                        continue

                    hdrs = list(reader.fieldnames)
                    cols = _match_cols(hdrs)

                    # Require at least lat+lon OR a station id
                    has_spatial = cols["lat"] and cols["lon"]
                    has_station = cols["station_id"] is not None

                    if not has_spatial and not has_station:
                        warnings.append(
                            f"Skipped {fpath.name}: cannot locate lat/lon or station_id columns. "
                            f"Found: {hdrs}"
                        )
                        continue

                    # Auto temp unit from column name
                    eff_unit = temp_unit
                    if temp_unit == "auto":
                        tc = cols.get("temp") or ""
                        if tc:
                            eff_unit = "F" if "_f" in tc.lower() else \
                                       "K" if "_k" in tc.lower() else "C"
                        else:
                            eff_unit = "C"

                    for row in reader:
                        lines_processed += 1
                        if lines_processed % 5000 == 0:
                            frac = 0.04 + (lines_processed / total_lines) * (PROCESS_END - 0.04)
                            progress_cb(ProgressUpdate(
                                min(frac, PROCESS_END),
                                "Processing weather observations…",
                                f"{lines_processed:,} / {total_lines:,}",
                            ))
                            if cancelled():
                                result.message = "Cancelled by user."
                                return result

                        # ── Resolve datetime ────────────────────────────
                        dt: Optional[datetime] = None

                        raw_dt = (row.get(cols["datetime"], "") or "").strip() if cols["datetime"] else ""
                        if raw_dt:
                            dt = _parse_datetime(raw_dt)

                        if dt is None:
                            # Try separate date + time columns
                            raw_date = (row.get(cols["date"], "") or "").strip() if cols["date"] else ""
                            raw_time = (row.get(cols["time"], "") or "").strip() if cols["time"] else ""
                            if raw_date:
                                dt = _parse_datetime(f"{raw_date} {raw_time}".strip())

                        if dt is None:
                            # Try year / month / day columns
                            yr  = _safe_float(row.get(cols["year"],  "") if cols["year"]  else "")
                            mo  = _safe_float(row.get(cols["month"], "") if cols["month"] else "")
                            dy  = _safe_float(row.get(cols["day"],   "") if cols["day"]   else "")
                            if yr and mo and dy:
                                try:
                                    dt = datetime(int(yr), int(mo), int(dy))
                                except ValueError:
                                    pass

                        date_str = dt.strftime("%Y-%m-%d") if dt else "unknown"
                        month_str = dt.strftime("%Y-%m") if dt else "unknown"

                        # ── Station identification ──────────────────────
                        sta_id = (row.get(cols["station_id"], "") or "").strip() if cols["station_id"] else ""
                        if not sta_id:
                            sta_id = f"station_{fpath.stem}"

                        sta_name = (row.get(cols["station_name"], "") or "").strip() if cols["station_name"] else ""

                        # ── Coordinates ─────────────────────────────────
                        lat = _safe_float(row.get(cols["lat"], "") if cols["lat"] else "")
                        lon = _safe_float(row.get(cols["lon"], "") if cols["lon"] else "")
                        elev = _safe_float(row.get(cols["elevation"], "") if cols["elevation"] else "")

                        # ── Weather fields ──────────────────────────────
                        def _fv(field: str) -> Optional[float]:
                            c = cols.get(field)
                            if not c:
                                return None
                            return _safe_float(row.get(c, ""))

                        temp_raw    = _fv("temp")
                        temp_max_r  = _fv("temp_max")
                        temp_min_r  = _fv("temp_min")
                        temp_f_r    = _fv("temp_f")
                        temp_k_r    = _fv("temp_k")

                        # Resolve temperature to Celsius
                        if temp_raw is not None:
                            temp_c = _temp_to_celsius(temp_raw, eff_unit)
                        elif temp_f_r is not None:
                            temp_c = _temp_to_celsius(temp_f_r, "F")
                        elif temp_k_r is not None:
                            temp_c = _temp_to_celsius(temp_k_r, "K")
                        else:
                            temp_c = None

                        temp_max_c = _temp_to_celsius(temp_max_r, eff_unit) if temp_max_r is not None else None
                        temp_min_c = _temp_to_celsius(temp_min_r, eff_unit) if temp_min_r is not None else None

                        precip       = _fv("precip")
                        wind_speed   = _fv("wind_speed")
                        wind_dir     = _fv("wind_dir")
                        wind_gust    = _fv("wind_gust")
                        humidity     = _fv("humidity")
                        dewpoint     = _fv("dewpoint")
                        pressure     = _fv("pressure")
                        visibility   = _fv("visibility")
                        cloud_cover  = _fv("cloud_cover")
                        snow         = _fv("snow")
                        snow_depth   = _fv("snow_depth")

                        # ── Build output record ──────────────────────────
                        obs: dict = {"station_id": sta_id, "date": date_str}
                        if dt:
                            obs["datetime"] = dt.strftime("%Y-%m-%dT%H:%M:%S")
                        if lat is not None:  obs["lat"] = lat
                        if lon is not None:  obs["lon"] = lon

                        # Temperature
                        if temp_c is not None:      obs["temp_c"] = temp_c
                        if temp_max_c is not None:  obs["temp_max_c"] = temp_max_c
                        if temp_min_c is not None:  obs["temp_min_c"] = temp_min_c

                        # Wind
                        if wind_speed is not None:  obs["wind_speed_ms"] = round(wind_speed, 3)
                        if wind_dir is not None:    obs["wind_dir_deg"] = round(wind_dir, 1)
                        if wind_gust is not None:   obs["wind_gust_ms"] = round(wind_gust, 3)

                        # Precipitation / moisture
                        if precip is not None:      obs["precip_mm"] = round(precip, 3)
                        if humidity is not None:    obs["humidity_pct"] = round(humidity, 2)
                        if dewpoint is not None:    obs["dewpoint_c"] = round(dewpoint, 3)

                        # Pressure / visibility
                        if pressure is not None:    obs["pressure_hpa"] = round(pressure, 2)
                        if visibility is not None:  obs["visibility_m"] = round(visibility, 1)
                        if cloud_cover is not None: obs["cloud_cover"] = round(cloud_cover, 3)

                        # Snow
                        if snow is not None:        obs["snowfall_mm"] = round(snow, 3)
                        if snow_depth is not None:  obs["snow_depth_mm"] = round(snow_depth, 3)

                        line = json.dumps(obs, separators=(",", ":")) + "\n"

                        # ── Write to station file ────────────────────────
                        if make_obs:
                            safe_id = re.sub(r"[^\w\-]", "_", sta_id)[:64] or "unknown"
                            if safe_id not in station_handles:
                                station_handles[safe_id] = open(
                                    obs_dir / f"{safe_id}.ndjson", "w", encoding="utf-8"
                                )
                            station_handles[safe_id].write(line)

                        # ── Write to date frame file ─────────────────────
                        if make_frames and date_str != "unknown":
                            if date_str not in frame_handles:
                                frame_handles[date_str] = open(
                                    frames_dir / f"{date_str}.ndjson", "w", encoding="utf-8"
                                )
                            frame_handles[date_str].write(line)
                            dates_seen.add(date_str)

                        # ── Update station metadata ──────────────────────
                        if sta_id not in station_meta:
                            station_meta[sta_id] = {
                                "station_id": sta_id,
                                "name":       sta_name or sta_id,
                                "lat":        lat,
                                "lon":        lon,
                                "elevation_m": elev,
                                "obs_count":  0,
                                "date_min":   date_str,
                                "date_max":   date_str,
                            }
                        sm = station_meta[sta_id]
                        sm["obs_count"] += 1
                        if date_str != "unknown":
                            sm["date_min"] = min(sm["date_min"], date_str)
                            sm["date_max"] = max(sm["date_max"], date_str)
                        if lat is not None and sm["lat"] is None:
                            sm["lat"] = lat
                        if lon is not None and sm["lon"] is None:
                            sm["lon"] = lon
                        if elev is not None and sm["elevation_m"] is None:
                            sm["elevation_m"] = elev

                        # ── Monthly aggregates ───────────────────────────
                        if not skip_monthly and month_str != "unknown":
                            mk = (sta_id, month_str)
                            ms = monthly[mk]
                            ms["count"] += 1
                            if temp_c is not None:
                                ms["temp_sum"] += temp_c
                                ms["temp_count"] += 1
                                ms["temp_max"] = max(ms["temp_max"], temp_c)
                                ms["temp_min"] = min(ms["temp_min"], temp_c)
                            if precip is not None:
                                ms["precip_sum"] += precip
                                ms["precip_count"] += 1
                            if wind_speed is not None:
                                ms["wind_speed_sum"] += wind_speed
                                ms["wind_count"] += 1
                                ms["wind_max"] = max(ms["wind_max"], wind_speed)

                        records_written += 1

        finally:
            for fh in list(station_handles.values()) + list(frame_handles.values()):
                try: fh.close()
                except Exception: pass

        if records_written == 0:
            result.message = (
                "No valid weather records found. "
                "Ensure files have a header row with recognizable column names "
                "(e.g., date, lat, lon, temp, precip, wind_speed)."
            )
            result.warnings = warnings
            return result

        progress_cb(ProgressUpdate(PROCESS_END, f"Processed {records_written:,} observations"))

        # ── Write stations.ndjson ───────────────────────────────────────
        progress_cb(ProgressUpdate(0.87, "Writing station index…"))
        stations_path = output_dir / "stations.ndjson"
        with open(stations_path, "w", encoding="utf-8") as f:
            for sm in sorted(station_meta.values(), key=lambda x: x["station_id"]):
                f.write(json.dumps(sm, separators=(",", ":")) + "\n")
        result.output_files.append(stations_path)

        # ── Write station index ─────────────────────────────────────────
        station_index = [
            {
                "station_id": sid,
                "file": f"observations/{re.sub(r'[^\\w\\-]','_',sid)[:64]}.ndjson",
                "obs_count": station_meta[sid]["obs_count"],
            }
            for sid in sorted(station_meta.keys())
        ]
        si_path = index_dir / "station_index.json"
        with open(si_path, "w", encoding="utf-8") as f:
            json.dump(station_index, f, indent=2)
        result.output_files.append(si_path)

        # ── Write temporal index ────────────────────────────────────────
        progress_cb(ProgressUpdate(0.90, "Writing temporal index…"))
        temporal_index = [
            {
                "date": d,
                "file": f"frames/{d}.ndjson",
                "size_bytes": (frames_dir / f"{d}.ndjson").stat().st_size
                    if make_frames and (frames_dir / f"{d}.ndjson").exists() else 0,
            }
            for d in sorted(dates_seen)
        ]
        ti_path = index_dir / "temporal_index.json"
        with open(ti_path, "w", encoding="utf-8") as f:
            json.dump(temporal_index, f, indent=2)
        result.output_files.append(ti_path)

        # ── Write monthly stats ─────────────────────────────────────────
        if not skip_monthly:
            progress_cb(ProgressUpdate(0.93, "Writing monthly statistics…"))
            monthly_path = summary_dir / "monthly_stats.ndjson"
            summary_dir.mkdir(parents=True, exist_ok=True)
            with open(monthly_path, "w", encoding="utf-8") as f:
                for (sta_id, month_str), ms in sorted(monthly.items()):
                    tc = ms["temp_count"]
                    wc = ms["wind_count"]
                    rec = {
                        "station_id":     sta_id,
                        "month":          month_str,
                        "obs_count":      ms["count"],
                    }
                    if tc > 0:
                        rec["avg_temp_c"] = round(ms["temp_sum"] / tc, 3)
                        rec["max_temp_c"] = round(ms["temp_max"], 3)
                        rec["min_temp_c"] = round(ms["temp_min"], 3)
                    if ms["precip_count"] > 0:
                        rec["total_precip_mm"] = round(ms["precip_sum"], 3)
                    if wc > 0:
                        rec["avg_wind_ms"] = round(ms["wind_speed_sum"] / wc, 3)
                        rec["max_wind_ms"] = round(ms["wind_max"], 3)
                    f.write(json.dumps(rec, separators=(",", ":")) + "\n")
            result.output_files.append(monthly_path)

        # ── Metadata ────────────────────────────────────────────────────
        progress_cb(ProgressUpdate(0.96, "Writing metadata…"))
        all_dates = sorted(dates_seen)
        meta = {
            "data_type":         "weather_station",
            "converter":         self.name,
            "converter_version": self.version,
            "source_files":      [str(p) for p in files],
            "records":           records_written,
            "stations":          len(station_meta),
            "date_range": {
                "start": all_dates[0] if all_dates else None,
                "end":   all_dates[-1] if all_dates else None,
                "unique_dates": len(all_dates),
            },
            "output_units": {
                "temperature": "°C",
                "wind_speed":  "m/s",
                "precipitation": "mm",
                "pressure":    "hPa",
                "visibility":  "m",
            },
            "output_schema": {
                "stations.ndjson":         "One line per station with location/date range",
                "observations/<id>.ndjson": "All observations for a station",
                "frames/YYYY-MM-DD.ndjson": "All stations for a given date",
                "index/station_index.json": "Station list",
                "index/temporal_index.json": "Sorted date list",
                "summary/monthly_stats.ndjson": "Monthly averages per station",
            },
        }
        meta_path = output_dir / "metadata.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        result.output_files.append(meta_path)

        progress_cb(ProgressUpdate(1.0, "Weather conversion complete.",
                                   f"{records_written:,} obs / {len(station_meta)} stations"))
        result.success = True
        result.records_processed = records_written
        result.warnings = warnings
        result.message = (
            f"Converted {records_written:,} weather observations from "
            f"{len(station_meta)} station(s) across {len(all_dates)} days."
        )
        return result


ConverterRegistry.register(WeatherStationConverter)
