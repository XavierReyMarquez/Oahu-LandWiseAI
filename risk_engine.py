"""LandWise AI: reproducible preliminary *flood SFHA overlap* assessments.

This module never treats a failed/unavailable GIS query as zero flood hazard.
A complete cache contains only FEMA Special Flood Hazard Area (SFHA) polygons.
The result is not a legal flood determination or development approval.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import shape, mapping, GeometryCollection
from shapely.ops import transform, unary_union

FLOOD_LAYER_URL = 'https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer/5'
FLOOD_DATA_DATE = '2026-10-13'
RULE_VERSION = 'sfha-overlap-v1'
AREA_CRS = 'EPSG:26904'  # NAD83 / UTM zone 4N, appropriate for Oahu
MIN_INTERSECTION_M2 = 0.01  # numerical sliver tolerance, not a legal buffer


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def hash_geometry(geometry):
    return hashlib.sha256(json.dumps(geometry, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def projected_polygon(geojson_geometry):
    if not geojson_geometry or geojson_geometry.get('type') not in ('Polygon', 'MultiPolygon'):
        raise ValueError('Parcel or flood boundary must be a Polygon or MultiPolygon')
    geom = shape(geojson_geometry)
    if not geom.is_valid:
        geom = geom.buffer(0)
    if geom.is_empty or geom.area <= 0:
        raise ValueError('Empty or invalid polygon')
    transformer = Transformer.from_crs('EPSG:4326', AREA_CRS, always_xy=True)
    return transform(transformer.transform, geom)


def load_property(root, property_id):
    """Return (SQLite property metadata, GeoJSON boundary) using the *feature ID* join."""
    root = Path(root)
    db_file = root / 'data/landwise.db'
    geo_file = root / 'data/selected_parcels.geojson'
    if not db_file.is_file() or not geo_file.is_file():
        raise FileNotFoundError('Run the original parcel importer first')
    with sqlite3.connect(db_file) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('''SELECT property_id, tmk, display_name, geometry_feature_id,
                                    latitude, longitude FROM properties WHERE property_id = ?''',
                         (property_id,)).fetchone()
        if row is None:
            return None
        meta = dict(row)
    contents = json.loads(geo_file.read_text(encoding='utf-8'))
    if contents.get('type') != 'FeatureCollection':
        raise ValueError('Parcel file is not a GeoJSON FeatureCollection')
    for feature in contents.get('features', []):
        if str(feature.get('id')) == str(meta['geometry_feature_id']):
            return meta, feature['geometry']
    raise ValueError(f'Parcel {property_id} has no matching boundary in selected_parcels.geojson')


def cache_file(root, property_id):
    return Path(root) / 'data' / 'flood_cache' / f'property_{property_id}.geojson'


def read_cache(root, property_id, parcel_geometry):
    path = cache_file(root, property_id)
    if not path.is_file():
        return None, 'Flood polygons not imported yet. Run: python scripts/cache_flood_polygons.py --limit 2'
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
        if (payload.get('type') != 'FeatureCollection'
                or payload.get('complete') is not True
                or payload.get('source_url') != FLOOD_LAYER_URL
                or payload.get('query_filter') != "sfha_tf = 'T'"
                or payload.get('parcel_geometry_sha256') != hash_geometry(parcel_geometry)):
            return None, 'Flood cache is incomplete or outdated. Re-run the flood cache importer.'
        features = payload.get('features')
        if not isinstance(features, list) or len(features) != payload.get('feature_count'):
            return None, 'Flood cache feature count is inconsistent. Reimport it.'
        for feature in features:
            if feature.get('geometry', {}).get('type') not in ('Polygon', 'MultiPolygon'):
                return None, 'Flood cache has an invalid polygon. Reimport it.'
            if str(feature.get('properties', {}).get('sfha_tf', '')).upper() != 'T':
                return None, 'Flood cache has a non-SFHA polygon. Reimport it.'
        return payload, None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None, 'Flood cache could not be read. Reimport it.'


def calculate_overlap(parcel_geometry, flood_features):
    """Calculate planar area in local projected CRS, with union to prevent double counting."""
    parcel = projected_polygon(parcel_geometry)
    area = float(parcel.area)
    if area <= 0:
        raise ValueError('Parcel projected area must be positive')
    by_code = {}
    for feature in flood_features:
        props = feature.get('properties') or {}
        if str(props.get('sfha_tf', '')).upper() != 'T':
            raise ValueError('Expected only verified SFHA polygon features')
        code = str(props.get('fld_zone') or 'Unspecified SFHA').strip().upper()
        boundary = projected_polygon(feature['geometry'])
        clipped = parcel.intersection(boundary)
        if not clipped.is_empty and clipped.area > MIN_INTERSECTION_M2:
            by_code.setdefault(code, []).append(clipped)

    zone_clips = {}
    for code, parts in by_code.items():
        zone_clips[code] = unary_union(parts)
    combined = unary_union(list(zone_clips.values())) if zone_clips else GeometryCollection()
    intersect_area = max(0.0, min(area, float(combined.area)))
    overlap = round(100.0 * intersect_area / area, 4)
    breakdown = [
        {
            'flood_zone_code': code,
            'overlap_area_m2': round(float(zone_clips[code].area), 2),
            'overlap_pct': round(float(zone_clips[code].area) * 100.0 / area, 4)
        }
        for code in sorted(zone_clips)
    ]
    # convert calculated geometry to latitude/longitude for Leaflet rendering.
    transformer_back = Transformer.from_crs(AREA_CRS, 'EPSG:4326', always_xy=True)
    intersection_wgs84 = transform(transformer_back.transform, combined)
    if intersection_wgs84.is_empty or intersection_wgs84.geom_type not in ('Polygon','MultiPolygon'):
        intersection_geom = None
    else:
        intersection_geom = mapping(intersection_wgs84)
    return {
        'parcel_area_m2': round(area, 2),
        'sfha_area_m2': round(intersect_area, 2),
        'sfha_overlap_pct': overlap,
        'zones': breakdown,
        'intersection_geometry': intersection_geom
    }


def ensure_assessment_tables(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS assessments (
        assessment_id INTEGER PRIMARY KEY,
        property_id INTEGER NOT NULL,
        screening_status TEXT NOT NULL,
        flood_coverage_pct REAL,
        flood_flag TEXT NOT NULL,
        zoning_flag TEXT NOT NULL DEFAULT 'Unknown',
        missing_data_json TEXT NOT NULL DEFAULT '[]',
        rules_version TEXT NOT NULL,
        created_at TEXT NOT NULL,
        flood_source_url TEXT,
        flood_data_date TEXT,
        flood_cache_checked_at TEXT,
        parcel_area_m2 REAL,
        sfha_area_m2 REAL,
        parcel_geometry_sha256 TEXT,
        intersection_file TEXT,
        FOREIGN KEY(property_id) REFERENCES properties(property_id)
    );
    CREATE TABLE IF NOT EXISTS assessment_findings (
        finding_id INTEGER PRIMARY KEY,
        assessment_id INTEGER NOT NULL,
        factor_code TEXT NOT NULL,
        finding_label TEXT NOT NULL,
        severity TEXT NOT NULL,
        explanation TEXT NOT NULL,
        metric_value REAL,
        metric_unit TEXT,
        source_id INTEGER,
        FOREIGN KEY(assessment_id) REFERENCES assessments(assessment_id)
    );
    CREATE TABLE IF NOT EXISTS flood_overlaps (
        overlap_id INTEGER PRIMARY KEY,
        assessment_id INTEGER NOT NULL,
        property_id INTEGER NOT NULL,
        flood_zone_code TEXT NOT NULL,
        overlap_area_m2 REAL NOT NULL,
        overlap_pct REAL NOT NULL,
        source_id INTEGER,
        calculated_at TEXT NOT NULL,
        calculation_notes TEXT,
        FOREIGN KEY(assessment_id) REFERENCES assessments(assessment_id),
        FOREIGN KEY(property_id) REFERENCES properties(property_id)
    );
    ''')


    # Migrate optional metadata fields if a student created the tables earlier.
    expected_columns = {
        'assessments': {
            'flood_source_url': 'TEXT', 'flood_data_date': 'TEXT',
            'flood_cache_checked_at': 'TEXT', 'parcel_area_m2': 'REAL',
            'sfha_area_m2': 'REAL', 'parcel_geometry_sha256': 'TEXT',
            'intersection_file': 'TEXT',
        },
        'flood_overlaps': {'assessment_id': 'INTEGER'},
    }
    for table, columns in expected_columns.items():
        existing = {column[1] for column in db.execute(f'PRAGMA table_info({table})')}
        for name, sql_type in columns.items():
            if name not in existing:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {sql_type}')


def assess_property(root, property_id):
    """Compute assessment from local verified cache; never access GIS network in request."""
    root = Path(root)
    loaded = load_property(root, property_id)
    if loaded is None:
        return None
    meta, parcel_geometry = loaded
    parcel_hash = hash_geometry(parcel_geometry)
    cache, error = read_cache(root, property_id, parcel_geometry)
    created = utc_now()
    zoning_flag = 'Unknown'  # point-based zoning is NOT parcel-wide development approval
    metrics = None
    findings = []
    missing = []
    if error:
        missing.append(error)
        status = 'Insufficient Data'
        flood_flag = 'Unknown'
        findings.append(('flood', 'Flood assessment unavailable', 'Unknown', error, None, None))
    else:
        try:
            metrics = calculate_overlap(parcel_geometry, cache['features'])
        except (ValueError, TypeError, KeyError) as exc:
            missing.append('Unable to calculate overlap from the cached polygons: ' + str(exc))
            status = 'Insufficient Data'
            flood_flag = 'Unknown'
            findings.append(('flood', 'Flood geometry could not be evaluated', 'Unknown', missing[-1], None, None))
        else:
            if metrics['sfha_area_m2'] > MIN_INTERSECTION_M2:
                status = 'Review Required'
                flood_flag = 'Identified'
                msg = (f"{metrics['sfha_overlap_pct']}% of this GIS parcel intersects mapped FEMA Special Flood Hazard Area "
                       "polygons. Professional floodplain review is needed.")
                findings.append(('flood', 'Mapped SFHA intersection', 'Caution', msg, metrics['sfha_overlap_pct'], '%'))
            else:
                status = 'No Mapped Concern Identified'
                flood_flag = 'Not Identified'
                findings.append(('flood', 'No mapped SFHA intersection found', 'Information',
                                 'This search found no parcel overlap with mapped SFHA polygons in the selected dataset. '
                                 'It does not establish that the property is flood-free or development-ready.', 0.0, '%'))
    findings.append(('zoning', 'Zoning requires independent review', 'Unknown',
                     'The separate zoning point lookup is informational only; whole-parcel zoning and permitted uses are not verified.',
                     None, None))
    with sqlite3.connect(root / 'data/landwise.db') as db:
        db.execute('PRAGMA foreign_keys = ON')
        ensure_assessment_tables(db)
        cur = db.execute('''INSERT INTO assessments
            (property_id, screening_status, flood_coverage_pct, flood_flag, zoning_flag,
             missing_data_json, rules_version, created_at, flood_source_url, flood_data_date,
             flood_cache_checked_at, parcel_area_m2, sfha_area_m2, parcel_geometry_sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''', (
            property_id, status, metrics['sfha_overlap_pct'] if metrics else None,
            flood_flag, zoning_flag, json.dumps(missing), RULE_VERSION, created,
            FLOOD_LAYER_URL, FLOOD_DATA_DATE, cache.get('fetched_at') if cache else None,
            metrics['parcel_area_m2'] if metrics else None,
            metrics['sfha_area_m2'] if metrics else None, parcel_hash))
        assessment_id = cur.lastrowid
        for finding in findings:
            db.execute('''INSERT INTO assessment_findings
                (assessment_id, factor_code, finding_label, severity, explanation, metric_value, metric_unit)
                VALUES (?, ?, ?, ?, ?, ?, ?)''', (assessment_id, *finding))
        if metrics:
            for zone in metrics['zones']:
                db.execute('''INSERT INTO flood_overlaps
                    (assessment_id, property_id, flood_zone_code, overlap_area_m2, overlap_pct,
                     calculated_at, calculation_notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?)''', (
                    assessment_id, property_id, zone['flood_zone_code'], zone['overlap_area_m2'],
                    zone['overlap_pct'], created, f'Computed in {AREA_CRS}; union of clipped polygons'))
            intersection_folder = root / 'data' / 'assessment_geometries'
            intersection_folder.mkdir(parents=True, exist_ok=True)
            rel = f'data/assessment_geometries/assessment_{assessment_id}.geojson'
            # Save the analysis geometry as an immutable report snapshot.
            output = root / rel
            output.write_text(json.dumps({'type': 'FeatureCollection', 'features': ([{
                'type': 'Feature', 'properties': {'assessment_id': assessment_id},
                'geometry': metrics['intersection_geometry']
            }] if metrics['intersection_geometry'] else [])}), encoding='utf-8')
            db.execute('UPDATE assessments SET intersection_file = ? WHERE assessment_id = ?', (rel, assessment_id))
        db.commit()
    return get_assessment(root, property_id, assessment_id)


def get_assessment(root, property_id, assessment_id=None):
    root = Path(root)
    path = root / 'data/landwise.db'
    if not path.is_file():
        raise FileNotFoundError('Parcel database missing')
    with sqlite3.connect(path) as db:
        db.row_factory = sqlite3.Row
        try:
            if assessment_id is None:
                record = db.execute('''SELECT a.*, p.tmk, p.display_name FROM assessments a
                    JOIN properties p ON p.property_id = a.property_id
                    WHERE a.property_id = ? ORDER BY a.assessment_id DESC LIMIT 1''', (property_id,)).fetchone()
            else:
                record = db.execute('''SELECT a.*, p.tmk, p.display_name FROM assessments a
                    JOIN properties p ON p.property_id = a.property_id
                    WHERE a.property_id = ? AND a.assessment_id = ?''', (property_id, assessment_id)).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table' in str(exc):
                return None
            raise
        if not record:
            return None
        result = dict(record)
        result['missing_data'] = json.loads(result.pop('missing_data_json'))
        result['findings'] = [dict(x) for x in db.execute(
            'SELECT factor_code, finding_label, severity, explanation, metric_value, metric_unit FROM assessment_findings WHERE assessment_id = ?',
            (result['assessment_id'],))]
        result['zones'] = [dict(x) for x in db.execute(
            'SELECT flood_zone_code, overlap_area_m2, overlap_pct FROM flood_overlaps WHERE assessment_id = ? ORDER BY flood_zone_code',
            (result['assessment_id'],))]
    result['intersection_geometry'] = None
    rel = result.get('intersection_file')
    if rel:
        candidate = root / rel
        if candidate.is_file():
            try:
                contents = json.loads(candidate.read_text(encoding='utf-8'))
                features = contents.get('features') or []
                if features:
                    result['intersection_geometry'] = features[0].get('geometry')
            except (ValueError, OSError):
                pass
    result['source_label'] = 'State of Hawaiʻi GIS / FEMA Oʻahu DFIRM'
    result['limitations'] = ('Screening covers FEMA mapped Special Flood Hazard Areas only. It does not assess shaded Zone X, Zone D, '
                             'unmapped flooding, drainage, slope, construction feasibility, or legal zoning. '
                             'Parcel geometry is a GIS approximation, not a survey. This result is not a safety or approval decision.')
    return result
