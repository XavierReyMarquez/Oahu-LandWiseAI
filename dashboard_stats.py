from pathlib import Path
import sqlite3


def _empty_dashboard():
    return {
        "property_count": 0,
        "assessment_count": 0,
        "report_count": 0,
        "recent_properties": [],
        "recent_assessments": [],
        "recent_reports": [],
        "notice": None,
    }


def get_dashboard_stats(project_root):
    """Return actual saved totals and recent records. Never modify the database."""
    result = _empty_dashboard()
    db_path = (Path(project_root) / "data" / "landwise.db").resolve()
    if not db_path.is_file():
        result["notice"] = "No landwise.db database found in the data folder. Import parcels first."
        return result

    try:
        # Read-only: never create a new empty database by accident.
        with sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if "properties" not in tables:
                result["notice"] = "The database has no properties table. Run the parcel importer."
                return result

            result["property_count"] = conn.execute(
                "SELECT COUNT(*) FROM properties"
            ).fetchone()[0]
            result["recent_properties"] = [dict(r) for r in conn.execute(
                """SELECT property_id, display_name, tmk, area_m2
                   FROM properties ORDER BY property_id DESC LIMIT 5"""
            )]

            if "assessments" in tables:
                # Total saved assessment runs (not unique properties).
                result["assessment_count"] = conn.execute(
                    "SELECT COUNT(*) FROM assessments"
                ).fetchone()[0]
                result["recent_assessments"] = [dict(r) for r in conn.execute(
                    """SELECT a.assessment_id, a.property_id, p.display_name,
                              p.tmk, a.screening_status, a.flood_coverage_pct,
                              a.created_at
                       FROM assessments AS a
                       JOIN properties AS p ON p.property_id = a.property_id
                       ORDER BY a.assessment_id DESC LIMIT 5"""
                )]

                if "ai_reports" in tables:
                    # Only completed, successful AI generations count as reports.
                    result["report_count"] = conn.execute(
                        "SELECT COUNT(*) FROM ai_reports WHERE generation_status = 'Success'"
                    ).fetchone()[0]
                    result["recent_reports"] = [dict(r) for r in conn.execute(
                        """SELECT r.report_id, r.assessment_id, a.property_id,
                                  p.display_name, p.tmk, r.generated_at,
                                  r.summary
                           FROM ai_reports AS r
                           JOIN assessments AS a ON a.assessment_id = r.assessment_id
                           JOIN properties AS p ON p.property_id = a.property_id
                           WHERE r.generation_status = 'Success'
                           ORDER BY r.report_id DESC LIMIT 5"""
                    )]
    except (sqlite3.DatabaseError, OSError) as exc:
        # Don't show bogus zeros as reliable totals when SQLite can't be read.
        result = _empty_dashboard()
        result["notice"] = (
            "The dashboard could not read the saved database. "
            "Check that data/landwise.db is a valid SQLite file."
        )
    return result
