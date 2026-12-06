"""Download verified O'ahu FEMA *SFHA* polygons intersecting saved parcels.

Run from the LandWiseAI project root:
    python scripts/cache_flood_polygons.py --limit 2
    python scripts/cache_flood_polygons.py
    python scripts/cache_flood_polygons.py --property 3 --force

Uses ArcGIS spatial filtering for candidate IDs, then requests full geometries in
small batches. If any part fails, no partial cache is saved for that property.
The importer never interprets missing/failed GIS data as zero hazard.
"""
import argparse
import json
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from risk_engine import (  # noqa: E402
    FLOOD_LAYER_URL, FLOOD_DATA_DATE, cache_file, hash_geometry, load_property,
    read_cache, utc_now,
)

MAX_MATCHES = 150        # fail closed if huge response; don't quietly truncate
BATCH_SIZE = 5          # reduce oversized-geometry errors on ArcGIS servers
BASE_FILTER = "sfha_tf = 'T'"


def request_arcgis(params, *, opener=urlopen, sleeper=time.sleep):
    url = FLOOD_LAYER_URL + '/query?' + urlencode(params)
    request = Request(url, headers={
        'User-Agent': 'LandWiseAI-Educational-SFHA-Cache/1.0',
        'Accept': 'application/json, application/geo+json',
    })
    for attempt in range(2):
        try:
            with opener(request, timeout=20) as resp:
                payload = json.load(resp)
            if isinstance(payload, dict) and 'error' in payload:
                raise RuntimeError('ArcGIS returned: ' + str(payload['error']))
            if not isinstance(payload, dict):
                raise ValueError('Invalid JSON response from GIS server')
            return payload
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 1:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 1:
                raise
        sleeper(1.0 + attempt)
    raise RuntimeError('ArcGIS retries exhausted')


def property_envelope(parcel_geometry):
    from shapely.geometry import shape
    parcel = shape(parcel_geometry)
    if parcel.is_empty or not parcel.is_valid or parcel.area <= 0:
        raise ValueError('Property boundary is invalid')
    xmin, ymin, xmax, ymax = parcel.bounds
    if not (-160 < xmin < -157 and -160 < xmax < -157 and 20 < ymin < 23 and 20 < ymax < 23):
        raise ValueError('Property boundary is not located on Oʻahu')
    return {'xmin': xmin, 'ymin': ymin, 'xmax': xmax, 'ymax': ymax,
            'spatialReference': {'wkid': 4326}}


def get_sfha_ids(envelope, request=request_arcgis):
    payload = request({
        'f': 'json', 'where': BASE_FILTER,
        'geometry': json.dumps(envelope, separators=(',', ':')),
        'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
        'spatialRel': 'esriSpatialRelIntersects',
        'returnIdsOnly': 'true', 'returnGeometry': 'false',
    })
    ids = payload.get('objectIds')
    if not isinstance(ids, list):
        keys = ', '.join(sorted(str(key) for key in payload.keys()))
        raise ValueError('ArcGIS did not return objectIds (response keys: ' + keys + ').')
    if len(ids) > MAX_MATCHES:
        raise ValueError(f'{len(ids)} candidate polygons exceeds safe import limit ({MAX_MATCHES}); not truncating data.')
    return sorted(set(int(i) for i in ids))


def get_sfha_count(envelope, request=request_arcgis):
    """Verify the total number of SFHA polygons via a separate ArcGIS count query.

    This is important: when the ID-only response fails, a missing ``objectIds``
    field is NOT proof that a parcel has zero mapped overlap.
    """
    payload = request({
        'f': 'json', 'where': BASE_FILTER,
        'geometry': json.dumps(envelope, separators=(',', ':')),
        'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
        'spatialRel': 'esriSpatialRelIntersects',
        'returnCountOnly': 'true', 'returnGeometry': 'false',
    })
    count = payload.get('count')
    if type(count) is not int or count < 0:
        raise ValueError('ArcGIS count query did not return a valid count. Coverage unknown.')
    if count > MAX_MATCHES:
        raise ValueError(f'{count} candidate polygons exceeds safe import limit ({MAX_MATCHES}); not truncating data.')
    return count


def get_features_by_pages(envelope, request=request_arcgis):
    """Fallback when returnIdsOnly is unavailable: verified count + small pages.

    Each page is requested with a stable object ID ordering, and the final
    unique feature count must equal the independent count query exactly.
    """
    expected = get_sfha_count(envelope, request=request)
    features = []
    seen_ids = set()
    for offset in range(0, expected, BATCH_SIZE):
        wanted = min(BATCH_SIZE, expected - offset)
        payload = request({
            'f': 'geojson', 'where': BASE_FILTER,
            'geometry': json.dumps(envelope, separators=(',', ':')),
            'geometryType': 'esriGeometryEnvelope', 'inSR': 4326,
            'spatialRel': 'esriSpatialRelIntersects',
            'outFields': 'objectid,fld_zone,zone_subty,sfha_tf',
            'returnGeometry': 'true', 'outSR': 4326,
            'geometryPrecision': 7,
            'orderByFields': 'objectid ASC',
            'resultOffset': offset, 'resultRecordCount': wanted,
        })
        if (payload.get('type') != 'FeatureCollection'
                or not isinstance(payload.get('features'), list)):
            raise ValueError('Paged ArcGIS response was not GeoJSON. Not caching incomplete data.')
        page = [normalize_feature(item) for item in payload['features']]
        if len(page) != wanted:
            raise ValueError('ArcGIS returned a short/long page; not caching incomplete data.')
        for feature in page:
            if feature['id'] in seen_ids:
                raise ValueError('ArcGIS returned duplicate polygon IDs across pages. Not caching.')
            seen_ids.add(feature['id'])
            features.append(feature)
    if len(features) != expected:
        raise ValueError('ArcGIS page count does not match count query. Not caching.')
    return features


def _field(attrs, key):
    return next((value for name, value in attrs.items() if name.lower() == key), None)


def normalize_feature(feature):
    attrs = feature.get('properties') or {}
    geo = feature.get('geometry')
    if not isinstance(geo, dict) or geo.get('type') not in ('Polygon', 'MultiPolygon'):
        raise ValueError('ArcGIS returned missing/non-polygon flood geometry')
    if str(_field(attrs, 'sfha_tf') or '').upper() != 'T':
        raise ValueError('ArcGIS returned a non-SFHA feature; refusing uncertain cache')
    object_id = _field(attrs, 'objectid')
    if object_id is None:
        object_id = feature.get('id')
    if object_id is None:
        raise ValueError('Flood feature is missing its objectid')
    return {
        'type': 'Feature', 'id': int(object_id),
        'properties': {
            'objectid': int(object_id),
            'fld_zone': _field(attrs, 'fld_zone'),
            'zone_subty': _field(attrs, 'zone_subty'),
            'sfha_tf': 'T'
        },
        'geometry': geo,
    }


def get_features(ids, request=request_arcgis):
    result = []
    for pos in range(0, len(ids), BATCH_SIZE):
        batch = ids[pos:pos + BATCH_SIZE]
        payload = request({
            'f': 'geojson', 'objectIds': ','.join(str(x) for x in batch),
            'outFields': 'objectid,fld_zone,zone_subty,sfha_tf',
            'returnGeometry': 'true', 'outSR': 4326,
            'geometryPrecision': 7,
        })
        if payload.get('type') != 'FeatureCollection' or not isinstance(payload.get('features'), list):
            raise ValueError('ArcGIS polygon response was not a GeoJSON FeatureCollection')
        current = [normalize_feature(x) for x in payload['features']]
        returned = {f['id'] for f in current}
        if returned != set(batch) or len(current) != len(batch):
            raise ValueError('ArcGIS omitted or duplicated polygon IDs. Not saving partial data.')
        result.extend(current)
    return result


def import_one(root, property_id, force=False, get_ids=get_sfha_ids, get_polygons=get_features):
    loaded = load_property(root, property_id)
    if loaded is None:
        raise ValueError(f'Property ID {property_id} not found')
    meta, parcel_geom = loaded
    existing, error = read_cache(root, property_id, parcel_geom)
    if existing is not None and not force:
        return {'property_id': property_id, 'tmk': meta['tmk'], 'status': 'cached',
                'feature_count': len(existing['features'])}
    envelope = property_envelope(parcel_geom)
    try:
        ids = get_ids(envelope)
    except ValueError as exc:
        # Some ArcGIS services fail to return the IDs envelope query while
        # still supporting count and paginated GeoJSON queries.
        if 'did not return objectIds' not in str(exc):
            raise
        print('  ID lookup unavailable; trying verified count + GeoJSON pages...', flush=True)
        features = get_features_by_pages(envelope)
        query_method = 'verified_count_and_pages'
    else:
        features = get_polygons(ids)
        if len(features) != len(ids):
            raise ValueError('Polygon query returned incomplete results')
        query_method = 'object_ids'
    contents = {
        'type': 'FeatureCollection', 'complete': True,
        'query_filter': BASE_FILTER, 'query_method': query_method,
        'property_id': property_id, 'tmk': meta['tmk'],
        'source_url': FLOOD_LAYER_URL, 'source_data_date': FLOOD_DATA_DATE,
        'parcel_geometry_sha256': hash_geometry(parcel_geom),
        'fetched_at': utc_now(), 'feature_count': len(features),
        'features': features,
    }
    path = cache_file(root, property_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.geojson.tmp')
    temporary.write_text(json.dumps(contents, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    temporary.replace(path)  # atomic write: never corrupt previously valid cache on failure
    return {'property_id': property_id, 'tmk': meta['tmk'], 'status': 'downloaded',
            'feature_count': len(features)}


def main():
    parser = argparse.ArgumentParser(description='Cache complete FEMA SFHA polygons for Oʻahu parcels')
    parser.add_argument('--limit', type=int, help='Attempt this many imported properties')
    parser.add_argument('--property', type=int, help='Process one property_id')
    parser.add_argument('--force', action='store_true', help='Re-download even if cached')
    args = parser.parse_args()
    import sqlite3
    db_path = ROOT / 'data/landwise.db'
    if not db_path.is_file():
        parser.error('Missing parcel database. Run the original parcel importer first.')
    with sqlite3.connect(db_path) as db:
        ids = [row[0] for row in db.execute('SELECT property_id FROM properties ORDER BY property_id')]
    if args.property is not None:
        ids = [args.property]
    if args.limit is not None:
        ids = ids[:max(args.limit, 0)]
    successes = 0
    for pid in ids:
        print(f'Checking flood polygons for property {pid}...', flush=True)
        try:
            result = import_one(ROOT, pid, force=args.force)
            successes += 1
            print(f"  {result['status']}: {result['feature_count']} SFHA polygons")
        except (HTTPError, URLError, TimeoutError, ConnectionError, RuntimeError, ValueError, OSError, TypeError) as exc:
            print(f'  Warning: property {pid} skipped: {exc}')
    print(f'Usable cache: {successes} / {len(ids)} properties attempted.')
    print('A failed or missing cache produces Insufficient Data in the Risk Assessment page.')


if __name__ == '__main__':
    main()
