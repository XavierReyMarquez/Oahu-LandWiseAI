"""Offline unit tests for the LandWise AI explanation layer.

Run from your existing LandWiseAI project root after copying ai_engine.py:
    python -m pytest -q tests/test_ai_engine.py
No API key or external network access is needed.
"""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from ai_engine import (
    OUTPUT_SCHEMA, AIResultError, AIConfigurationError, build_context,
    validate_ai_output, explain_assessment, generate_for_property,
    latest_context_and_report, get_latest_ai_report, save_ai_report,
)
from risk_engine import ensure_assessment_tables

SAMPLE_REPORT = {
    "summary": "Mapped flood hazard overlap warrants further review.",
    "concerns": ["The saved SFHA overlap is substantial."],
    "next_steps": ["Consult the local floodplain administrator.", "Verify zoning separately."],
    "limitations": ["The calculation uses GIS parcel boundaries, not a survey."],
}


class FakeResponses:
    def __init__(self, output=SAMPLE_REPORT, status="completed"):
        self.output = output
        self.status = status
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            status=self.status,
            output_text=json.dumps(self.output) if self.output is not None else ""
        )


class FakeClient:
    def __init__(self, output=SAMPLE_REPORT, status="completed"):
        self.responses = FakeResponses(output, status)


@pytest.fixture
def project(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    with sqlite3.connect(data_dir / "landwise.db") as db:
        db.execute("""CREATE TABLE properties (
            property_id INTEGER PRIMARY KEY, tmk TEXT, display_name TEXT)""")
        db.execute("INSERT INTO properties VALUES (6,'62003002','Haleiwa parcel')")
        ensure_assessment_tables(db)
        db.execute("""INSERT INTO assessments (
            assessment_id, property_id, screening_status, flood_coverage_pct,
            flood_flag, zoning_flag, missing_data_json, rules_version, created_at,
            flood_source_url, flood_data_date, parcel_area_m2, sfha_area_m2
        ) VALUES (7,6,'Review Required',97.7146,'Identified','Unknown','[]',
            'sfha-overlap-v1','2026-12-06T00:00:00Z',
            'https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer/5',
            '2026-10-13',48990.12,47870.49)""")
        db.execute("""INSERT INTO flood_overlaps (
            assessment_id, property_id, flood_zone_code, overlap_area_m2, overlap_pct,
            calculated_at) VALUES (7,6,'AE',44422.51,90.68,'2026-12-06')""")
        db.execute("""INSERT INTO flood_overlaps (
            assessment_id, property_id, flood_zone_code, overlap_area_m2, overlap_pct,
            calculated_at) VALUES (7,6,'VE',3447.98,7.04,'2026-12-06')""")
        db.execute("""INSERT INTO assessment_findings (
            assessment_id, factor_code, finding_label, severity, explanation
        ) VALUES (7,'flood','Mapped SFHA intersection','Caution',
            'Professional floodplain review is needed.')""")
        db.commit()
    return tmp_path


def test_build_context_only_includes_factual_fields(project):
    assessment, _ = latest_context_and_report(project, 6)
    assert assessment["assessment_id"] == 7
    assert assessment["flood_coverage_pct"] == pytest.approx(97.7146)
    assert len(assessment["zones"]) == 2
    assert "intersection_geometry" not in assessment
    assert "latitude" not in assessment


def test_incomplete_data_never_becomes_zero():
    data = build_context({"assessment_id": 2, "screening_status": "Insufficient Data",
                          "flood_coverage_pct": 0, "sfha_area_m2": 0})
    assert data["flood_coverage_pct"] is None
    assert data["sfha_area_m2"] is None


def test_api_request_uses_json_schema_and_store_false():
    client = FakeClient()
    context = {"screening_status": "Review Required", "flood_coverage_pct": 97.7146}
    result, model = explain_assessment(context, client=client, model="test-model")
    assert result == SAMPLE_REPORT
    assert model == "test-model"
    sent = client.responses.calls[0]
    assert sent["store"] is False
    assert sent["text"]["format"]["type"] == "json_schema"
    assert sent["text"]["format"]["strict"] is True
    assert sent["text"]["format"]["schema"] == OUTPUT_SCHEMA
    assert json.loads(sent["input"])["flood_coverage_pct"] == 97.7146
    assert "Don't invent".lower() not in sent["input"].lower()


def test_invalid_output_rejected():
    with pytest.raises(AIResultError):
        validate_ai_output({"summary": "hi", "concerns": [], "next_steps": []})
    with pytest.raises(AIResultError):
        validate_ai_output({**SAMPLE_REPORT, "concerns": "not a list"})


def test_refusal_or_incomplete_does_not_save(project):
    with pytest.raises(AIResultError):
        generate_for_property(project, 6, 7, client=FakeClient(output=None))
    assert get_latest_ai_report(project, 7) is None
    with pytest.raises(AIResultError):
        generate_for_property(project, 6, 7, client=FakeClient(status="incomplete"))
    assert get_latest_ai_report(project, 7) is None


def test_missing_key_gets_clear_error(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(AIConfigurationError):
        explain_assessment({"screening_status": "Review Required"})


def test_generate_and_read_persisted_report(project):
    report = generate_for_property(project, 6, 7, client=FakeClient(), model="test-model")
    assert report["assessment_id"] == 7
    assert report["summary"] == SAMPLE_REPORT["summary"]
    assert report["next_steps"] == SAMPLE_REPORT["next_steps"]
    context, latest = latest_context_and_report(project, 6)
    assert context["assessment_id"] == 7
    assert latest == report
    with sqlite3.connect(project / "data/landwise.db") as db:
        assert db.execute("SELECT COUNT(*) FROM ai_reports").fetchone()[0] == 1
        saved = json.loads(db.execute("SELECT input_snapshot_json FROM ai_reports").fetchone()[0])
    assert saved["source"]["url"].startswith("https://")


def test_stale_assessment_id_rejected_without_ai_call(project):
    fake = FakeClient()
    with pytest.raises(ValueError, match="newer assessment"):
        generate_for_property(project, 6, 5, client=fake)
    assert fake.responses.calls == []


def test_works_with_empty_saved_report_history(project):
    context, latest = latest_context_and_report(project, 6)
    assert context is not None and latest is None


def test_missing_assessment_gets_no_context(project):
    assert latest_context_and_report(project, 55) == (None, None)
