"""Load saved Oahu parcel geometry and metadata for Flask API responses."""
import json
import sqlite3
from pathlib import Path


def get_parcel_feature_collection(project_root):
    root = Path(project_root)
    database = root / 'data' / 'landwise.db'
    boundaries = root / 'data' / 'selected_parcels.geojson'
    if not database.exists() or not boundaries.exists():
        raise FileNotFoundError('Real parcels are not imported. Run: python scripts/import_oahu_parcels.py')

    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute('''
            SELECT p.property_id, p.tmk, p.display_name, p.address,
                   p.latitude, p.longitude, p.area_m2,
                   p.geometry_feature_id, s.name AS source_name,
                   s.source_url, s.data_date
            FROM properties p
            LEFT JOIN data_sources s ON p.parcel_source_id = s.source_id
            ORDER BY p.display_name, p.tmk
        ''').fetchall()

    stored = json.loads(boundaries.read_text(encoding='utf-8'))
    if stored.get('type') != 'FeatureCollection':
        raise ValueError('Expected a GeoJSON FeatureCollection.')
    geometry_by_id = {
        str(f['id']): f['geometry']
        for f in stored.get('features', [])
        if f.get('geometry') and f.get('id') is not None
    }
    features = []
    for row in rows:
        geometry = geometry_by_id.get(str(row['geometry_feature_id']))
        if not geometry:
            continue
        features.append({
            'type': 'Feature',
            'id': row['property_id'],
            'geometry': geometry,
            'properties': {
                'property_id': row['property_id'],
                'tmk': row['tmk'],
                'display_name': row['display_name'],
                'address': row['address'],
                'latitude': row['latitude'],
                'longitude': row['longitude'],
                'area_m2': row['area_m2'],
                'zoning': None,  # Will be imported in a future milestone.
                'flood_status': None,  # Not assessed yet.
                'source_name': row['source_name'],
                'source_url': row['source_url'],
                'data_date': row['data_date'],
            }
        })
    return {'type': 'FeatureCollection', 'features': features}
