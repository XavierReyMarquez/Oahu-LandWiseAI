"""Download a small sample of REAL Oahu parcel polygons from the State of Hawaii ArcGIS service.

Run from the LandWiseAI project root:
    python scripts/import_oahu_parcels.py

Only uses Python's standard library. Requires an internet connection during import.
This is sample selection, not a legal/survey boundary or risk assessment.
"""
import datetime as dt
from contextlib import closing
import json
import math
import sqlite3
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
SOURCE_URL = 'https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/11'
QUERY_URL = SOURCE_URL + '/query'
SOURCE_NAME = 'Oahu Parcels (State of Hawaii GIS)'
DATA_DATE = '2026-04-23'  # Date identified in ArcGIS layer description; verify on future refresh.

# These are SEARCH CENTERS around Oahu, not claimed parcel locations or boundaries.
SEARCH_AREAS = [
    ('Honolulu', 21.3099, -157.8581),
    ('Kapolei', 21.3350, -158.0570),
    ('Ewa Beach', 21.3150, -158.0080),
    ('Waipahu', 21.3860, -158.0090),
    ('Mililani', 21.4520, -158.0180),
    ('Haleiwa', 21.5940, -158.1020),
    ('Kaneohe', 21.4090, -157.8000),
    ('Kailua', 21.3960, -157.7390),
    ('Wahiawa', 21.5010, -158.0230),
    ('Aiea', 21.3790, -157.9310),
    # Additional locations serve as fallbacks if the public GIS server rejects a query.
    ('Pearl City', 21.3973, -157.9723),
    ('Kakaako', 21.2969, -157.8603),
    ('Kaimuki', 21.2798, -157.8016),
    ('Makiki', 21.3085, -157.8428),
    ('Hawaii Kai', 21.2900, -157.7100),
    ('Ala Moana', 21.2909, -157.8438),
    ('Waianae', 21.4480, -158.1879),
    ('Nanakuli', 21.3888, -158.1552),
    ('Kahaluu', 21.4638, -157.8392),
    ('Kahuku', 21.6770, -157.9450),
    ('Laie', 21.6477, -157.9210),
    ('Waialua', 21.5760, -158.1260),
    ('Ewa Gentry', 21.3440, -158.0240),
]


def request_features(parameters):
    # Keep responses small: some ArcGIS servers struggle with large GeoJSON geometries.
    params = {
        'f': 'geojson',
        'where': 'tmk IS NOT NULL AND type IN (1, 2)',
        'outFields': 'objectid,tmk,tmk9txt,gisacres,rec_area_sf,type',
        'outSR': '4326',
        'returnGeometry': 'true',
        'resultRecordCount': '10',
        'geometryPrecision': '7',
        **parameters,
    }
    request = Request(
        QUERY_URL + '?' + urlencode(params),
        headers={
            'User-Agent': 'LandWiseAI-Educational-Importer/1.1',
            'Accept': 'application/geo+json, application/json',
        },
    )
    for attempt in range(2):
        try:
            with urlopen(request, timeout=30) as response:
                data = json.load(response)
            if 'error' in data:
                raise RuntimeError('ArcGIS server error: ' + str(data['error'].get('message', data['error'])))
            if data.get('type') != 'FeatureCollection':
                raise ValueError('ArcGIS did not return GeoJSON. Check the layer URL and query settings.')
            return data.get('features', [])
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 1:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 1:
                raise
        time.sleep(0.8)
    return []


def query_candidates(latitude, longitude):
    # First look for the exact parcel at the search center.
    point = json.dumps({'x': longitude, 'y': latitude, 'spatialReference': {'wkid': 4326}})
    result = request_features({
        'geometry': point,
        'geometryType': 'esriGeometryPoint',
        'inSR': '4326',
        'spatialRel': 'esriSpatialRelIntersects',
    })
    if result:
        return result
    # If the point falls on a street or outside a parcel, use nearby parcels.
    for radius in (0.003, 0.007, 0.015):
        envelope = json.dumps({
            'xmin': longitude - radius, 'ymin': latitude - radius,
            'xmax': longitude + radius, 'ymax': latitude + radius,
            'spatialReference': {'wkid': 4326},
        })
        result = request_features({
            'geometry': envelope,
            'geometryType': 'esriGeometryEnvelope',
            'inSR': '4326',
            'spatialRel': 'esriSpatialRelIntersects',
        })
        if result:
            return result
    return []


def get_attr(properties, name):
    for key, value in properties.items():
        if key.lower() == name.lower():
            return value
    return None


def approximate_center(geometry):
    if not geometry or geometry.get('type') not in ('Polygon', 'MultiPolygon'):
        return None
    # Center of bounding box is for display/selection only, not a geodetic centroid.
    rings = geometry['coordinates'] if geometry['type'] == 'Polygon' else [ring for poly in geometry['coordinates'] for ring in poly]
    points = [point for ring in rings for point in ring if len(point) >= 2]
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return ((min(ys) + max(ys)) / 2, (min(xs) + max(xs)) / 2)


def choose_nearest(features, lat, lon, used_tmks):
    valid = []
    for feature in features:
        properties = feature.get('properties') or {}
        tmk = str(get_attr(properties, 'tmk') or '').strip()
        objectid = get_attr(properties, 'objectid')
        centroid = approximate_center(feature.get('geometry'))
        if not tmk or tmk in used_tmks or not centroid or objectid is None:
            continue
        acres = get_attr(properties, 'gisacres')
        try:
            acres = float(acres) if acres is not None else None
        except (TypeError, ValueError):
            acres = None
        # Prefer nearby parcels of a practical size, without inventing constraints.
        distance = math.hypot((centroid[0] - lat) * 1.1, centroid[1] - lon)
        size_penalty = 0 if acres is not None and 0.02 <= acres <= 20 else 0.005
        valid.append((distance + size_penalty, tmk, feature, centroid))
    if not valid:
        return None
    valid.sort(key=lambda item: item[0])
    return valid[0][2], valid[0][3]


def area_square_meters(properties):
    acres = get_attr(properties, 'gisacres')
    try:
        if acres is not None and float(acres) > 0:
            return round(float(acres) * 4046.8564224, 1)
    except (ValueError, TypeError):
        pass
    square_feet = get_attr(properties, 'rec_area_sf')
    try:
        if square_feet is not None and float(square_feet) > 0:
            return round(float(square_feet) * 0.09290304, 1)
    except (ValueError, TypeError):
        pass
    return None  # Never fabricate a measurement.


def load_previous_features():
    """Preserve valid imported parcels from an earlier successful/partial run.

    A manually created empty database or GeoJSON file is not treated as GIS data.
    """
    database = DATA / 'landwise.db'
    geojson_path = DATA / 'selected_parcels.geojson'
    if not database.is_file() or not geojson_path.is_file():
        return []
    try:
        with closing(sqlite3.connect(database)) as db:
            known = {
                (str(tmk), str(objectid))
                for tmk, objectid in db.execute('SELECT tmk, geometry_feature_id FROM properties')
            }
        data = json.loads(geojson_path.read_text(encoding='utf-8'))
        if data.get('type') != 'FeatureCollection':
            return []
        return [
            feature for feature in data.get('features', [])
            if feature.get('type') == 'Feature'
            and feature.get('geometry', {}).get('type') in ('Polygon', 'MultiPolygon')
            and (
                str(feature.get('properties', {}).get('tmk')),
                str(feature.get('id')),
            ) in known
        ]
    except (sqlite3.Error, ValueError, UnicodeError, OSError, AttributeError, TypeError):
        print('Note: existing database/GeoJSON could not be loaded; importing fresh data.')
        return []


def import_data():
    previous = load_previous_features()
    chosen = []
    used = {str(f['properties']['tmk']) for f in previous}
    if previous:
        print(f'Preserving {len(previous)} previously imported real parcels.')
    if len(previous) >= 10:
        print('Already have at least 10 imported parcels. No download needed.')
        return

    for label, latitude, longitude in SEARCH_AREAS:
        if len(previous) + len(chosen) >= 10:
            break
        print(f'Finding real parcel near {label}...', flush=True)
        try:
            choices = query_candidates(latitude, longitude)
            selected = choose_nearest(choices, latitude, longitude, used)
        except (HTTPError, URLError, TimeoutError, ValueError, RuntimeError, ConnectionError) as exc:
            print(f'  Warning: skipping {label} because GIS request failed: {exc}')
            continue
        if not selected:
            print(f'  No new parcel available near {label}; skipping.')
            continue
        feature, center = selected
        attributes = feature['properties']
        tmk = str(get_attr(attributes, 'tmk')).strip()
        objectid = str(get_attr(attributes, 'objectid'))
        used.add(tmk)
        chosen.append({
            'tmk': tmk,
            'objectid': objectid,
            'label': f'{label} parcel · TMK {tmk}',
            'lat': center[0],
            'lon': center[1],
            'area_m2': area_square_meters(attributes),
            'geometry': feature['geometry'],
        })
        print(f'  TMK {tmk}: polygon downloaded')
        time.sleep(0.15)

    if not chosen:
        if previous:
            print(f'No additional downloads succeeded. Kept {len(previous)} existing parcels unchanged.')
            return
        raise RuntimeError('No parcels downloaded. GIS server may be unavailable; no files were changed.')

    DATA.mkdir(exist_ok=True)
    db_path = DATA / 'landwise.db'
    if db_path.exists() and db_path.stat().st_size > 0:
        with db_path.open('rb') as existing_db:
            if existing_db.read(16) != b'SQLite format 3\x00':
                raise RuntimeError('data/landwise.db is not a SQLite database. Rename it before importing.')

    with closing(sqlite3.connect(db_path)) as db:
        db.execute('PRAGMA foreign_keys = ON')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS data_sources (
            source_id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            provider TEXT NOT NULL, source_url TEXT NOT NULL,
            data_date TEXT, downloaded_at TEXT,
            local_path TEXT, crs TEXT, notes TEXT
        );
        CREATE TABLE IF NOT EXISTS properties (
            property_id INTEGER PRIMARY KEY,
            tmk TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            address TEXT, latitude REAL, longitude REAL,
            area_m2 REAL, parcel_source_id INTEGER,
            geometry_feature_id TEXT, imported_at TEXT,
            FOREIGN KEY(parcel_source_id) REFERENCES data_sources(source_id)
        );
        ''')
        source = db.execute('SELECT source_id FROM data_sources WHERE source_url = ?', (SOURCE_URL,)).fetchone()
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        if source:
            source_id = source[0]
            db.execute('UPDATE data_sources SET downloaded_at = ?, local_path = ?, data_date = ? WHERE source_id = ?',
                       (now, 'data/selected_parcels.geojson', DATA_DATE, source_id))
        else:
            source_id = db.execute('''
                INSERT INTO data_sources (name, provider, source_url, data_date,
                   downloaded_at, local_path, crs, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', (SOURCE_NAME, 'State of Hawaii GIS / Honolulu HOLIS', SOURCE_URL,
                  DATA_DATE, now, 'data/selected_parcels.geojson', 'EPSG:4326',
                  'Tax parcel reference polygons, not survey accuracy. Areas from GIS acreage or recorded area when available.')).lastrowid
        geojson_features = list(previous)
        for parcel in chosen:
            db.execute('''
                INSERT INTO properties (tmk, display_name, address, latitude, longitude,
                    area_m2, parcel_source_id, geometry_feature_id, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tmk) DO UPDATE SET
                    display_name = excluded.display_name,
                    latitude = excluded.latitude, longitude = excluded.longitude,
                    area_m2 = excluded.area_m2, parcel_source_id = excluded.parcel_source_id,
                    geometry_feature_id = excluded.geometry_feature_id,
                    imported_at = excluded.imported_at
            ''', (parcel['tmk'], parcel['label'], None,
                  parcel['lat'], parcel['lon'], parcel['area_m2'],
                  source_id, parcel['objectid'], now))
            property_id = db.execute('SELECT property_id FROM properties WHERE tmk = ?', (parcel['tmk'],)).fetchone()[0]
            geojson_features.append({
                'type': 'Feature', 'id': parcel['objectid'],
                'properties': {'property_id': property_id, 'tmk': parcel['tmk'], 'source_id': source_id},
                'geometry': parcel['geometry'],
            })
        db.commit()

    collection = {'type': 'FeatureCollection', 'features': geojson_features}
    out = DATA / 'selected_parcels.geojson'
    temp = DATA / 'selected_parcels.geojson.tmp'
    temp.write_text(json.dumps(collection, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temp.replace(out)
    print(f'Saved {len(chosen)} new real polygons; {len(geojson_features)} total available to the map.')
    if len(geojson_features) < 10:
        print('Warning: fewer than 10 parcels. The map can still show these; rerun later to add more.')
    print('Zoning and flood risk have not been assessed yet.')


if __name__ == '__main__':
    try:
        import_data()
    except Exception as error:
        sys.exit(f'Import failed: {error}')
