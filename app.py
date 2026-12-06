import os
import json
import sqlite3
from pathlib import Path
from dotenv import load_dotenv
from flask import jsonify
from flask import Flask, render_template, request, redirect, url_for, session
from parcel_store import get_parcel_feature_collection 
from werkzeug.security import generate_password_hash, check_password_hash
from gis_zones import read_property_zones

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


@app.route("/dashboard")
def dashboard():
    if "username" not in session:
        return redirect(url_for("login"))

    return render_template(
        "dashboard.html",
        username=session["username"]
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

if __name__ == "__main__":
    app.run(debug=True)
