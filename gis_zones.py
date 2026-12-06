"""Read locally cached zoning and flood-zone point lookups for LandWise AI.

This is a sample point INSIDE each parcel, not a whole-parcel overlap analysis.
Map image overlays are rendered separately by the official ArcGIS services.
"""
import json
import sqlite3
from pathlib import Path

ZONING_LAYER_URL = 'https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/3'
FLOOD_LAYER_URL = 'https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer/5'
ZONING_DATA_DATE = '2023-09-18'
FLOOD_DATA_DATE = '2026-10-13'


def ensure_zone_table(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS property_zone_snapshots (
            property_id INTEGER PRIMARY KEY,
            sample_latitude REAL NOT NULL,
            sample_longitude REAL NOT NULL,
            sample_method TEXT NOT NULL,
            zoning_json TEXT,
            zoning_status TEXT NOT NULL DEFAULT 'not_checked',
            zoning_checked_at TEXT,
            flood_json TEXT,
            flood_status TEXT NOT NULL DEFAULT 'not_checked',
            flood_checked_at TEXT,
            FOREIGN KEY(property_id) REFERENCES properties(property_id)
        )
    ''')


def read_property_zones(project_root, property_id):
    db_file = Path(project_root) / 'data' / 'landwise.db'
    if not db_file.exists():
        raise FileNotFoundError('Import parcels first: python scripts/import_oahu_parcels.py')
    with sqlite3.connect(db_file) as db:
        db.row_factory = sqlite3.Row
        property_row = db.execute(
            'SELECT property_id, tmk FROM properties WHERE property_id = ?', (property_id,)
        ).fetchone()
        if property_row is None:
            return None
        try:
            row = db.execute('''
                SELECT sample_latitude, sample_longitude, sample_method,
                       zoning_json, zoning_status, zoning_checked_at,
                       flood_json, flood_status, flood_checked_at
                FROM property_zone_snapshots WHERE property_id = ?
            ''', (property_id,)).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc).lower():
                raise
            row = None

    result = {
        'property_id': property_id,
        'tmk': property_row['tmk'],
        'method': 'single_interior_point',
        'warning': 'These classifications describe ONE point inside the parcel; they do not measure parcel-wide coverage or flood-zone overlap.',
        'zoning': {
            'status': 'not_checked', 'matches': [], 'checked_at': None,
            'source_url': ZONING_LAYER_URL, 'data_date': ZONING_DATA_DATE,
        },
        'flood': {
            'status': 'not_checked', 'matches': [], 'checked_at': None,
            'source_url': FLOOD_LAYER_URL, 'data_date': FLOOD_DATA_DATE,
        },
        'sample_point': None,
    }
    if row is not None:
        result['sample_point'] = {
            'latitude': row['sample_latitude'], 'longitude': row['sample_longitude'],
            'method': row['sample_method'],
        }
        for kind in ('zoning', 'flood'):
            value = row[f'{kind}_json']
            result[kind]['matches'] = json.loads(value) if value else []
            result[kind]['status'] = row[f'{kind}_status']
            result[kind]['checked_at'] = row[f'{kind}_checked_at']
    return result
