"""
MTBS (Monitoring Trends in Burn Severity) Fire Data Converter
=============================================================
Converts MTBS shapefiles and raster zip archives into Unreal Engine-ready
NDJSON/JSON files mirroring the FireData/Generated output schema.

Output layout
-------------
<output_dir>/
  catalog/
    events.ndjson          – one JSON line per fire event
  geometry/
    <year>.ndjson          – one JSON line per fire perimeter (by year)
  index/
    year_state_day_index.json
  rasters/
    yearly_raster_manifest.json
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import traceback
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

import shapefile          # pyshp
from pyproj import Transformer
from shapely.geometry import shape as shapely_shape, Polygon, MultiPolygon
from shapely.ops import transform as shapely_transform
from shapely.validation import make_valid

from .base import ConversionOptions, ConversionResult, DataConverter, ProgressUpdate
from .registry import ConverterRegistry


# ── Constants ─────────────────────────────────────────────────────────────────

_RASTER_CLASSES = {
    "0": "Background/No Data",
    "1": "Unburned/Underburned to Low Burn Severity",
    "2": "Low burn severity",
    "3": "Moderate burn severity",
    "4": "High Burn Severity",
    "5": "Increased Greenness/Increased Vegetation Response",
    "6": "Non-Processing Area Mask",
}

_RASTER_DOI = "https://doi.org/10.5066/P9NETC0T"

# Rounding precision for geometry coordinates (6 decimals ≈ 0.1 m)
_COORD_PRECISION = 6


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_float(value, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (ValueError, TypeError):
        return default


def _safe_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (ValueError, TypeError):
        return default


def _day_of_year(d: date) -> int:
    return d.timetuple().tm_yday


def _state_from_event_id(event_id: str) -> str:
    """Extract 2-letter state code from MTBS event_id (first two chars)."""
    if event_id and len(event_id) >= 2 and event_id[:2].isalpha():
        return event_id[:2].upper()
    return "XX"


def _parse_ig_date(raw: str) -> Optional[date]:
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y%m%d"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except (ValueError, AttributeError):
            continue
    return None


def _round_coords(coords: list) -> list:
    return [[round(x, _COORD_PRECISION), round(y, _COORD_PRECISION)]
            for x, y in coords]


# ── Shapefile locator ─────────────────────────────────────────────────────────

def _find_perimeter_shp(input_path: Path, tmp_dir: Path) -> Optional[Path]:
    """
    Locate the perimeter shapefile (.shp) inside input_path.
    input_path may be:
      - a directory containing .shp directly
      - a .zip file containing a .shp
      - a directory containing a .zip with the shapefile
    Returns the resolved .shp path (extracted to tmp_dir if necessary).
    """
    candidates: list[Path] = []

    def _is_perimeter_shp(name: str) -> bool:
        n = name.lower()
        return n.endswith(".shp") and ("perim" in n or "fire" in n or "burn" in n)

    if input_path.is_file() and input_path.suffix.lower() == ".zip":
        zip_files = [input_path]
    elif input_path.is_dir():
        # Direct .shp files
        for p in input_path.rglob("*.shp"):
            if _is_perimeter_shp(p.name):
                return p
        # .zip files in the directory
        zip_files = list(input_path.glob("*.zip"))
        # Also look for sub-directory named "mtbs_perimeter_data"
        for sub in input_path.iterdir():
            if sub.is_dir():
                for p in sub.rglob("*.shp"):
                    if _is_perimeter_shp(p.name):
                        return p
    else:
        return None

    for zpath in zip_files:
        if "CONUS" in zpath.name.upper():
            continue  # skip raster zips
        try:
            with zipfile.ZipFile(zpath) as zf:
                shp_names = [n for n in zf.namelist()
                             if _is_perimeter_shp(os.path.basename(n))]
                if shp_names:
                    # Extract all shapefile components
                    stem = Path(shp_names[0]).stem
                    exts = [".shp", ".shx", ".dbf", ".prj", ".cpg"]
                    for member in zf.namelist():
                        base = os.path.basename(member)
                        if Path(base).stem == stem and Path(base).suffix.lower() in exts:
                            dest = tmp_dir / base
                            with zf.open(member) as src, open(dest, "wb") as dst:
                                shutil.copyfileobj(src, dst)
                    extracted = tmp_dir / (stem + ".shp")
                    if extracted.exists():
                        return extracted
        except zipfile.BadZipFile:
            continue

    return None


# ── Raster zip scanner ────────────────────────────────────────────────────────

def _find_raster_zips(input_path: Path) -> list[tuple[str, Path]]:
    """
    Return sorted list of (year_str, zip_path) for CONUS raster zips.
    Pattern: *CONUS*YYYY*.zip or *_YYYY.zip with a TIFF inside.
    """
    search_root = input_path if input_path.is_dir() else input_path.parent
    results: list[tuple[str, Path]] = []
    year_re = re.compile(r"(\d{4})")

    for zpath in sorted(search_root.glob("*.zip")):
        # Skip non-raster zips
        name_upper = zpath.name.upper()
        if "CONUS" not in name_upper and "PERIMETER" in name_upper:
            continue
        if "FOD" in name_upper or "POINT" in name_upper:
            continue

        years = year_re.findall(zpath.stem)
        if not years:
            continue
        year = years[-1]  # last 4-digit group

        # Verify zip contains a TIF
        try:
            with zipfile.ZipFile(zpath) as zf:
                has_tif = any(n.lower().endswith(".tif") for n in zf.namelist())
                if not has_tif:
                    continue
        except zipfile.BadZipFile:
            continue

        results.append((year, zpath))

    results.sort(key=lambda t: t[0])
    return results


# ── Raster XML metadata parser ────────────────────────────────────────────────

def _parse_raster_xml(xml_bytes: bytes) -> dict:
    """Extract raster metadata from FGDC/ISO XML."""
    text = xml_bytes.decode("utf-8", errors="replace")

    def _first(pattern: str, default: str = "") -> str:
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        return m.group(1).strip() if m else default

    title = _first(r"<title>([^<]+)</title>")
    doi = _first(r"<onlink>(https://doi\.org/[^<]+)</onlink>")
    row_count = _first(r"<rowcount>\s*(\d+)")
    col_count = _first(r"<colcount>\s*(\d+)")
    cell_size = _first(r"<cellsz>\s*([\d.]+)")
    if not cell_size:
        cell_size = "30.0"

    # Parse enum class definitions
    classes: dict[str, str] = {}
    for m in re.finditer(
        r"<edomv>\s*(\d+)\s*</edomv>\s*<edomvd>([^<]+)</edomvd>",
        text, re.IGNORECASE
    ):
        classes[m.group(1).strip()] = m.group(2).strip()

    if not classes:
        classes = dict(_RASTER_CLASSES)

    return {
        "title": title,
        "doi": doi or _RASTER_DOI,
        "row_count": row_count,
        "col_count": col_count,
        "cell_size_m": cell_size,
        "projection": "Albers Equal Area Conic (NAD83)",
        "classes": classes,
    }


# ── Geometry extractor ────────────────────────────────────────────────────────

def _make_transformer():
    """NAD83 Geographic (EPSG:4269) → WGS84 (EPSG:4326)."""
    return Transformer.from_crs("EPSG:4269", "EPSG:4326", always_xy=True)


def _extract_rings(
    shp_geom: shapefile.Shape,
    transformer: Transformer,
    simplify_tolerance: float,
) -> Optional[list[list]]:
    """
    Convert a pyshp Shape to a list of exterior-ring coordinate arrays.
    Each ring is [[lon, lat], ...].
    Returns None if geometry is unusable.
    """
    try:
        geo_iface = shp_geom.__geo_interface__
        geom = shapely_shape(geo_iface)
    except Exception:
        return None

    if geom.is_empty:
        return None

    # Reproject
    def _reproj(x, y, z=None):
        return transformer.transform(x, y)

    geom = shapely_transform(_reproj, geom)

    # Fix invalid geometry
    if not geom.is_valid:
        geom = make_valid(geom)
        if geom.is_empty:
            return None

    # Simplify
    if simplify_tolerance > 0:
        geom = geom.simplify(simplify_tolerance, preserve_topology=True)
        if geom.is_empty:
            return None

    # Extract exterior rings
    rings = []
    polys: list[Polygon] = []
    if isinstance(geom, Polygon):
        polys = [geom]
    elif isinstance(geom, MultiPolygon):
        polys = list(geom.geoms)
    else:
        # GeometryCollection or other type — extract any polygons
        from shapely.geometry import GeometryCollection
        if isinstance(geom, GeometryCollection):
            for part in geom.geoms:
                if isinstance(part, Polygon):
                    polys.append(part)
                elif isinstance(part, MultiPolygon):
                    polys.extend(part.geoms)

    for poly in polys:
        if poly.is_empty:
            continue
        exterior = list(poly.exterior.coords)
        rings.append(_round_coords(exterior))

    return rings if rings else None


# ── Main converter class ──────────────────────────────────────────────────────

class MTBSFireConverter(DataConverter):
    name = "MTBS Fire Data"
    description = (
        "Converts USGS/USFS Monitoring Trends in Burn Severity (MTBS) "
        "shapefiles and raster archives into Unreal Engine-ready NDJSON files."
    )
    version = "1.0.0"
    supported_extensions = [".shp", ".zip"]

    @classmethod
    def can_handle(cls, input_path: Path) -> bool:
        if not input_path.exists():
            return False
        if input_path.is_dir():
            # Look for shapefile or known zip patterns
            for p in input_path.rglob("*"):
                if "perim" in p.name.lower() and p.suffix.lower() == ".shp":
                    return True
                if "perim" in p.name.lower() and p.suffix.lower() == ".zip":
                    return True
            return False
        if input_path.is_file():
            name = input_path.name.lower()
            return "perim" in name or "fire" in name or "burn" in name
        return False

    @classmethod
    def get_options_schema(cls) -> list[dict]:
        return [
            {
                "key": "simplify",
                "label": "Geometry Quality",
                "type": "choice",
                "default": "hq",
                "choices": [
                    ("Full resolution (very large output)", "none"),
                    ("High quality  (tolerance 0.001°, ~100 m)", "hq"),
                    ("Standard  (tolerance 0.01°, ~1 km)", "standard"),
                ],
            },
            {
                "key": "skip_rasters",
                "label": "Skip raster manifest (faster)",
                "type": "bool",
                "default": False,
            },
            {
                "key": "include_interior_rings",
                "label": "Include interior rings (holes)",
                "type": "bool",
                "default": False,
            },
        ]

    # ── Conversion entry point ──────────────────────────────────────────

    def convert(
        self,
        input_path: Path,
        options: ConversionOptions,
        progress_cb: Callable[[ProgressUpdate], None],
        cancelled: Callable[[], bool],
    ) -> ConversionResult:

        result = ConversionResult(success=False, message="")
        output_dir = options.output_dir
        simplify_key = options.get("simplify", "hq")
        skip_rasters = options.get("skip_rasters", False)
        include_holes = options.get("include_interior_rings", False)

        simplify_tolerance = {
            "none": 0.0,
            "hq": 0.001,
            "standard": 0.01,
        }.get(simplify_key, 0.001)

        tmp_dir = Path(tempfile.mkdtemp(prefix="ue_converter_"))
        try:
            return self._run(
                input_path, output_dir, simplify_tolerance, skip_rasters,
                include_holes, tmp_dir, progress_cb, cancelled, result,
            )
        except Exception as exc:
            result.success = False
            result.message = f"Unexpected error: {exc}"
            result.errors.append(traceback.format_exc())
            return result
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Internal pipeline ───────────────────────────────────────────────

    def _run(
        self, input_path, output_dir, simplify_tolerance, skip_rasters,
        include_holes, tmp_dir, progress_cb, cancelled, result,
    ) -> ConversionResult:

        # ── Phase 0: Locate inputs ──────────────────────────────────────
        progress_cb(ProgressUpdate(0.0, "Scanning input directory…"))

        shp_path = _find_perimeter_shp(input_path, tmp_dir)
        if shp_path is None:
            result.message = (
                "No perimeter shapefile found. "
                "Provide a directory containing *perims*.shp or a zip with one."
            )
            return result

        raster_zips = [] if skip_rasters else _find_raster_zips(input_path)

        # ── Phase 1: Count shapefile records (fast, reads header) ───────
        progress_cb(ProgressUpdate(0.01, "Opening shapefile…", str(shp_path)))

        try:
            sf_info = shapefile.Reader(str(shp_path))
            total_records = len(sf_info)
            source_crs = self._detect_crs(shp_path)
            sf_info.close()
        except Exception as exc:
            result.message = f"Cannot open shapefile: {exc}"
            return result

        if total_records == 0:
            result.message = "Shapefile contains no records."
            return result

        progress_cb(ProgressUpdate(
            0.02,
            f"Found {total_records:,} fire records",
            f"Source CRS: {source_crs} | Raster zips: {len(raster_zips)}",
        ))

        # ── Phase 2: Prepare output directories ─────────────────────────
        catalog_dir = output_dir / "catalog"
        geometry_dir = output_dir / "geometry"
        index_dir = output_dir / "index"
        rasters_dir = output_dir / "rasters"

        for d in [catalog_dir, geometry_dir, index_dir, rasters_dir]:
            d.mkdir(parents=True, exist_ok=True)

        # ── Phase 3: Process shapefile ───────────────────────────────────
        #   Progress range: 0.03 → 0.80
        SHAPEFILE_END = 0.80

        transformer = Transformer.from_crs(source_crs, "EPSG:4326", always_xy=True)

        catalog_path = catalog_dir / "events.ndjson"
        year_handles: dict[str, io.TextIOWrapper] = {}
        year_state_day_index: dict[str, dict[str, dict[str, list[str]]]] = {}

        warnings: list[str] = []
        processed = 0
        skipped = 0

        try:
            with open(catalog_path, "w", encoding="utf-8") as cat_f, \
                 shapefile.Reader(str(shp_path)) as sf:

                field_names = [f[0] for f in sf.fields[1:]]

                for rec_idx, shape_rec in enumerate(sf.iterShapeRecords()):
                    if cancelled():
                        result.message = "Conversion cancelled by user."
                        return result

                    # Emit progress every 100 records
                    if rec_idx % 100 == 0:
                        frac = 0.03 + (rec_idx / total_records) * (SHAPEFILE_END - 0.03)
                        progress_cb(ProgressUpdate(
                            frac,
                            f"Processing records…",
                            f"{rec_idx:,} / {total_records:,}",
                        ))

                    rec = dict(zip(field_names, shape_rec.record))
                    shp = shape_rec.shape

                    # ── Parse attributes ────────────────────────────────
                    event_id = str(rec.get("event_id", "") or "").strip()
                    if not event_id:
                        skipped += 1
                        continue

                    ig_date_raw = str(rec.get("ig_date", "") or "").strip()
                    ig_date = _parse_ig_date(ig_date_raw)
                    if ig_date is None:
                        warnings.append(f"{event_id}: unparseable ig_date '{ig_date_raw}', skipped")
                        skipped += 1
                        continue

                    year = str(ig_date.year)
                    doy = str(_day_of_year(ig_date))
                    state = _state_from_event_id(event_id)

                    burnbndlat = _safe_float(rec.get("burnbndlat"))
                    burnbndlon = _safe_float(rec.get("burnbndlon"))

                    catalog_record = {
                        "event_id":     event_id,
                        "name":         str(rec.get("incid_name", "") or "").strip(),
                        "incident_type": str(rec.get("incid_type", "") or "").strip(),
                        "map_prog":     str(rec.get("map_prog", "MTBS") or "MTBS").strip(),
                        "asmnt_type":   str(rec.get("asmnt_type", "") or "").strip(),
                        "state":        state,
                        "ig_date":      ig_date.strftime("%Y-%m-%d"),
                        "year":         ig_date.year,
                        "day_of_year":  _day_of_year(ig_date),
                        "burnbndac":    _safe_float(rec.get("burnbndac")),
                        "burnbndlat":   burnbndlat,
                        "burnbndlon":   burnbndlon,
                        "low_t":        _safe_float(rec.get("low_t")),
                        "mod_t":        _safe_float(rec.get("mod_t")),
                        "high_t":       _safe_float(rec.get("high_t")),
                        "dnbr_val":     0.0,
                        "prenbr_val":   0.0,
                        "posnbr_val":   0.0,
                        "cbi":          0.0,
                    }

                    cat_f.write(json.dumps(catalog_record, separators=(",", ":")) + "\n")

                    # ── Build index entry ───────────────────────────────
                    year_state_day_index \
                        .setdefault(year, {}) \
                        .setdefault(state, {}) \
                        .setdefault(doy, []) \
                        .append(event_id)

                    # ── Extract geometry ────────────────────────────────
                    rings = _extract_rings(shp, transformer, simplify_tolerance)
                    if rings:
                        if year not in year_handles:
                            geo_path = geometry_dir / f"{year}.ndjson"
                            year_handles[year] = open(geo_path, "w", encoding="utf-8")
                        geo_rec = {"event_id": event_id, "rings": rings}
                        year_handles[year].write(
                            json.dumps(geo_rec, separators=(",", ":")) + "\n"
                        )
                    else:
                        warnings.append(f"{event_id}: no valid geometry, catalog entry kept")

                    processed += 1

        finally:
            for fh in year_handles.values():
                try:
                    fh.close()
                except Exception:
                    pass

        result.output_files.append(catalog_path)
        result.output_files.extend(
            geometry_dir / f"{y}.ndjson" for y in sorted(year_handles)
        )

        progress_cb(ProgressUpdate(
            SHAPEFILE_END,
            f"Shapefile processed — {processed:,} events written",
            f"{skipped:,} skipped",
        ))

        # ── Phase 4: Write index ────────────────────────────────────────
        if cancelled():
            result.message = "Conversion cancelled by user."
            return result

        progress_cb(ProgressUpdate(0.82, "Writing year/state/day index…"))
        index_path = index_dir / "year_state_day_index.json"
        with open(index_path, "w", encoding="utf-8") as f:
            json.dump(year_state_day_index, f, separators=(",", ":"))
        result.output_files.append(index_path)

        # ── Phase 5: Raster manifest ────────────────────────────────────
        manifest_path = rasters_dir / "yearly_raster_manifest.json"
        if skip_rasters or not raster_zips:
            progress_cb(ProgressUpdate(0.95, "Skipping raster manifest."))
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump({}, f)
        else:
            manifest = {}
            total_zips = len(raster_zips)
            progress_cb(ProgressUpdate(0.84, f"Processing {total_zips} raster zips…"))

            for z_idx, (year, zpath) in enumerate(raster_zips):
                if cancelled():
                    result.message = "Conversion cancelled by user."
                    return result

                frac = 0.84 + (z_idx / total_zips) * 0.14
                progress_cb(ProgressUpdate(
                    frac,
                    f"Reading raster metadata…",
                    f"{zpath.name} ({z_idx + 1}/{total_zips})",
                ))

                try:
                    with zipfile.ZipFile(zpath) as zf:
                        xml_names = [n for n in zf.namelist()
                                     if n.lower().endswith(".xml")]
                        meta: dict = {}
                        if xml_names:
                            with zf.open(xml_names[0]) as xf:
                                xml_bytes = xf.read()
                            meta = _parse_raster_xml(xml_bytes)

                        tif_names = [n for n in zf.namelist()
                                     if n.lower().endswith(".tif")]

                        manifest[year] = {
                            "title":          meta.get("title", ""),
                            "doi":            meta.get("doi", _RASTER_DOI),
                            "row_count":      meta.get("row_count", ""),
                            "col_count":      meta.get("col_count", ""),
                            "cell_size_m":    meta.get("cell_size_m", "30.0"),
                            "projection":     meta.get("projection",
                                                       "Albers Equal Area Conic (NAD83)"),
                            "classes":        meta.get("classes", dict(_RASTER_CLASSES)),
                            "zip_file":       zpath.name,
                            "zip_size_bytes": zpath.stat().st_size,
                            "tif_files":      tif_names,
                        }
                except zipfile.BadZipFile:
                    warnings.append(f"Skipped corrupt zip: {zpath.name}")
                except Exception as exc:
                    warnings.append(f"Error reading {zpath.name}: {exc}")

            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(manifest, f, indent=2)

        result.output_files.append(manifest_path)

        # ── Done ────────────────────────────────────────────────────────
        progress_cb(ProgressUpdate(1.0, "Conversion complete.", f"{processed:,} events"))

        result.success = True
        result.records_processed = processed
        result.warnings = warnings
        result.message = (
            f"Successfully converted {processed:,} fire events "
            f"across {len(year_handles)} years."
        )
        return result

    # ── CRS detection ───────────────────────────────────────────────────

    def _detect_crs(self, shp_path: Path) -> str:
        prj_path = shp_path.with_suffix(".prj")
        if prj_path.exists():
            prj_text = prj_path.read_text(encoding="utf-8", errors="replace").upper()
            if "4326" in prj_text or "WGS84" in prj_text or "WGS_1984" in prj_text:
                return "EPSG:4326"
            if "4269" in prj_text or "NAD83" in prj_text or "GCS_NORTH_AMERICAN_1983" in prj_text:
                return "EPSG:4269"
            if "4267" in prj_text or "NAD27" in prj_text:
                return "EPSG:4267"
            # Albers projection
            if "ALBERS" in prj_text or "AEA" in prj_text:
                if "NAD83" in prj_text or "4269" in prj_text:
                    return "EPSG:5070"  # Conus Albers NAD83
                return "EPSG:102003"
        # Default assumption for MTBS data
        return "EPSG:4269"


# ── Auto-register ─────────────────────────────────────────────────────────────

ConverterRegistry.register(MTBSFireConverter)
