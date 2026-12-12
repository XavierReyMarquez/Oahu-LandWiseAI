const root = document.body;
const message = document.getElementById('ai-message');
const generateButton = document.getElementById('generate-button');
const printButton = document.getElementById('print-button');
let loadedAssessmentId = null;

const text = (id, value) => { document.getElementById(id).textContent = String(value); };
const fmt = (value, suffix = '') =>
  (typeof value === 'number' && Number.isFinite(value))
    ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) + suffix : 'Unknown';
function status(msg, kind = '') {
  message.hidden = false;
  message.textContent = msg;
  message.className = 'message ' + kind;
}
function fillList(id, items, emptyMessage = 'None supplied') {
  const node = document.getElementById(id);
  node.replaceChildren();
  if (!items || !items.length) {
    const li = document.createElement('li');
    li.textContent = emptyMessage;
    node.appendChild(li);
    return;
  }
  for (const item of items) {
    const li = document.createElement('li');
    li.textContent = String(item); // Avoid injecting untrusted HTML from AI or GIS sources
    node.appendChild(li);
  }
}
function showAssessment(data) {
  loadedAssessmentId = Number(data.assessment_id);
  document.getElementById('facts').hidden = false;
  generateButton.disabled = false;
  const pill = document.getElementById('fact-status');
  pill.textContent = data.screening_status || 'Unknown';
  pill.className = 'status-label ' +
    (data.screening_status === 'Review Required' ? 'caution' :
    data.screening_status === 'Insufficient Data' ? 'unknown' : '');
  text('fact-overlap', fmt(data.flood_coverage_pct, '%'));
  text('fact-area', fmt(data.sfha_area_m2, ' m²'));
  text('fact-parcel', fmt(data.parcel_area_m2, ' m²'));
  text('fact-id', '#' + data.assessment_id);
  fillList('fact-zones', (data.zones || []).map(z =>
    `Zone ${z.flood_zone_code}: ${fmt(z.overlap_area_m2, ' m²')} (${fmt(z.overlap_pct, '%')})`),
    data.flood_coverage_pct == null ? 'Unavailable: insufficient flood data' : 'No mapped SFHA overlap found in this assessment');
  fillList('fact-findings', (data.findings || []).map(f => `${f.finding_label}: ${f.explanation}`));
  text('source-date', `FEMA source date: ${data.source?.date || 'Unknown'}. Source claims are limited to saved GIS data.`);
  const link = document.getElementById('source-link');
  const sourceUrl = data.source?.url;
  if (sourceUrl && /^https:\/\//i.test(sourceUrl)) link.href = sourceUrl;
}
function showReport(report) {
  document.getElementById('report-placeholder').hidden = true;
  document.getElementById('report').hidden = false;
  printButton.disabled = false;
  text('report-meta', `Report #${report.report_id} · ${report.model_name} · ${report.generated_at?.slice(0, 10) || ''}`);
  text('report-summary', report.summary);
  fillList('report-concerns', report.concerns, 'No additional concerns identified by this explanation.');
  fillList('report-next-steps', report.next_steps, 'No next steps returned.');
  fillList('report-limitations', report.limitations, 'See source limitations.');
}
async function parseJson(response) {
  try { return await response.json(); }
  catch (_error) { throw new Error(`Unexpected server response (HTTP ${response.status}). Check the Flask terminal.`); }
}
async function loadSaved() {
  try {
    const response = await fetch(root.dataset.latestUrl, {credentials: 'same-origin'});
    const data = await parseJson(response);
    if (!response.ok) throw new Error(data.error || 'Could not load assessment');
    showAssessment(data.assessment);
    if (data.report) {
      showReport(data.report);
      status('Loaded the saved AI report for the latest property assessment.', 'success');
    } else {
      status('Assessment loaded. You can now generate an AI explanation.');
    }
  } catch (error) { status(error.message, 'error'); }
}
generateButton.addEventListener('click', async () => {
  if (!loadedAssessmentId) return;
  generateButton.disabled = true;
  status('Contacting the AI service and generating an explanation…');
  try {
    const response = await fetch(root.dataset.generateUrl, {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'X-CSRF-Token': root.dataset.csrfToken},
      body: JSON.stringify({assessment_id: loadedAssessmentId})
    });
    const data = await parseJson(response);
    if (!response.ok) throw new Error(data.error || `AI request failed (HTTP ${response.status})`);
    showReport(data.report);
    status('New AI explanation saved for this assessment.', 'success');
  } catch (error) { status(error.message, 'error'); }
  finally { generateButton.disabled = false; }
});
printButton.addEventListener('click', () => window.print());
loadSaved();
