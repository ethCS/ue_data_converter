"""
Generic Tabular Data Converter
================================
Fallback converter for any CSV/TSV/TXT tabular dataset with lat/lon and
optionally a datetime column. All other columns pass through verbatim as
numeric or string fields, with missing values handled gracefully.

Use this when your data doesn't fit the dedicated converters but still
needs to be organised into per-frame or per-location NDJSON for Unreal Engine.

Output layout
-------------
<output_dir>/
  metadata.json              – dataset info, schema, bounds, time range
  frames/
    YYYY-MM-DD_HHMM.ndjson  – one line per row (grouped by datetime if present)
    all_records.ndjson       – fallback if no datetime column detected
  index/
    temporal_index.json      – if datetime column present
"""

from __future__ import annotations

import csv
import json
import math
import re
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

from .base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate
from .registry import ConverterRegistry


_LAT_ALIASES = {"lat", "latitude", "y", "lat_dd", "latitude_dd"}
_LON_ALIASES = {"lon", "longitude", "long", "x", "lon_dd", "longitude_dd"}
_DT_ALIASES  = {"datetime", "date_time", "timestamp", "time", "date", "valid_time",
                 "obs_time", "date_utc", "utc_time", "valid"}


def _match_col(headers: list[str], aliases: set[str]) -> Optional[str]:
    for h in headers:
        if h.lower().strip() in aliases:
            return h
    return None


def _safe_val(raw: str):
    """Return float if parseable, else cleaned string."""
    s = raw.strip()
    if s in ("", "-9999", "-999", "NA", "N/A", "nan", "NaN", "null", "None"):
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return s if s else None


def _parse_datetime(raw: str) -> Optional[datetime]:
    for fmt in [
        "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
        "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
        "%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y%m%d",
    ]:
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return None


def _frame_key(dt: Optional[datetime]) -> str:
    if dt:
        return dt.strftime("%Y-%m-%d_%H%M")
    return "all_records"


def _detect_dialect(sample: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t|;")
    except csv.Error:
        return csv.excel


def _iter_files(input_path: Path) -> Iterator[Path]:
    exts = {".csv", ".tsv", ".txt", ".dat", ".asc"}
    if input_path.is_file() and input_path.suffix.lower() in exts:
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


class GenericTabularConverter(DataConverter):
    name = "Generic Tabular Data (CSV/TSV)"
    description = (
        "Universal fallback converter for any tabular dataset. Automatically "
        "detects lat/lon, datetime, and numeric columns. All columns pass "
        "through into per-frame NDJSON files. Use when your data type is not "
        "covered by the dedicated converters."
    )
    version = "1.0.0"
    supported_extensions = [".csv", ".tsv", ".txt", ".dat"]

    @classmethod
    def can_handle(cls, input_path: Path) -> bool:
        exts = {".csv", ".tsv", ".txt", ".dat", ".asc"}
        if not input_path.exists():
            return False
        if input_path.is_file():
            return input_path.suffix.lower() in exts
        if input_path.is_dir():
            return any(p.suffix.lower() in exts for p in input_path.rglob("*"))
        return False

    @classmethod
    def get_options_schema(cls) -> list[dict]:
        return [
            {
                "key": "drop_nulls",
                "label": "Skip rows where lat/lon is missing",
                "type": "bool",
                "default": True,
            },
            {
                "key": "include_nulls_as_null",
                "label": "Include missing values as JSON null (otherwise omit key)",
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
        output_dir = options.output_dir
        drop_nulls = options.get("drop_nulls", True)
        null_vals  = options.get("include_nulls_as_null", False)

        progress_cb(ProgressUpdate(0.0, "Scanning input files…"))
        files = list(_iter_files(input_path))
        if not files:
            result.message = "No tabular files found."
            return result

        progress_cb(ProgressUpdate(0.02, f"Found {len(files)} file(s), counting rows…"))
        total_lines = sum(_count_lines(p) for p in files)
        progress_cb(ProgressUpdate(0.04, f"~{total_lines:,} rows to process."))

        frames_dir = output_dir / "frames"
        index_dir  = output_dir / "index"
        frames_dir.mkdir(parents=True, exist_ok=True)
        index_dir.mkdir(parents=True, exist_ok=True)

        frame_handles: dict[str, object] = {}
        frame_times: dict[str, datetime] = {}
        field_names: list[str] = []
        field_types: dict[str, str] = {}   # "numeric" | "string"
        numeric_mins: dict[str, float] = {}
        numeric_maxs: dict[str, float] = {}
        lat_min = float("inf"); lat_max = float("-inf")
        lon_min = float("inf"); lon_max = float("-inf")
        time_min: Optional[datetime] = None
        time_max: Optional[datetime] = None

        records_written = 0
        lines_processed = 0
        warnings: list[str] = []
        PROCESS_END = 0.88

        try:
            for fpath in files:
                if cancelled():
                    result.message = "Cancelled by user."
                    return result

                with open(fpath, "r", encoding="utf-8-sig", errors="replace") as f:
                    sample = f.read(4096)
                    f.seek(0)
                    dialect = _detect_dialect(sample)
                    reader = csv.DictReader(f, dialect=dialect)

                    if reader.fieldnames is None:
                        warnings.append(f"Skipped {fpath.name}: no header row")
                        continue

                    hdrs = list(reader.fieldnames)
                    if not field_names:
                        field_names = hdrs

                    col_lat = _match_col(hdrs, _LAT_ALIASES)
                    col_lon = _match_col(hdrs, _LON_ALIASES)
                    col_dt  = _match_col(hdrs, _DT_ALIASES)

                    skip_cols = {c for c in [col_lat, col_lon, col_dt] if c}

                    for row in reader:
                        lines_processed += 1
                        if lines_processed % 5000 == 0:
                            frac = 0.04 + (lines_processed / total_lines) * (PROCESS_END - 0.04)
                            progress_cb(ProgressUpdate(
                                min(frac, PROCESS_END),
                                "Converting rows…",
                                f"{lines_processed:,} / {total_lines:,}",
                            ))
                            if cancelled():
                                result.message = "Cancelled by user."
                                return result

                        lat = None
                        lon = None
                        if col_lat:
                            try:
                                lat = float(row[col_lat])
                            except (ValueError, TypeError, KeyError):
                                pass
                        if col_lon:
                            try:
                                lon = float(row[col_lon])
                            except (ValueError, TypeError, KeyError):
                                pass

                        if drop_nulls and (lat is None or lon is None) and (col_lat or col_lon):
                            continue

                        dt: Optional[datetime] = None
                        if col_dt:
                            raw_dt = (row.get(col_dt, "") or "").strip()
                            if raw_dt:
                                dt = _parse_datetime(raw_dt)

                        fkey = _frame_key(dt)

                        record: dict = {}
                        if lat is not None:
                            record["lat"] = lat
                            lat_min = min(lat_min, lat); lat_max = max(lat_max, lat)
                        if lon is not None:
                            record["lon"] = lon
                            lon_min = min(lon_min, lon); lon_max = max(lon_max, lon)
                        if dt:
                            record["datetime"] = dt.strftime("%Y-%m-%dT%H:%M:%S")
                            time_min = dt if time_min is None else min(time_min, dt)
                            time_max = dt if time_max is None else max(time_max, dt)

                        # Pass all other columns
                        for h in hdrs:
                            if h in skip_cols:
                                continue
                            val = _safe_val(row.get(h, "") or "")
                            if val is None:
                                if null_vals:
                                    record[h] = None
                                # else omit
                            else:
                                record[h] = val
                                # Track field type and range
                                if isinstance(val, float):
                                    field_types[h] = "numeric"
                                    numeric_mins[h] = min(numeric_mins.get(h, val), val)
                                    numeric_maxs[h] = max(numeric_maxs.get(h, val), val)
                                else:
                                    if h not in field_types:
                                        field_types[h] = "string"

                        if fkey not in frame_handles:
                            frame_handles[fkey] = open(
                                frames_dir / f"{fkey}.ndjson", "w", encoding="utf-8"
                            )
                            if dt:
                                frame_times[fkey] = dt

                        frame_handles[fkey].write(
                            json.dumps(record, separators=(",", ":")) + "\n"
                        )
                        records_written += 1

        finally:
            for fh in frame_handles.values():
                try: fh.close()
                except Exception: pass

        if records_written == 0:
            result.message = "No records written. File may be empty or have unrecognized structure."
            result.warnings = warnings
            return result

        progress_cb(ProgressUpdate(PROCESS_END, f"Wrote {records_written:,} records"))

        # Temporal index
        progress_cb(ProgressUpdate(0.91, "Writing index…"))
        temporal_index = [
            {
                "frame":    fkey,
                "datetime": frame_times[fkey].strftime("%Y-%m-%dT%H:%M:%S") if fkey in frame_times else None,
                "file":     f"frames/{fkey}.ndjson",
            }
            for fkey in sorted(frame_handles.keys())
        ]
        ti_path = index_dir / "temporal_index.json"
        with open(ti_path, "w", encoding="utf-8") as f:
            json.dump(temporal_index, f, indent=2)
        result.output_files.append(ti_path)
        result.output_files.extend(
            frames_dir / f"{k}.ndjson" for k in sorted(frame_handles.keys())
        )

        # Metadata / schema
        progress_cb(ProgressUpdate(0.95, "Writing metadata…"))
        schema_fields = []
        for h in field_names:
            if h in {col_lat, col_lon, col_dt}:
                continue
            ft = field_types.get(h, "unknown")
            entry = {"column": h, "type": ft}
            if ft == "numeric":
                entry["min"] = numeric_mins.get(h)
                entry["max"] = numeric_maxs.get(h)
            schema_fields.append(entry)

        meta = {
            "data_type":         "generic_tabular",
            "converter":         self.name,
            "converter_version": self.version,
            "source_files":      [str(p) for p in files],
            "records":           records_written,
            "frames":            len(frame_handles),
            "detected_columns": {
                "lat":      col_lat,
                "lon":      col_lon,
                "datetime": col_dt,
                "passthrough": [h for h in field_names if h not in {col_lat, col_lon, col_dt}],
            },
            "schema": schema_fields,
            "bounds": {
                "lat_min": lat_min if lat_min != float("inf") else None,
                "lat_max": lat_max if lat_max != float("-inf") else None,
                "lon_min": lon_min if lon_min != float("inf") else None,
                "lon_max": lon_max if lon_max != float("-inf") else None,
            },
            "time_range": {
                "start": time_min.strftime("%Y-%m-%dT%H:%M:%S") if time_min else None,
                "end":   time_max.strftime("%Y-%m-%dT%H:%M:%S") if time_max else None,
            },
        }
        meta_path = output_dir / "metadata.json"
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
        result.output_files.append(meta_path)

        progress_cb(ProgressUpdate(1.0, "Generic conversion complete.",
                                   f"{records_written:,} records, {len(frame_handles)} frames"))
        result.success = True
        result.records_processed = records_written
        result.warnings = warnings
        result.message = f"Converted {records_written:,} rows into {len(frame_handles)} frame file(s)."
        return result


ConverterRegistry.register(GenericTabularConverter)
