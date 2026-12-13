# LandWise AI

**AI-Assisted Land Development Risk Screening — Student Prototype**  
**Updated:** December 12, 2026  
**Platform:** Python / Flask web application (local Windows development setup)

LandWise AI is a prototype for exploring selected Oʻahu property parcels and screening their overlap with FEMA-mapped **Special Flood Hazard Areas (SFHAs)**. It combines an interactive Leaflet map, a local SQLite database, zoning/flood-zone map overlays, reproducible geographic calculations, and optional AI-written explanations of saved assessments.

**Important:** LandWise AI is an educational preliminary screening tool. It does **not** determine whether land is safe, buildable, legally approved, insurable, or financially attractive. Parcel boundaries are GIS approximations, not legal surveys. A property with 0% mapped SFHA overlap is not necessarily free of flood hazards.

## Current application features

| Feature | What it does |
| --- | --- |
| Demo login and logout | Restricts dashboard and property pages to a local demonstration account. |
| Live dashboard | Displays counts of imported parcels, saved assessment runs, and **successful** AI reports, plus recent records. |
| Property Explorer | Displays selected real Oʻahu parcel polygons; click a polygon or list item; search by parcel name/TMK/address when available. |
| Map overlays | Toggle Honolulu zoning and FEMA flood-zone image layers from Hawaiʻi's ArcGIS map services. |
| Parcel information | Shows TMK, approximate mapped area, source, and cached zoning/flood classifications at **one interior sample point**. |
| Flood Risk Assessment | Measures whole-parcel overlap with cached FEMA SFHA polygons, displays intersecting area/percent and zone breakdown, and saves the result. |
| AI Analysis (optional) | Sends **saved assessment facts** to an external AI API; returns a summary, concerns, recommended next steps, and limitations; saves successful reports. |
| Reports | Print the assessment or AI analysis using the browser's Print / Save as PDF function. |

**Not yet implemented in these upgrades:** property-to-property comparison screen, retrieval-augmented generation (RAG) from official documents, a production user-account system, full buildability evaluation, or an independent flood-forecasting AI model. Do not describe these as working features in the final demo.

## Requirements

- Windows computer and Visual Studio Code (or another editor).
- Python installed; a terminal where `python --version` works (otherwise try `py --version`).
- Internet connection for initial GIS imports, Leaflet/Esri Leaflet libraries, map tiles, GIS overlay imagery, and live AI calls.
- An existing LandWise AI project containing the merged Flask routes/modules from the previous upgrades. **This README documents the project; it does not include the application's source code or datasets.**
- Optional for live AI explanations: an OpenAI API key with appropriate model access and billing/credits. API billing is separate from ChatGPT plans.

## 1. First-time setup (Windows / PowerShell)

Open the project folder in VS Code, then open **Terminal > New Terminal**. Confirm that the terminal is in the directory containing `app.py`.

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If `requirements.txt` is missing, install the libraries used by the completed upgrades, then save the resulting environment:

```powershell
python -m pip install flask python-dotenv shapely pyproj openai pytest
python -m pip freeze > requirements.txt
```

These commands are intended for the existing Python implementation of the project, **not** for a hypothetical GeoPandas/RAG extension. If PowerShell blocks activation, select `.venv\Scripts\python.exe` as the VS Code Python interpreter or invoke that Python executable directly.

### Local environment variables

Create or update `.env` in the project root. **Keep real secrets only on your computer.** Use your own values; the example values below are placeholders:

```dotenv
SECRET_KEY=replace_with_a_long_random_value
DEMO_USER=demo
DEMO_PASSWORD=replace_with_your_local_demo_password
OPENAI_API_KEY=replace_with_your_api_key_if_using_ai
LANDWISE_AI_MODEL=gpt-5.4-mini
```

Generate a Flask session secret with:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

`OPENAI_API_KEY` is required only when making live AI requests. Model availability and pricing can change; update `LANDWISE_AI_MODEL` to a supported model if necessary. Never commit `.env` or expose the API key in a video or screenshot. Confirm `.gitignore` excludes `.env` and `.venv/`.

## 2. Set up or restore property data

If you already have `data/landwise.db`, `data/selected_parcels.geojson` and `data/flood_cache/` from your successful imports, **keep them**. Do not recreate blank copies or rerun importers unnecessarily.

For a fresh installation with no prepared project data, run these from the project root in order:

```powershell
python scripts/import_oahu_parcels.py
python scripts/import_parcel_zones.py
python scripts/cache_flood_polygons.py --limit 2
python scripts/cache_flood_polygons.py
```

The importers retrieve selected parcels, cached single-point zoning/flood classifications, and per-property SFHA polygons. They depend on the availability and responses of remote government GIS services. If an importer reports an HTTP error or cannot verify complete geometry, retry later. A missing/incomplete flood cache should produce **Insufficient Data**, never an assumed 0% overlap.

For one property only, to refresh its SFHA cache (replace `6` with the SQLite `property_id`):

```powershell
python scripts/cache_flood_polygons.py --property 6 --force
```

**Do not confuse a property's database ID with its TMK.** For example, `/properties/6/assessment` addresses `property_id=6`, not TMK `6`.

## 3. Start and use the application

From the project root, activate the virtual environment and run:

```powershell
python app.py
```

Open **http://127.0.0.1:5000/** in a browser. Sign in using the `DEMO_USER` and `DEMO_PASSWORD` configured in your `.env`.

1. **Dashboard:** View live record counts and recent activities. Imported properties = property rows; saved assessments = all assessment runs, including reruns; AI reports = successful generations only.
2. **Property Explorer:** Choose **Explore properties** or **Property Explorer**. Select a polygon/list item, search by name or TMK, and inspect parcel details. Toggle map overlays in the map's layer control.
3. **Zoning and flood lookup:** Inspect the classifications cached for a point inside the parcel. These are **not** full-parcel determinations.
4. **Risk Assessment:** Select a parcel and click **Run Flood Risk Assessment**. Click **Run assessment** to calculate/save results, then review map shading, the percentage, affected area, zones, and screening findings.
5. **AI Analysis:** From the assessment page, select **Explain with AI** (if linked) or open `/properties/<property_id>/ai`. Ensure a saved assessment exists. Click **Generate AI explanation**, and review the summary, concerns, next steps, and limitations. The explanation uses saved assessment facts; **RAG is not enabled**.
6. **Reports:** Use **Print report** on the Risk Assessment or AI Analysis page. In your browser's print dialog, select **Save as PDF** if desired.
7. **Log out:** Use **Log out** in the application header.

To stop the server, return to the terminal and press **Ctrl+C**.

For full instructions and screenshots, see **`LandWiseAI_User_Manual.pdf`** (or the editable `.docx` copy) in the documentation package.

## 4. Main project structure (representative)

```text
LandWiseAI/
├── app.py
├── parcel_store.py
├── gis_zones.py
├── risk_engine.py
├── ai_engine.py
├── dashboard_stats.py
├── requirements.txt
├── .env                     # local only; do not commit
├── templates/
│   ├── login.html
│   ├── dashboard.html
│   ├── properties.html
│   ├── risk_assessment.html
│   └── ai_analysis.html
├── static/
│   ├── css/
│   └── js/
├── scripts/
│   ├── import_oahu_parcels.py
│   ├── import_parcel_zones.py
│   └── cache_flood_polygons.py
├── data/
│   ├── landwise.db
│   ├── selected_parcels.geojson
│   ├── flood_cache/
│   └── assessment_geometries/
└── tests/
```

The contents above describe the **intended assembled project**. The exact file tree on your computer may differ because the application was constructed through multiple incremental upgrades. The README does not replace the installation notes inside those upgrade packages.

## 5. Verification and tests

Check that login works, the dashboard displays non-hard-coded totals, the Explorer loads parcels, the layer toggles work, and a saved assessment opens after refreshing the page. Also test a property with missing flood cache: the outcome should say **Insufficient Data**.

If you copied the automated tests from the relevant upgrades:

```powershell
python -m pytest -q tests/test_risk_engine.py
python -m pytest -q tests/test_ai_engine.py
python -m pytest -q tests/test_dashboard_stats.py
```

These are **offline tests**; they do not verify your live GIS server connection or the external AI API. The AI generation test in the browser may make a billable API request.

## 6. Common problems

| Symptom | What to check |
| --- | --- |
| `ModuleNotFoundError` | Activate `.venv`, check VS Code interpreter, run `python -m pip install -r requirements.txt`. |
| Dashboard shows 0 unexpectedly | Ensure `dashboard_stats.py` exists, the dashboard route passes `stats=...`, and the actual `data/landwise.db` contains records. |
| No parcel polygons | Verify `data/landwise.db` and `data/selected_parcels.geojson` were populated by the parcel importer. Check browser console/API error. |
| GIS zoning/flood overlays not visible | Check internet/network access and the Hawaiʻi map services; base parcel geometry may still display from cache. |
| Parcel zones show “Not imported yet” | Run `python scripts/import_parcel_zones.py`. |
| Risk result is “Insufficient Data” | Check `data/flood_cache/property_<id>.geojson`, rerun `cache_flood_polygons.py` for that ID, and do **not** substitute zero. |
| No saved assessment on AI page | Go to the Risk Assessment page, click **Run assessment**, then reload AI Analysis. |
| AI request fails | Confirm `OPENAI_API_KEY`, model access/credits, internet, and Flask terminal error. Restart Flask after changing `.env`. |
| `404` for a page | Confirm all its routes were merged into `app.py` **above** `app.run()` and there are no duplicates. |
| Print button unavailable | Create/load the saved assessment or report first. |

## 7. Limitations and safety

- Flood analysis checks **mapped Special Flood Hazard Area overlap**, not all possible flood hazards.
- Zone X, drainage, terrain slope, erosion, permits, legal zoning compliance, development feasibility, and investment returns are **not** assessed by this version.
- Map-based zoning/flood classification in the Explorer comes from a single point inside the parcel, not a complete parcel-wide zoning analysis.
- Source layers are snapshots and can be outdated. Verify with the responsible agency before real-world decisions.
- The application uses a **demo account** and Flask's local development server; do not expose it as a public production site without proper security, authentication, deployment, and independent testing.
- AI explanations can make mistakes. Their measurements originate from the deterministic Risk Assessment Engine; they are **not** independently checked against retrieved ordinances or documents.

## GIS data sources

- State of Hawaiʻi Oʻahu parcel layer: https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/11
- State GIS Honolulu zoning layer: https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer/3
- State GIS Oʻahu FEMA flood hazard layer: https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer/5
- Background maps: OpenStreetMap via Leaflet; zoning/flood overlays via Esri Leaflet.

**Documentation status:** Based on the LandWise AI upgrade source packages and the successful risk-assessment test shown in this project conversation. The exact state of the current files on your computer, live AI API access, and all GIS services has **not** been independently re-tested for this documentation release.
