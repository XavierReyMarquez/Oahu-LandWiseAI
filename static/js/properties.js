const map = L.map('map').setView([21.47, -157.97], 10);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
}).addTo(map);

// Esri Leaflet renders the government polygon maps as images. It does NOT
// download every zoning/flood polygon and therefore avoids huge GeoJSON files.
const overlayStatus = document.getElementById('overlay-status');
// Keep the selected parcel boundaries and points above translucent map imagery.
map.createPane('parcelPolygons');
map.getPane('parcelPolygons').style.zIndex = 610;
map.createPane('parcelDots');
map.getPane('parcelDots').style.zIndex = 615;
if (L.esri && typeof L.esri.dynamicMapLayer === 'function') {
  const zoning = L.esri.dynamicMapLayer({
    url: 'https://geodata.hawaii.gov/arcgis/rest/services/ParcelsZoning/MapServer',
    layers: [3], opacity: 0.45, format: 'png32',
    attribution: 'State of Hawaiʻi GIS / City and County of Honolulu',
  });
  const flood = L.esri.dynamicMapLayer({
    url: 'https://geodata.hawaii.gov/arcgis/rest/services/Hazards/MapServer',
    layers: [5], opacity: 0.45, format: 'png32',
    attribution: 'FEMA NFHL via State of Hawaiʻi GIS',
  });
  L.control.layers(null, {
    'County zoning (Sep 2023)': zoning,
    'FEMA flood zones (Oct 2026)': flood,
  }, {collapsed: false}).addTo(map);
  zoning.on('requesterror', () => { overlayStatus.textContent = ' Zoning overlay unavailable from GIS server.'; });
  flood.on('requesterror', () => { overlayStatus.textContent = ' Flood overlay unavailable from GIS server.'; });
} else {
  overlayStatus.textContent = ' Government overlay library did not load. Parcels will still display.';
}

const list = document.getElementById('property-list');
const resultCount = document.getElementById('result-count');
const details = document.getElementById('property-details');
const zoneDetails = document.getElementById('zone-details');
const search = document.getElementById('search');
const parcelLayers = new Map();
let features = [];
let selectedId = null;

function textNode(parent, tag, value, className = '') {
  const el = document.createElement(tag);
  el.textContent = String(value);
  if (className) el.className = className;
  parent.appendChild(el);
  return el;
}

function applyStyle(layer, selected) {
  layer.setStyle({
    color: selected ? '#ef9a35' : '#0e764b',
    weight: selected ? 4 : 3,
    fillColor: selected ? '#f9be6c' : '#47af79',
    fillOpacity: selected ? 0.48 : 0.28,
  });
  if (selected) layer.bringToFront();
}

function selectParcel(feature) {
  const p = feature.properties;
  selectedId = p.property_id;
  for (const [id, group] of parcelLayers) applyStyle(group.polygon, id === selectedId);
  const parcel = parcelLayers.get(selectedId);
  if (parcel) {
    map.fitBounds(parcel.polygon.getBounds(), {padding: [40, 40], maxZoom: 17});
    parcel.polygon.openPopup();
  }

  details.replaceChildren();
  textNode(details, 'h2', p.display_name);
  const dl = document.createElement('dl');
  const pairs = [
    ['Tax Map Key (TMK)', p.tmk],
    ['Approx. parcel area', p.area_m2 == null ? 'Unavailable' : `${Number(p.area_m2).toLocaleString()} m²`],
    ['Zoning / flood lookup', 'See separate classification panel below'],
    ['Source date', p.data_date || 'Not provided'],
  ];
  for (const [label, value] of pairs) {
    const cell = document.createElement('div');
    cell.className = 'detail-pair';
    textNode(cell, 'dt', label);
    textNode(cell, 'dd', value);
    dl.appendChild(cell);
  }
  details.appendChild(dl);
  textNode(details, 'p', 'Parcel boundary is an approximate GIS reference, not a legal survey.', 'note');
  if (p.source_url) {
    const a = document.createElement('a');
    a.className = 'link';
    a.href = p.source_url;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.textContent = 'View official parcel data source';
    details.appendChild(a);
  }
  const assessmentLink = document.createElement('a');
  assessmentLink.className = 'risk-entry-link';
  assessmentLink.href = `/properties/${encodeURIComponent(selectedId)}/assessment`;
  assessmentLink.textContent = 'Run Flood Risk Assessment →';
  details.appendChild(assessmentLink);
  renderList();
  loadZoneInfo(selectedId);
}

async function loadZoneInfo(propertyId) {
  zoneDetails.replaceChildren();
  textNode(zoneDetails, 'h2', 'Zoning & FEMA flood-zone lookup');
  textNode(zoneDetails, 'p', 'Loading cached data for the selected parcel…', 'note');
  try {
    const response = await fetch(`${document.body.dataset.propertiesUrl}/${propertyId}/zones`, {credentials: 'same-origin'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not load zone lookup');
    if (selectedId !== propertyId) return; // Ignore stale responses after switching parcels.
    zoneDetails.replaceChildren();
    textNode(zoneDetails, 'h2', 'Zoning & FEMA flood-zone lookup');
    const formats = [
      ['Zoning at sampled point', data.zoning, match => [match.zone_class, match.zoning_des || match.zoning_lab].filter(Boolean).join(' — ')],
      ['FEMA flood zone at sampled point', data.flood, match => [match.fld_zone, match.zone_subty].filter(Boolean).join(' — ') + (match.sfha_tf === 'T' ? ' (SFHA = Yes)' : '')],
    ];
    for (const [title, group, format] of formats) {
      textNode(zoneDetails, 'h3', title);
      if (group.status === 'not_checked') {
        textNode(zoneDetails, 'p', 'Not imported yet. Run python scripts/import_parcel_zones.py', 'note');
      } else if (group.status === 'no_match') {
        textNode(zoneDetails, 'p', 'No mapped classification was returned at this point. Coverage is unknown; do not assume no hazard.', 'note');
      } else if (group.status === 'ok') {
        for (const m of group.matches) textNode(zoneDetails, 'p', format(m) || 'Classification unavailable', 'zone-result');
      } else {
        textNode(zoneDetails, 'p', 'Data unavailable', 'note');
      }
      textNode(zoneDetails, 'p', `GIS source date: ${group.data_date} · Last checked: ${group.checked_at || 'Not checked'}`, 'source-note');
      const source = document.createElement('a');
      source.textContent = 'View official GIS layer';
      source.href = group.source_url;
      source.target = '_blank'; source.rel = 'noopener noreferrer'; source.className = 'link';
      zoneDetails.appendChild(source);
    }
    textNode(zoneDetails, 'p', data.warning, 'note');
  } catch (error) {
    if (selectedId !== propertyId) return;
    zoneDetails.replaceChildren();
    textNode(zoneDetails, 'h2', 'Zoning & FEMA flood-zone lookup');
    textNode(zoneDetails, 'p', error.message, 'error');
  }
}

function renderList() {
  const term = search.value.toLowerCase().trim();
  const filtered = features.filter(f => {
    const p = f.properties;
    return [p.display_name, p.tmk, p.address || ''].some(v => String(v).toLowerCase().includes(term));
  });
  resultCount.textContent = `${filtered.length} of ${features.length} shown`;
  list.replaceChildren();
  if (!filtered.length) {
    textNode(list, 'p', 'No matching parcels.');
    return;
  }
  for (const feature of filtered) {
    const p = feature.properties;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = `property-row${p.property_id === selectedId ? ' active' : ''}`;
    button.setAttribute('aria-pressed', String(p.property_id === selectedId));
    textNode(button, 'strong', p.display_name);
    textNode(button, 'small', `TMK ${p.tmk} · ${p.area_m2 == null ? 'Size unavailable' : Math.round(p.area_m2).toLocaleString() + ' m²'}`);
    button.addEventListener('click', () => selectParcel(feature));
    list.appendChild(button);
  }
}

async function loadParcels() {
  try {
    const response = await fetch(document.body.dataset.propertiesUrl, {credentials: 'same-origin'});
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Could not load parcels');
    if (payload.type !== 'FeatureCollection') throw new Error('Invalid parcel GeoJSON response');
    features = payload.features || [];
    const allBounds = L.latLngBounds([]);
    for (const feature of features) {
      if (!feature.geometry) continue;
      const p = feature.properties;
      const layer = L.geoJSON(feature, {
        pane: 'parcelPolygons',
        style: {color: '#0e764b', weight: 3, fillColor: '#47af79', fillOpacity: 0.28}
      }).addTo(map);
      const polygon = layer.getLayers()[0];
      if (!polygon || typeof polygon.getBounds !== 'function') continue;
      const popup = document.createElement('span');
      popup.textContent = `${p.display_name} · TMK ${p.tmk}`;
      polygon.bindPopup(popup);
      polygon.on('click', () => selectParcel(feature));
      let center = polygon.getBounds().getCenter();
      const dot = L.circleMarker(center, {
        pane: 'parcelDots',
        radius: 6, color: '#fff', weight: 2, fillColor: '#0c6642', fillOpacity: 1
      }).addTo(map);
      dot.on('click', () => selectParcel(feature));
      parcelLayers.set(p.property_id, {polygon, dot});
      allBounds.extend(polygon.getBounds());
    }
    if (allBounds.isValid()) map.fitBounds(allBounds.pad(0.18), {maxZoom: 12});
    renderList();
    if (!features.length) textNode(list, 'p', 'No parcel polygons loaded. Check the import script.');
  } catch (error) {
    resultCount.textContent = 'Unavailable';
    list.replaceChildren();
    textNode(list, 'p', error.message, 'error');
  }
}

search.addEventListener('input', renderList);
loadParcels();
