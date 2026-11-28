// PhytoScan · map.js
// The map of scans and fields, and the location opt-in for new scans.

// ── Map ────────────────────────────────────────────
let mapObj = null;

let mapMarkers = [];

async function loadMap() {
  const canvas = document.getElementById('map-canvas');
  const empty  = document.getElementById('map-empty');
  const legend = document.getElementById('map-legend');
  let pts = { mine: [], community: [] };

  try {
    pts = await getJSON('/map/points');
  } catch (err) {
    empty.textContent = 'Could not load scan locations: ' + err.message;
  }

  const all = [...pts.mine.map(p => ({ ...p, mine: true })), ...pts.community.map(p => ({ ...p, mine: false }))];
  const myPlots = pts.fields || [];
  if (!all.length && !myPlots.length) {
    canvas.classList.remove('active');
    legend.hidden = true;
    empty.style.display = 'block';
    return;
  }
  empty.style.display = 'none';
  legend.hidden = false;
  document.getElementById('legend-fields').hidden = !myPlots.length;
  canvas.classList.add('active');

  if (!mapObj) {
    mapObj = L.map('map-canvas');
    L.tileLayer(window.PHYTO.tileUrl, {
      // Shared coordinates are rounded to about 1 km, so street-level zoom
      // would suggest a precision the data does not have.
      maxZoom: 14,
      attribution: window.PHYTO.tileAttribution
    }).addTo(mapObj);
  }

  mapMarkers.forEach(m => mapObj.removeLayer(m));
  // Nearby scans gather into numbered clusters until you zoom in.
  const cluster = L.markerClusterGroup({ maxClusterRadius: 40, showCoverageOnHover: false });
  all.forEach(s => {
    const sev = (s.severity || '').toLowerCase();
    const color = isUrgent(s) ? '#e5484d' : (sev.includes('medium') ? '#e0952a' : '#1f7a3d');
    // Yours: solid with a white ring. Others: white centre, coloured ring.
    const html = s.mine ? `<span class="mk mine" style="background:${color}"></span>`
                        : `<span class="mk others" style="border-color:${color}"></span>`;
    const size = s.mine ? 18 : 14;
    cluster.addLayer(L.marker([s.latitude, s.longitude], {
      icon: L.divIcon({ className: '', html, iconSize: [size, size], iconAnchor: [size / 2, size / 2] }),
      title: sentence(s.disease_name),
    }).bindPopup(
      `<strong>${escapeHtml(sentence(s.disease_name))}</strong><br/>` +
      `${s.confidence}% · ${escapeHtml(s.severity)} · ${timeAgo(s.scanned_at)}<br/>` +
      `${s.mine ? 'Your scan' : 'Shared by ' + authorLine(s.author)}<br/>` +
      `<a href="#scan=${Number(s.scan_id)}">Open scan</a>`));
  });
  mapMarkers = [cluster.addTo(mapObj)];
  // Your fields: a square, and the alert distance as a dashed circle.
  myPlots.forEach(f => {
    mapMarkers.push(L.marker([f.latitude, f.longitude], {
      icon: L.divIcon({ className: '', html: '<span class="mk-field"></span>', iconSize: [16, 16], iconAnchor: [8, 8] }),
      title: f.name, zIndexOffset: 500,
    }).addTo(mapObj).bindPopup(`<strong>${escapeHtml(f.name)}</strong><br/>` +
      (f.alerts_on ? `Alerts within ${Number(f.alert_radius_km)} km` : 'Alerts off')));
    if (f.alerts_on) {
      mapMarkers.push(L.circle([f.latitude, f.longitude], { radius: f.alert_radius_km * 1000, color: '#0f5226',
        weight: 1.5, dashArray: '6 6', fill: true, fillOpacity: 0.04, interactive: false }).addTo(mapObj));
    }
  });

  // The container was display:none until now, so Leaflet must re-measure it.
  mapObj.invalidateSize();
  const pts2 = [...all.map(s => [s.latitude, s.longitude]), ...myPlots.map(f => [f.latitude, f.longitude])];
  mapObj.fitBounds(L.latLngBounds(pts2).pad(0.3), { maxZoom: 12 });
}

// ── Location opt-in (per browser, never on by default) ──
const LOC_KEY = 'phytoscan.shareLocation';

function locSharingOn() {
  try { return localStorage.getItem(LOC_KEY) === '1'; } catch (err) { return false; }
}

function updateLocStatus(msg) {
  document.getElementById('loc-status').textContent = msg || (locSharingOn()
    ? 'Location tagging is on. New scans will be saved with coordinates.'
    : 'Location tagging is off. Scans are saved without a location.');
}

function initLocationToggle() {
  const t = document.getElementById('loc-toggle');
  t.checked = locSharingOn();
  updateLocStatus();
  t.addEventListener('change', () => {
    try { localStorage.setItem(LOC_KEY, t.checked ? '1' : '0'); } catch (err) { /* private mode */ }
    if (!t.checked) { updateLocStatus(); return; }
    updateLocStatus('Requesting location permission…');
    requestLocation().then(c => updateLocStatus(c
      ? 'Location available. New scans will be tagged.'
      : 'Permission denied or unavailable — scans will be saved without a location.'));
  });
}

function requestLocation() {
  return new Promise(resolve => {
    if (!locSharingOn() || !navigator.geolocation) return resolve(null);
    navigator.geolocation.getCurrentPosition(
      pos => resolve({ lat: pos.coords.latitude, lng: pos.coords.longitude }),
      ()  => resolve(null),
      { enableHighAccuracy: false, timeout: 8000, maximumAge: 300000 }
    );
  });
}
