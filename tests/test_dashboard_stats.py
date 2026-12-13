from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard_stats import get_dashboard_stats


class DashboardDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'data').mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _connect(self):
        return sqlite3.connect(self.root / 'data' / 'landwise.db')

    def _seed(self, *, include_assessments=True, include_reports=True):
        with self._connect() as db:
            db.executescript('''
              CREATE TABLE properties (
                property_id INTEGER PRIMARY KEY, display_name TEXT, tmk TEXT,
                area_m2 REAL
              );
              INSERT INTO properties VALUES (1, 'Haleiwa parcel', '62003002', 48990.12);
              INSERT INTO properties VALUES (2, 'Wahiawa parcel', 'foo', 1000);
            ''')
            if include_assessments:
                db.executescript('''
                  CREATE TABLE assessments (
                    assessment_id INTEGER PRIMARY KEY, property_id INTEGER,
                    screening_status TEXT, flood_coverage_pct REAL, created_at TEXT
                  );
                  INSERT INTO assessments VALUES (7, 1, 'Review Required', 97.71, '2026-12-06T00:00:00Z');
                  INSERT INTO assessments VALUES (8, 1, 'Review Required', 97.71, '2026-12-07T00:00:00Z');
                ''')
            if include_reports and include_assessments:
                db.executescript('''
                  CREATE TABLE ai_reports (
                    report_id INTEGER PRIMARY KEY, assessment_id INTEGER,
                    generation_status TEXT, generated_at TEXT, summary TEXT
                  );
                  INSERT INTO ai_reports VALUES (1, 7, 'Success', '2026-12-07T00:00:00Z', 'Review flood zone.');
                  INSERT INTO ai_reports VALUES (2, 8, 'Failed', '2026-12-07T00:00:00Z', 'Not completed');
                ''')

    def test_missing_db_not_created(self):
        data = get_dashboard_stats(self.root)
        self.assertEqual(data['property_count'], 0)
        self.assertIn('No landwise.db', data['notice'])
        self.assertFalse((self.root / 'data' / 'landwise.db').exists())

    def test_counts_reflect_real_rows_and_filter_failed_reports(self):
        self._seed()
        data = get_dashboard_stats(self.root)
        self.assertEqual((data['property_count'], data['assessment_count'], data['report_count']), (2, 2, 1))
        self.assertEqual(data['recent_assessments'][0]['assessment_id'], 8)
        self.assertEqual(data['recent_reports'][0]['property_id'], 1)
        self.assertIsNone(data['notice'])

    def test_no_ai_table_yet(self):
        self._seed(include_reports=False)
        data = get_dashboard_stats(self.root)
        self.assertEqual(data['assessment_count'], 2)
        self.assertEqual(data['report_count'], 0)
        self.assertEqual(data['recent_reports'], [])

    def test_just_properties(self):
        self._seed(include_assessments=False)
        data = get_dashboard_stats(self.root)
        self.assertEqual(data['property_count'], 2)
        self.assertEqual(data['assessment_count'], 0)

    def test_invalid_database_not_misreported_as_valid(self):
        (self.root / 'data' / 'landwise.db').write_text('not actually sqlite', encoding='utf-8')
        data = get_dashboard_stats(self.root)
        self.assertIn('could not read', data['notice'])

    def test_missing_properties_table(self):
        with self._connect() as db:
            db.execute('CREATE TABLE unrelated (id INTEGER)')
        data = get_dashboard_stats(self.root)
        self.assertIn('no properties table', data['notice'])


if __name__ == '__main__':
    unittest.main()
