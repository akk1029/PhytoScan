// PhytoScan · fields.js
// Your fields: growth stage, the field form, choosing a field when scanning.

// ── Fields ─────────────────────────────────────────
let myFields = [];

let fieldsLoaded = false;

let openNewFieldForm = false;

let fieldOpts = { radii_km: [5, 10, 25, 50], duration_range: [80, 200] };

const STAGE_LABEL = { not_sown: 'Not sown yet', vegetative: 'Vegetative stage', reproductive: 'Reproductive stage',
                      ripening: 'Ripening stage', past_harvest: 'Past the expected harvest' };

const STAGE_ORDER = ['vegetative', 'reproductive', 'ripening'];

// Dates follow the interface language (ms-MY gives "28 Dis").
function uiLocale() { return window.PhytoI18n && PhytoI18n.current() === 'ms' ? 'ms-MY' : undefined; }

function shortDate(iso) {
  return new Date(iso + 'T00:00:00').toLocaleDateString(uiLocale(), { day: 'numeric', month: 'short' });
}

function stageShort(st) {
  if (!st) return '';
  if (!STAGE_ORDER.includes(st.key)) return STAGE_LABEL[st.key];
  return st.day != null ? `${STAGE_LABEL[st.key]}, day ${st.day} of about ${st.duration}` : STAGE_LABEL[st.key];
}

function stageLine(st) {
  if (!st) return 'Add a sowing date and days to harvest to see the growth stage.';
  if (st.key === 'not_sown') return `Not sown yet: sowing in ${-st.day} day${st.day === -1 ? '' : 's'}.`;
  if (st.key === 'past_harvest') return `Past the expected harvest (${shortDate(st.harvest_about)}). Update the sowing date for the next crop.`;
  const next = { vegetative: `reproductive from ${shortDate(st.reproductive_from)}`,
                 reproductive: `ripening from ${shortDate(st.ripening_from)}`,
                 ripening: `harvest about ${shortDate(st.harvest_about)}` }[st.key];
  return `${stageShort(st)} · ${next}`;
}

async function loadFields() {
  try {
    const d = await getJSON('/fields');
    myFields = d.fields;
    fieldOpts = { radii_km: d.radii_km, duration_range: d.duration_range };
    fieldsLoaded = true;
  } catch (err) { /* keep what we had */ }
  renderFieldSelect();
  // Never replace a form someone is filling in; saving re-renders explicitly.
  if (openNewFieldForm) renderFields('new');
  else if (!document.querySelector('#fields-panel form')) renderFields();
  openNewFieldForm = false;
}

function addFieldFromAlerts() {
  openNewFieldForm = true;
  showProfile('fields');
}

function rememberField(v) { try { localStorage.setItem('phytoscan.field', v); } catch (e) { /* optional */ } }

function renderFieldSelect() {
  const wrap = document.getElementById('field-pick'), sel = document.getElementById('field-select');
  wrap.hidden = !myFields.length;
  if (!myFields.length) { sel.innerHTML = ''; return; }
  let saved = null;
  try { saved = localStorage.getItem('phytoscan.field'); } catch (e) { /* optional */ }
  const ids = myFields.map(f => String(f.id));
  sel.innerHTML = '<option value="">No field</option>' +
    myFields.map(f => `<option value="${Number(f.id)}">${escapeHtml(f.name)}</option>`).join('');
  sel.value = saved === '' ? '' : (ids.includes(saved) ? saved : ids[0]);
}

function renderFields(editing) {           // editing: a field id, 'new', or nothing
  const el = document.getElementById('fields-panel');
  if (!el) return;
  const intro = `<p class="form-note" style="margin-top:0">Only you can see your fields. The growth stage shapes the advice,
    and the location brings alerts when others share a disease nearby.</p>`;
  const cards = myFields.map(f => editing === f.id ? fieldForm(f) : `
    <div class="field-card">
      <div class="fc-head"><span class="fc-name">${escapeHtml(f.name)}</span>
        <span class="btn-row-inline" style="margin:0">
          <button class="btn-text" onclick="renderFields(${Number(f.id)})">Edit</button>
          <button class="btn-text danger" onclick="deleteField(${Number(f.id)})">Delete</button>
        </span></div>
      <div class="fc-line">${escapeHtml(stageLine(f.stage))}</div>
      <div class="fc-sub">${[f.variety ? escapeHtml(f.variety) : '',
        f.stage && f.stage.basis === 'flowering' ? 'counted from flowering' : '',
        f.latitude == null ? 'No location, so no nearby alerts'
          : (f.alerts_on ? `Alerts within ${f.alert_radius_km} km` : 'Alerts off')].filter(Boolean).join(' · ')}</div>
      ${f.seasons && f.seasons.length ? `<div class="fc-sub">Past crops: ${f.seasons.slice(0, 3).map(x =>
        `${x.variety ? escapeHtml(x.variety) + ', ' : ''}sown ${shortDate(x.sowing_date)} ${new Date(x.sowing_date).getFullYear()}`).join('; ')}</div>` : ''}
    </div>`).join('');
  el.innerHTML = intro + cards + (editing === 'new' ? fieldForm(null) : `
    <div class="btn-row"><button class="btn btn-secondary" onclick="renderFields('new')">
      <i class="ph-bold ph-plus" aria-hidden="true"></i>Add a field</button></div>`);
  if (editing !== undefined) document.getElementById('fd-name')?.focus();
}

function fieldForm(f) {
  const v = f || { name: '', variety: '', sowing_date: '', duration_days: '', latitude: null, longitude: null,
                   alert_radius_km: 10, alerts_on: true };
  const [lo, hi] = fieldOpts.duration_range;
  return `
    <form class="field-card" onsubmit="event.preventDefault(); saveField(${f ? Number(f.id) : 'null'})">
      <label class="field"><span>Name</span>
        <input class="input" id="fd-name" maxlength="60" required value="${escapeHtml(v.name)}" placeholder="North plot" /></label>
      <label class="field"><span>Variety <small style="display:inline">(optional)</small></span>
        <input class="input" id="fd-variety" maxlength="80" value="${escapeHtml(v.variety || '')}" placeholder="IR64" /></label>
      <div class="two-col">
        <label class="field"><span>Sowing date</span>
          <input class="input" type="date" id="fd-sown" value="${escapeHtml(v.sowing_date || '')}" /></label>
        <label class="field"><span>Days to harvest</span>
          <input class="input" type="number" inputmode="numeric" min="${lo}" max="${hi}" id="fd-days"
                 value="${v.duration_days ? Number(v.duration_days) : ''}" placeholder="110" /></label>
      </div>
      <p class="form-note" style="margin-top:-0.4rem">Count from the day the seed was sown, nursery included. Days to harvest
        is on the seed bag or from your extension office; IR64 takes about 110.</p>
      <label class="field"><span>Flowering seen on <small style="display:inline">(optional)</small></span>
        <input class="input" type="date" id="fd-flower" value="${escapeHtml(v.flowering_date || '')}" />
        <small>Once the crop flowers, enter the day. The stage then counts from flowering, which is more accurate, especially outside the tropics. A new sowing date starts a new season.</small></label>
      <div class="field"><span>Location</span>
        <div class="two-col">
          <input class="input" id="fd-lat" inputmode="decimal" placeholder="Latitude" aria-label="Latitude" value="${v.latitude ?? ''}" />
          <input class="input" id="fd-lng" inputmode="decimal" placeholder="Longitude" aria-label="Longitude" value="${v.longitude ?? ''}" />
        </div>
        <button type="button" class="btn-text" style="margin-top:0.4rem" onclick="fillFieldLocation()">
          <i class="ph-bold ph-crosshair" aria-hidden="true"></i> Use where I am now</button>
        <small id="fd-loc-status">Stand in the field and tap above, or type the coordinates.</small>
      </div>
      <label class="toggle-row" for="fd-alerts">
        <span class="tr-text"><strong>Alert me about diseases shared nearby</strong>
          <em>Uses the field's location, which nobody else sees.</em></span>
        <input type="checkbox" id="fd-alerts" ${v.alerts_on ? 'checked' : ''} />
      </label>
      <label class="field"><span>Alert distance</span><div class="select-wrap"><select id="fd-radius">
        ${fieldOpts.radii_km.map(r => `<option value="${r}" ${r === v.alert_radius_km ? 'selected' : ''}>Within ${r} km</option>`).join('')}
      </select></div></label>
      <p class="form-error" id="fd-err" role="alert" hidden></p>
      <div class="btn-row two">
        <button class="btn btn-primary" type="submit">Save field</button>
        <button class="btn btn-secondary" type="button" onclick="renderFields()">Cancel</button>
      </div>
    </form>`;
}

function fillFieldLocation() {
  const st = document.getElementById('fd-loc-status');
  if (!navigator.geolocation) { st.textContent = 'This browser cannot share a location. Type the coordinates instead.'; return; }
  st.textContent = 'Finding your location…';
  navigator.geolocation.getCurrentPosition(pos => {
    document.getElementById('fd-lat').value = pos.coords.latitude.toFixed(5);
    document.getElementById('fd-lng').value = pos.coords.longitude.toFixed(5);
    st.textContent = 'Location filled in. Save the field to keep it.';
  }, () => { st.textContent = 'Location not available. Allow it in the browser, or type the coordinates.'; },
  { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 });       // a fresh fix: you are standing in the field
}

async function saveField(id) {
  const val = x => document.getElementById(x).value.trim();
  const payload = {
    name: val('fd-name'), variety: val('fd-variety'), sowing_date: val('fd-sown'), duration_days: val('fd-days'),
    flowering_date: val('fd-flower'),
    latitude: val('fd-lat'), longitude: val('fd-lng'),
    alerts_on: document.getElementById('fd-alerts').checked,
    alert_radius_km: Number(document.getElementById('fd-radius').value),
  };
  const data = await submitJSON(id ? '/fields/' + id : '/fields', payload, 'fd-err', id ? 'PATCH' : 'POST');
  if (!data) return;
  notice(id ? 'Field saved.' : 'Field added.');
  await loadFields();
  renderFields();
  refreshAlertBadge();
}

async function deleteField(id) {
  const f = myFields.find(x => x.id === id);
  if (!confirm(`Delete ${f ? f.name : 'this field'}? Its scans stay; they just stop being linked to it.`)) return;
  const { res, data } = await api('/fields/' + id, { method: 'DELETE' });
  if (!res.ok) { notice(data.message || 'Could not delete the field.', true); return; }
  notice('Field deleted.');
  await loadFields();
  renderFields();
  refreshAlertBadge();
}

async function linkField(scanId, value) {
  const { res, data } = await api('/scans/' + scanId, { method: 'PATCH', json: { field_id: value ? Number(value) : null } });
  if (!res.ok) { notice(data.message || 'Could not link the field.', true); return; }
  notice(data.field ? `Linked to ${data.field.name}.` : 'No longer linked to a field.');
  if (sdScan && sdScan.id === scanId) renderAdvice('sd-advice', scanId, sdScan.name);
}
