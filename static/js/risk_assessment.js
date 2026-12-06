// Upgrade 4: Assessment is computed by Flask from cached official FEMA polygons.
// Missing data is never labeled as 0% exposure.
const root = document.body;
const selectedPropertyId = Number(root.dataset.propertyId);
const map = L.map('risk-map').setView([21.47, -157.97], 11);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  maxZoom: 19
}).addTo(map);
let riskLayer = null;
const runButton = document.getElementById('run-button');
const printButton = document.getElementById('print-button');
const message = document.getElementById('risk-message');
const results = document.getElementById('risk-results');

function put(id, text) { document.getElementById(id).textContent = String(text); }
function appendText(parent, tag, text, cls) {
  const element = document.createElement(tag);
  element.textContent = String(text);
  if (cls) element.className = cls;
  parent.appendChild(element);
  return element;
}
function prettyNumber(value, suffix='') {
  if (value == null || !Number.isFinite(Number(value))) return 'Unknown';
  return Number(value).toLocaleString(undefined, {maximumFractionDigits:2}) + suffix;
}
function showMessage(text, isError=false) {
  message.hidden = false; message.textContent = text;
  message.className = isError ? 'notice-error' : 'note';
}

async function showParcel() {
  try {
    const response = await fetch(root.dataset.propertiesUrl, {credentials:'same-origin'});
    if (!response.ok) throw new Error('Parcel map unavailable');
    const data = await response.json();
    const feature = (data.features || []).find(f => Number(f.properties?.property_id) === selectedPropertyId);
    if (!feature) throw new Error('Parcel not found in map data');
    const shape = L.geoJSON(feature, {style:{color:'#157c51',weight:4,fillOpacity:.14,fillColor:'#54a777'}}).addTo(map);
    map.fitBounds(shape.getBounds().pad(.4), {maxZoom:17});
  } catch (error) { showMessage('Could not draw parcel: '+error.message, true); }
}
function showAnalysis(result) {
  results.hidden = false;
  message.hidden = true;
  printButton.disabled = false;
  const status = document.getElementById('risk-status');
  status.textContent = result.screening_status;
  status.className = 'status-line '+(result.screening_status === 'Review Required'?'caution':result.screening_status === 'Insufficient Data'?'unknown':'');
  put('risk-percent', result.flood_coverage_pct == null ? 'Unknown' : `${prettyNumber(result.flood_coverage_pct)}%`);
  put('risk-area', prettyNumber(result.sfha_area_m2,' m²'));
  put('parcel-area', prettyNumber(result.parcel_area_m2,' m²'));
  put('assessment-number', `#${result.assessment_id}`);
  put('assessment-date', result.created_at?.slice(0,10) || 'Unknown');

  const zones = document.getElementById('risk-zones');
  zones.replaceChildren();
  if (result.zones.length === 0) {
    appendText(zones, 'p', result.flood_coverage_pct == null
      ? 'No calculation available — flood geometry missing or invalid.'
      : 'No intersecting mapped SFHA polygons were found in the cached source.', 'note');
  } else {
    for (const z of result.zones) {
      appendText(zones, 'p', `Zone ${z.flood_zone_code}: ${prettyNumber(z.overlap_area_m2)} m² (${prettyNumber(z.overlap_pct)}% of parcel)`, 'zone-record');
    }
  }
  const findings = document.getElementById('risk-findings');
  findings.replaceChildren();
  for (const finding of result.findings || []) {
    const div = document.createElement('div'); div.className='finding-record';
    appendText(div, 'strong', finding.finding_label);
    appendText(div, 'p', finding.explanation);
    findings.appendChild(div);
  }
  const sources = document.getElementById('risk-sources');
  sources.replaceChildren();
  appendText(sources, 'p', 'FEMA DFIRM dataset date: '+(result.flood_data_date || 'Unknown'), 'source-line');
  appendText(sources, 'p', 'Polygon cache retrieved: '+(result.flood_cache_checked_at || 'Unavailable'), 'source-line');
  appendText(sources, 'p', `Area calculation: ${result.rules_version} · ${'EPSG:26904 (NAD83 / UTM zone 4N)'}`, 'source-line');
  const a = appendText(sources, 'a', 'View official flood GIS source', 'source-line');
  a.href = 'https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer/5';
  a.target='_blank'; a.rel='noopener noreferrer';
  appendText(sources, 'p', result.limitations, 'source-line');
  for (const issue of result.missing_data || []) appendText(sources, 'p', issue, 'notice-error');

  if (riskLayer) { map.removeLayer(riskLayer); riskLayer=null; }
  if (result.intersection_geometry) {
    riskLayer = L.geoJSON({type:'Feature', properties:{}, geometry:result.intersection_geometry}, {
      style:{color:'#9d3247',weight:2,fillColor:'#ef7893',fillOpacity:.56}
    }).addTo(map);
  }
}
async function latestAssessment() {
  try {
    const response = await fetch(root.dataset.latestUrl, {credentials:'same-origin'});
    if (response.status === 404) {
      showMessage('No saved assessment yet. Click Run assessment. First, import flood polygons using scripts/cache_flood_polygons.py.');
      return;
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Unable to retrieve assessment');
    showAnalysis(data);
  } catch (error) { showMessage(error.message, true); }
}
runButton.addEventListener('click', async () => {
  runButton.disabled = true;
  showMessage('Calculating flood-zone overlap from locally cached polygons…');
  try {
    const response = await fetch(root.dataset.runUrl, {
      method:'POST', credentials:'same-origin',
      headers:{'X-CSRF-Token':root.dataset.csrfToken}
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Assessment failed');
    showAnalysis(data);
  } catch (error) { showMessage(error.message, true); }
  finally {runButton.disabled=false;}
});
printButton.addEventListener('click', () => window.print());
showParcel();
latestAssessment();
