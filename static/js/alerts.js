// PhytoScan · alerts.js
// Alerts: updates, your serious results, diseases near your fields, done items.

// ── Alerts ─────────────────────────────────────────
async function loadAlerts() {
  const el = document.getElementById('alerts-list'), nb = document.getElementById('alerts-nearby');
  let a;
  try { a = await getJSON('/alerts'); }
  catch (err) { el.innerHTML = emptyState('Could not load alerts: ' + err.message); nb.innerHTML = ''; return; }
  lastOpenCount = a.open_count;
  setAlertBadge(a.open_count + lastUnread);
  el.innerHTML = a.yours.length ? a.yours.map(yourAlertHtml).join('')
    : emptyState('Nothing open. No High or Critical results are waiting for follow-up.');
  if (!a.fields.total) {
    nb.innerHTML = `<p class="form-note" style="margin-top:0">Add your field with its location to hear when others share a disease nearby.</p>
      <div class="btn-row"><button class="btn btn-secondary" onclick="addFieldFromAlerts()">
        <i class="ph-bold ph-plus" aria-hidden="true"></i>Add a field</button></div>`;
  } else if (!a.fields.watching) {
    nb.innerHTML = emptyState('None of your fields has a location with alerts on. Edit a field in Profile to turn them on.');
  } else {
    nb.innerHTML = a.nearby.length ? a.nearby.map(nearbyHtml).join('')
      : emptyState(`Nothing shared within your alert distance in the last ${a.outbreak_days} days.`);
  }
  loadNotifications();
  const done = [...a.done.yours.map(yourAlertHtml), ...a.done.nearby.map(nearbyHtml)];
  document.getElementById('alerts-done').innerHTML = done.length ? done.join('')
    : emptyState('Solved results and checked alerts appear here.');
  setCount('n-results', a.yours.filter(x => x.status === 'open').length);
  setCount('n-nearby', a.nearby.length);
  setCount('n-done', done.length);
}

function yourAlertHtml(x) {
  const chip = x.status === 'watching' ? '<span class="chip">Watching</span>'
    : x.status === 'solved' ? '<span class="chip ok">Solved</span>'
    : `<span class="chip hot">${escapeHtml(x.severity)}</span>`;
  const sub = [`Scanned ${timeAgo(x.scanned_at)}`, x.field ? escapeHtml(x.field.name) : '',
    x.status !== 'open' && x.status_at ? `${x.status === 'solved' ? 'solved' : 'treated'} ${timeAgo(x.status_at)}` : '']
    .filter(Boolean).join(' · ');
  return `
    <div class="alert-item">
      <div class="ai-head"><span class="ai-name">${escapeHtml(sentence(x.disease_name))}</span>${chip}</div>
      <div class="ai-sub">${sub}</div>
      ${x.note ? `<div class="ai-note">${escapeHtml(x.note)}</div>` : ''}
      <div class="btn-row-inline"><button class="btn-text" onclick="openScan(${Number(x.scan_id)})">
        ${x.status === 'open' ? 'See what to do' : 'Open the scan'}</button></div>
    </div>`;
}

function nearbyHtml(g) {
  const key = `${Number(g.field.id)}-${g.disease_id}`;
  const args = `'${key}', ${Number(g.field.id)}, '${escapeHtml(g.disease_id)}'`;
  const sub = `${g.count} shared scan${g.count === 1 ? '' : 's'} within ${g.radius_km} km of ${escapeHtml(g.field.name)} ·
    nearest about ${g.nearest_km} km · latest ${timeAgo(g.latest_at)}${g.status === 'checked' ? ` · you checked ${timeAgo(g.checked_at)}` : ''}`;
  const actions = g.status === 'new'
    ? `<button class="btn-text" onclick="checkForm(${args})">I checked my field</button>
       <button class="btn-text" onclick="foundIt(${Number(g.field.id)})">I found it: scan a leaf</button>
       <button class="btn-text" onclick="showView('map')">See on the map</button>`
    : g.status === 'found' ? `<button class="btn-text" onclick="openScan(${Number(g.found_scan_id)})">Open your scan</button>`
    : `<button class="btn-text" onclick="undoCheck(${args})">Undo</button>`;
  return `
    <div class="alert-item">
      <div class="ai-head"><span class="ai-name">${escapeHtml(sentence(g.disease_name))} nearby</span>
        ${g.status === 'new' ? '<span class="chip hot">New</span>' : g.status === 'found' ? '<span class="chip hot">Found in your field</span>' : '<span class="chip ok">Checked</span>'}</div>
      <div class="ai-sub">${sub}</div>
      ${g.note ? `<div class="ai-note">${escapeHtml(g.note)}</div>` : ''}
      <div class="btn-row-inline">${actions}</div>
      <div id="ck-${key}"></div>
    </div>`;
}

function checkForm(key, fieldId, diseaseId) {
  document.getElementById('ck-' + key).innerHTML = `
    <label class="field" style="margin-top:0.6rem"><span>What did you find? <small style="display:inline">(optional, only you see this)</small></span>
      <textarea class="input" id="ck-note-${key}" maxlength="500" placeholder="Walked the field, no signs yet"></textarea></label>
    <p class="form-error" id="ck-err-${key}" role="alert" hidden></p>
    <div class="btn-row two">
      <button class="btn btn-primary" onclick="sendCheck('${key}', ${Number(fieldId)}, '${escapeHtml(diseaseId)}')">Mark as checked</button>
      <button class="btn btn-secondary" onclick="document.getElementById('ck-${key}').innerHTML = ''">Cancel</button>
    </div>`;
  document.getElementById('ck-note-' + key).focus();
}

async function sendCheck(key, fieldId, diseaseId) {
  const data = await submitJSON(`/fields/${fieldId}/outbreaks/${encodeURIComponent(diseaseId)}/check`,
    { note: document.getElementById('ck-note-' + key).value }, 'ck-err-' + key);
  if (data) { notice('Marked as checked. It comes back if someone shares a newer case.'); loadAlerts(); }
}

async function undoCheck(key, fieldId, diseaseId) {
  const { res, data } = await api(`/fields/${fieldId}/outbreaks/${encodeURIComponent(diseaseId)}/check`, { method: 'DELETE' });
  if (!res.ok) { notice(data.message || 'Could not undo that.', true); return; }
  loadAlerts();
}

function setAlertBadge(n) {
  const b = document.getElementById('nav-alert-badge');
  b.textContent = n > 9 ? '9+' : String(n);
  b.classList.toggle('active', n > 0);
}

let lastOpenCount = 0, lastUnread = 0;

async function refreshAlertBadge() {
  try {
    const [a, nf] = await Promise.all([getJSON('/alerts'), getJSON('/notifications')]);
    lastOpenCount = a.open_count; lastUnread = nf.unread;
    setAlertBadge(lastOpenCount + lastUnread);
  } catch (err) { /* the badge is non-essential */ }
}

async function loadNotifications() {
  const el = document.getElementById('notif-list');
  let d;
  try { d = await getJSON('/notifications'); } catch (err) { el.innerHTML = emptyState(err.message); return; }
  lastUnread = d.unread;
  setAlertBadge(lastOpenCount + lastUnread);
  setCount('n-updates', d.unread);
  document.getElementById('notif-all').hidden = !d.unread;
  el.innerHTML = d.items.length ? d.items.slice(0, 15).map(n => `
    <div class="notif ${n.read ? '' : 'unread'}">
      <span class="nf-dot" aria-hidden="true"></span>
      <div style="flex:1"><div class="nf-text">${escapeHtml(n.text)}</div>
        <div class="nf-time">${timeAgo(n.created_at)}${n.read ? '' : ' · new'}</div>
        ${n.scan_id ? `<button class="btn-text" style="padding-left:0" onclick="openNotification(${Number(n.id)}, ${Number(n.scan_id)})">Open</button>` : ''}</div>
    </div>`).join('') : emptyState('Nothing new. You hear here when someone notes on your scan, replies to you, or shares a disease near your field.');
}

async function openNotification(id, scanId) {
  await api('/notifications/read', { method: 'POST', json: { ids: [id] } });
  openScan(scanId);
}

async function markAllRead() {
  await api('/notifications/read', { method: 'POST', json: { all: true } });
  loadNotifications();
}

function foundIt(fieldId) {
  rememberField(String(fieldId));
  renderFieldSelect();
  showView('detect');
  notice('Scan a leaf from that field. If it finds the same disease, the alert is marked as found.');
}
