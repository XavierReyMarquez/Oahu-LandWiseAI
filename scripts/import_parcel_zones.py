"""Fetch zoning + flood ZONES AT ONE POINT INSIDE saved O'ahu parcels.

Usage: python scripts/import_parcel_zones.py [--limit 10] [--force]
Requires: python -m pip install shapely

Data sources:
  State GIS zoning layer 3 — September 2023 copy
  State GIS Oahu DFIRM layer 5 — October 2026 download
This does not compute any parcel-overlap percentage.
"""
import argparse
import datetime as dt
import json
import sqlite3
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from gis_zones import (  # noqa: E402
    FLOOD_LAYER_URL, ZONING_LAYER_URL, ensure_zone_table,
)

try:
    from shapely.geometry import shape
except ImportError as exc:
    raise SystemExit('Missing dependency: run python -m pip install shapely') from exc

DATA = ROOT / 'data'
GEOJSON = DATA / 'selected_parcels.geojson'
DB = DATA / 'landwise.db'

FIELDS = {
    'zoning': ('zone_class', 'zoning_des', 'zoning_lab'),
    'flood': ('fld_zone', 'zone_subty', 'sfha_tf'),
}
URLS = {'zoning': ZONING_LAYER_URL, 'flood': FLOOD_LAYER_URL}


def get_attr(attributes, key):
    return next((v for k, v in attributes.items() if k.lower() == key.lower()), None)


def parse_attributes(payload, kind):
    """Keep recognized fields only. Never substitute inferred or invented zone codes."""
    if payload.get('error'):
        raise RuntimeError(str(payload['error'].get('message', payload['error'])))
    if 'features' not in payload or not isinstance(payload['features'], list):
        raise ValueError('GIS server returned no feature list; response may be an error page')
    found = []
    for feature in payload['features'][:20]:
        attributes = feature.get('attributes', {})
        found.append({field: get_attr(attributes, field) for field in FIELDS[kind]})
    # Deterministic, distinct values when boundaries touch the sample point.
    unique = []
    for item in found:
        if item not in unique:
            unique.append(item)
    return unique


def query_point(kind, lat, lon, opener=urlopen, pause=time.sleep):
    layer_url = URLS[kind]
    point = json.dumps({'x': lon, 'y': lat, 'spatialReference': {'wkid': 4326}}, separators=(',', ':'))
    params = {
        'f': 'json', 'where': '1=1', 'geometry': point,
        'geometryType': 'esriGeometryPoint', 'inSR': '4326',
        'spatialRel': 'esriSpatialRelIntersects', 'returnGeometry': 'false',
        'outFields': ','.join(FIELDS[kind]), 'resultRecordCount': '20',
    }
    url = layer_url + '/query?' + urlencode(params)
    request = Request(url, headers={
        'User-Agent': 'LandWiseAI-Educational-Zone-Lookup/1.0',
        'Accept': 'application/json',
    })
    for attempt in range(3):
        try:
            with opener(request, timeout=18) as response:
                payload = json.load(response)
            return parse_attributes(payload, kind)
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
        pause(1.0 + attempt)
    raise RuntimeError('Request attempts exhausted')


def point_inside_parcel(feature):
    polygon = shape(feature['geometry'])
    if polygon.is_empty or polygon.geom_type not in ('Polygon', 'MultiPolygon'):
        raise ValueError('Invalid parcel polygon')
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    point = polygon.representative_point()  # Always choose an interior point, not bbox center.
    return float(point.y), float(point.x)


def import_zones(limit=None, force=False):
    if not DB.is_file() or not GEOJSON.is_file():
        raise FileNotFoundError('Import parcels before running this step.')
    raw = json.loads(GEOJSON.read_text(encoding='utf-8'))
    if raw.get('type') != 'FeatureCollection':
        raise ValueError('selected_parcels.geojson must be a GeoJSON FeatureCollection')
    polygons = {
        str(feature['id']): feature
        for feature in raw.get('features', [])
        if feature.get('id') is not None and feature.get('geometry')
    }
    with sqlite3.connect(DB) as db:
        db.execute('PRAGMA foreign_keys = ON')
        ensure_zone_table(db)
        db.commit()
        rows = db.execute('SELECT property_id, tmk, geometry_feature_id FROM properties ORDER BY property_id').fetchall()
        if limit is not None:
            rows = rows[:limit]
        if not rows:
            print('No properties available. Run parcel importer first.')
            return

        for property_id, tmk, feature_id in rows:
            feature = polygons.get(str(feature_id))
            if feature is None:
                print(f'Skipping TMK {tmk}: no matching saved parcel polygon')
                continue
            try:
                lat, lon = point_inside_parcel(feature)
            except ValueError as exc:
                print(f'Skipping TMK {tmk}: {exc}')
                continue
            old = db.execute('SELECT zoning_status, flood_status FROM property_zone_snapshots WHERE property_id=?', (property_id,)).fetchone()
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            db.execute('''
                INSERT INTO property_zone_snapshots
                    (property_id, sample_latitude, sample_longitude, sample_method)
                VALUES (?, ?, ?, 'shapely_representative_point')
                ON CONFLICT(property_id) DO UPDATE SET
                    sample_latitude=excluded.sample_latitude,
                    sample_longitude=excluded.sample_longitude,
                    sample_method=excluded.sample_method
            ''', (property_id, lat, lon))
            db.commit()
            print(f'TMK {tmk} (point {lat:.5f}, {lon:.5f}):', flush=True)
            for kind in ('zoning', 'flood'):
                status_index = 0 if kind == 'zoning' else 1
                if old and old[status_index] in ('ok', 'no_match') and not force:
                    print(f'  {kind}: cached; use --force to refresh')
                    continue
                try:
                    matches = query_point(kind, lat, lon)
                    status = 'ok' if matches else 'no_match'
                except (HTTPError, URLError, TimeoutError, ConnectionError, RuntimeError, ValueError) as exc:
                    # A failed request must not overwrite any previously valid cached data.
                    print(f'  {kind}: GIS service unavailable ({exc}); preserving any cached result')
                    continue
                db.execute(f'''
                    UPDATE property_zone_snapshots
                    SET {kind}_json=?, {kind}_status=?, {kind}_checked_at=?
                    WHERE property_id=?
                ''', (json.dumps(matches, ensure_ascii=False), status, now, property_id))
                db.commit()  # Persist each success even if the next request fails.
                labels = ', '.join(str(item.get(FIELDS[kind][0]) or 'Unknown') for item in matches)
                print(f'  {kind}: {labels or "No matching GIS feature"}')
                time.sleep(0.25)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=None, help='Only process first N local parcels')
    parser.add_argument('--force', action='store_true', help='Refresh previously saved results')
    args = parser.parse_args()
    try:
        import_zones(args.limit, args.force)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        sys.exit(f'Import failed: {exc}')
