import os
import json
import sqlite3
import secrets
import hmac
from pathlib import Path
from dotenv import load_dotenv
from flask import jsonify
from flask import abort, jsonify
from flask import abort, jsonify, request, session, redirect, url_for, render_template
from flask import Flask, render_template, request, redirect, url_for, session
from dashboard_stats import get_dashboard_stats
from parcel_store import get_parcel_feature_collection 
from werkzeug.security import generate_password_hash, check_password_hash
from gis_zones import read_property_zones
from risk_engine import load_property, assess_property, get_assessment
from ai_engine import (
    AIConfigurationError, AIResultError,
    latest_context_and_report, generate_for_property,
)


load_dotenv()


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ["SECRET_KEY"]

# Temporary demo account
DEMO_USER = os.environ["DEMO_USER"]
DEMO_PASSWORD_HASH = generate_password_hash(os.environ["DEMO_PASSWORD"])


@app.route("/")
def home():
    if "username" in session:
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    error = None

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")

        if username == DEMO_USER and check_password_hash(
            DEMO_PASSWORD_HASH, password
        ):
            session.clear()
            session["username"] = username
            return redirect(url_for("dashboard"))

        error = "Incorrect username or password."

    return render_template("login.html", error=error)


@app.route('/dashboard')
def dashboard():
    if 'username' not in session:
        return redirect(url_for('login'))
    return render_template(
        'dashboard.html',
        username=session['username'],
        stats=get_dashboard_stats(app.root_path),
    )


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/properties")
def properties():
    if "username" not in session:
        return redirect(url_for("login"))
    return render_template("properties.html")


@app.route("/api/properties")
def api_properties():
    if "username" not in session:
        return jsonify({"error": "Login required"}), 401
    try:
        return jsonify(get_parcel_feature_collection(app.root_path))
    except (FileNotFoundError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 503

@app.route('/api/properties/<int:property_id>/zones')
def api_property_zones(property_id):
    if 'username' not in session:
        return jsonify({'error': 'Login required'}), 401
    try:
        result = read_property_zones(app.root_path, property_id)
    except (FileNotFoundError, ValueError, sqlite3.Error) as exc:
        return jsonify({'error': str(exc)}), 503
    if result is None:
        return jsonify({'error': 'Property not found'}), 404
    return jsonify(result)

@app.route('/properties/<int:property_id>/assessment')
def risk_assessment_page(property_id):
    if 'username' not in session:
        return redirect(url_for('login'))
    loaded = load_property(app.root_path, property_id)
    if loaded is None:
        abort(404)
    metadata, _ = loaded
    if '_risk_csrf' not in session:
        session['_risk_csrf'] = secrets.token_urlsafe(32)
    return render_template(
        'risk_assessment.html',
        property_id=property_id, tmk=metadata['tmk'],
        property_name=metadata['display_name'],
        risk_csrf_token=session['_risk_csrf'],
    )

@app.route('/api/properties/<int:property_id>/assess', methods=['POST'])
def api_property_assess_run(property_id):
    if 'username' not in session:
        return jsonify({'error': 'Login required'}), 401
    expected = session.get('_risk_csrf', '')
    provided = request.headers.get('X-CSRF-Token', '')
    if not expected or not hmac.compare_digest(provided, expected):
        return jsonify({'error': 'Invalid form token; refresh the page'}), 403
    try:
        result = assess_property(app.root_path, property_id)
    except (FileNotFoundError, ValueError, OSError, sqlite3.Error) as exc:
        app.logger.exception('Property assessment failed')
        return jsonify({'error': str(exc)}), 503
    if result is None:
        return jsonify({'error': 'Property not found'}), 404
    return jsonify(result)

@app.route('/api/properties/<int:property_id>/assess/latest')
def api_property_assess_latest(property_id):
    if 'username' not in session:
        return jsonify({'error': 'Login required'}), 401
    try:
        result = get_assessment(app.root_path, property_id)
    except (FileNotFoundError, ValueError, sqlite3.Error) as exc:
        return jsonify({'error': str(exc)}), 503
    if result is None:
        return jsonify({'error': 'No saved assessment yet'}), 404
    return jsonify(result)

@app.route('/properties/<int:property_id>/ai')
def ai_analysis_page(property_id):
    if 'username' not in session:
        return redirect(url_for('login'))
    # No need for a fresh assessment; the page reports when one is missing.
    from risk_engine import load_property
    try:
        parcel = load_property(app.root_path, property_id)
    except (FileNotFoundError, ValueError, sqlite3.Error):
        abort(503)
    if parcel is None:
        abort(404)
    if '_ai_csrf' not in session:
        session['_ai_csrf'] = secrets.token_urlsafe(32)
    metadata, _ = parcel
    return render_template('ai_analysis.html',
        property_id=property_id, property_name=metadata['display_name'],
        tmk=metadata['tmk'], ai_csrf_token=session['_ai_csrf'])


@app.route('/api/properties/<int:property_id>/ai/latest')
def api_property_ai_latest(property_id):
    if 'username' not in session:
        return jsonify({'error': 'Login required'}), 401
    try:
        context, report = latest_context_and_report(app.root_path, property_id)
    except (FileNotFoundError, sqlite3.Error, ValueError):
        app.logger.exception('Could not read AI context')
        return jsonify({'error': 'Unable to load assessment data.'}), 503
    if context is None:
        return jsonify({'error': 'Run a flood risk assessment first.'}), 404
    return jsonify({'assessment': context, 'report': report})


@app.route('/api/properties/<int:property_id>/ai/generate', methods=['POST'])
def api_property_ai_generate(property_id):
    if 'username' not in session:
        return jsonify({'error': 'Login required'}), 401
    expected = session.get('_ai_csrf', '')
    supplied = request.headers.get('X-CSRF-Token', '')
    if not expected or not hmac.compare_digest(expected, supplied):
        return jsonify({'error': 'Invalid form token. Refresh the page.'}), 403
    request_data = request.get_json(silent=True) or {}
    assessment_id = request_data.get('assessment_id')
    if not isinstance(assessment_id, int) or isinstance(assessment_id, bool) or assessment_id < 1:
        return jsonify({'error': 'Invalid assessment ID. Refresh the page.'}), 400
    try:
        report = generate_for_property(app.root_path, property_id, assessment_id)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 409
    except AIConfigurationError as exc:
        return jsonify({'error': str(exc)}), 503
    except AIResultError as exc:
        return jsonify({'error': str(exc)}), 502
    except (FileNotFoundError, sqlite3.Error):
        app.logger.exception('Could not persist AI report')
        return jsonify({'error': 'Database error; existing assessment was not changed.'}), 503
    except Exception as exc:
        # API errors are deliberately sanitized so credentials/request details are not shown.
        # Only network / model provider errors are caught here, not application bugs.
        from openai import OpenAIError
        if isinstance(exc, OpenAIError):
            app.logger.warning('OpenAI API request failed: %s', type(exc).__name__)
            return jsonify({'error': 'AI service unavailable or account/model access issue. Check your API key, billing and connection.'}), 502
        raise
    return jsonify({'report': report})

if __name__ == "__main__":
    app.run(debug=True)
