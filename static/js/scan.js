// PhytoScan · scan.js
// One saved scan, in tabs, and following up a serious result.

// ── Follow-up on your own alerts ──────────────────
const FOLLOW = { open: 'Needs attention', watching: 'Treated, watching', solved: 'Solved' };

function renderFollowUp(scanId, al) {
  const el = document.getElementById('sd-followup');
  if (!el) return;
  const since = al.status_at ? ` since ${escapeHtml(localTime(al.status_at))}` : '';
  const btn = (st, label, primary) =>
    `<button class="btn ${primary ? 'btn-primary' : 'btn-secondary'}" onclick="setFollowUp(${Number(scanId)}, '${st}')">${label}</button>`;
  const buttons = al.status === 'open' ? btn('solved', 'Solved', true) + btn('watching', 'Treated, watching', false)
    : al.status === 'watching' ? btn('solved', 'Solved', true) + btn('open', 'Reopen', false)
    : btn('open', 'Reopen', false);
  el.innerHTML = `
    <h3 class="section-title">Follow-up</h3>
    <div class="panel">
      <div class="cond-head"><strong>${FOLLOW[al.status]}${since}</strong>
        ${al.status === 'open' ? '<span class="chip hot">Open</span>' : ''}</div>
      ${al.status === 'solved' && al.note ? `<p class="cond-data" style="margin-top:0.35rem">${escapeHtml(al.note)}</p>` : ''}
      ${al.status !== 'solved' ? `<label class="field" style="margin-top:0.75rem"><span>What did you do?
          <small style="display:inline">(optional, only you see this)</small></span>
        <textarea class="input" id="fu-note" maxlength="500" placeholder="Drained the field and removed infected stubble">${escapeHtml(al.note || '')}</textarea></label>` : ''}
      <p class="form-error" id="fu-err" role="alert" hidden></p>
      <div class="btn-row ${al.status === 'solved' ? '' : 'two'}">${buttons}</div>
    </div>`;
}

async function setFollowUp(scanId, status) {
  const noteEl = document.getElementById('fu-note');
  const payload = { status };
  if (noteEl && status !== 'open') payload.note = noteEl.value;
  const data = await submitJSON(`/scans/${scanId}/follow-up`, payload, 'fu-err');
  if (!data) return;
  renderFollowUp(scanId, data.alert);
  notice({ open: 'Reopened.', watching: 'Marked as treated. It stays in Alerts while you watch it.',
           solved: 'Marked as solved.' }[status]);
  refreshAlertBadge();
}

let sdScan = null;           // { id, name } of the scan on screen

async function openScan(id, push = true) {
  if (!currentUser) { showAuth('signin'); return; }
  if (!fieldsLoaded) await loadFields();
  setActiveView('scan');
  if (push && location.hash !== '#scan=' + id) history.pushState(null, '', '#scan=' + id);
  const body = document.getElementById('sd-body');
  document.getElementById('sd-title').textContent = 'Loading…';
  document.getElementById('sd-meta').textContent = '';
  body.innerHTML = '';
  let s;
  try { s = await getJSON('/scans/' + id); }
  catch (err) {
    document.getElementById('sd-title').textContent = 'Scan not found';
    body.innerHTML = emptyState(err.message);
    return;
  }
  const d = s.disease;
  sdScan = { id: s.scan_id, name: d.name };
  document.getElementById('sd-title').textContent = sentence(d.name);
  document.getElementById('sd-meta').innerHTML = s.is_mine
    ? `${escapeHtml(localTime(s.scanned_at))} · ${escapeHtml(s.model_label)}`
    : `<span class="who">${avatarHtml(s.author, 22)}Shared by ${authorLine(s.author)}</span> · ${escapeHtml(localTime(s.scanned_at))}`;
  const img = (url, alt) => url
    ? `<div class="explain-img-wrap"><img src="${url}" alt="${alt}" loading="lazy" /></div>`
    : emptyState('Not stored for this scan.');
  const top3 = (d.top3 || []).map(t => `
    <div class="top3-row"><span class="top3-name">${escapeHtml(prettyName(t.disease_id))}</span>
      <div class="top3-track"><div class="top3-fill" style="width:${Number(t.confidence)}%"></div></div>
      <span class="top3-pct">${t.confidence}%</span></div>`).join('');
  const loc = s.latitude != null
    ? (s.is_mine ? `${s.latitude.toFixed(4)}, ${s.longitude.toFixed(4)}` : `${s.latitude.toFixed(2)}, ${s.longitude.toFixed(2)}`)
    : 'Not tagged';
  const top = s.is_mine
    ? `<div class="panel share-row">${shareToggleHtml(s.scan_id, s.visibility, s.hidden, s.hidden_reason)}</div>`
    : (s.hidden ? '<p class="hidden-note" style="margin-bottom:1rem">Hidden from the community after reports.</p>' : '');
  body.innerHTML = `
    <div class="tabs sticky" role="tablist" data-tabs="sd" aria-label="Scan sections">
      <button role="tab" data-tab="diag" aria-selected="true">Diagnosis</button>
      <button role="tab" data-tab="todo" aria-selected="false">What to do</button>
      <button role="tab" data-tab="wx" aria-selected="false">Weather</button>
      <button role="tab" data-tab="notes" aria-selected="false">Notes <span class="n" id="n-notes"></span></button>
      <button role="tab" data-tab="info" aria-selected="false">Details</button>
    </div>
    <div data-pane="sd:diag">
    ${top}
    <div id="diagnosis-card" style="margin-bottom:1rem">
      <div class="diagnosis-header">
        <div>
          <span class="severity-badge" style="${sevStyle(d.severity)}">${d.severity === 'None' ? 'Healthy' : escapeHtml(d.severity) + ' risk'}</span>
          <div class="diagnosis-name">${escapeHtml(sentence(d.name))}</div>
          <div class="diagnosis-pathogen">${d.pathogen && d.pathogen !== 'None' ? escapeHtml(d.pathogen) : ''}</div>
        </div>
        <div class="confidence-strip"><div class="confidence-num">${d.confidence}%</div><div class="confidence-label">Confidence</div></div>
      </div>
      <div class="diagnosis-body">
        ${d.symptoms ? `<div><div class="sub-label">Symptoms</div><div class="symptoms-box">${escapeHtml(d.symptoms)}</div></div>` : ''}
        <div><div class="meter-label"><span>Estimated affected area</span><span>${d.affected_area_pct}%</span></div>
          <div class="meter-track"><div class="meter-fill" style="width:${Number(d.affected_area_pct)}%"></div></div></div>
        ${top3 ? `<div><div class="sub-label">Top 3 predictions</div><div class="top3-list">${top3}</div></div>` : ''}
      </div>
    </div>
    <h3 class="section-title">${s.is_mine ? 'Your photo' : 'Photo'} and where the model looked</h3>
    <div class="panel"><div class="explain-grid">
      <div><div class="explain-img-label">${s.is_mine ? 'Your photo' : 'Photo'}</div>${img(s.photo_url, 'Leaf photo')}</div>
      <div><div class="explain-img-label">Grad-CAM heatmap</div>${img(s.heatmap_url, 'Grad-CAM heatmap over the leaf')}</div>
    </div></div>
    </div>
    <div data-pane="sd:todo" hidden>
      ${s.is_mine && isUrgent(d) ? '<div id="sd-followup"></div>' : ''}
      <div id="sd-advice"></div>
    </div>
    <div data-pane="sd:wx" hidden><div id="sd-advice-risk"></div></div>
    <div data-pane="sd:notes" hidden><div class="panel" id="sd-notes"><p class="form-note" style="margin:0">Loading notes…</p></div></div>
    <div data-pane="sd:info" hidden>
    <div class="panel">
      <h3 class="panel-title">Details</h3>
      <div class="kv-list">
        ${kvRow('Scanned', localTime(s.scanned_at))}
        ${kvRow('Model', s.model_label)}
        ${kvRow('Rice similarity', s.ood ? s.ood.rice_score + '/100' : 'n/a')}
        ${kvRow(s.is_mine ? 'Location' : 'Location (about 1 km)', loc)}
        ${s.is_mine && myFields.length ? `<div class="kv-row"><label class="kv-k" for="sd-field">Field</label>
          <span class="select-wrap" style="min-width:9rem"><select id="sd-field" onchange="linkField(${Number(s.scan_id)}, this.value)">
            <option value="">No field</option>
            ${myFields.map(f => `<option value="${Number(f.id)}" ${s.field && s.field.id === f.id ? 'selected' : ''}>${escapeHtml(f.name)}</option>`).join('')}
          </select></span></div>` : ''}
      </div>
    </div>
    </div>
    <div class="btn-row two result-actions">
      <button class="btn btn-primary" onclick="showView('detect')"><i class="ph-bold ph-scan" aria-hidden="true"></i>Scan a leaf</button>
      ${s.is_mine
        ? `<button class="btn btn-secondary" style="color:var(--red-text)" onclick="deleteScan(${Number(s.scan_id)})">
             <i class="ph-bold ph-trash" aria-hidden="true"></i>Delete this scan</button>`
        : `<button class="btn btn-secondary" onclick="showReportForm(${Number(s.scan_id)})">
             <i class="ph-bold ph-flag" aria-hidden="true"></i>Report this scan</button>`}
    </div>
    ${s.is_mine ? '' : `<div class="btn-row-inline" style="justify-content:center">
      <button class="btn-text" onclick='blockScanAuthor(${Number(s.scan_id)}, ${JSON.stringify(s.author.display_name).replace(/'/g, "&#39;")})'>Block ${escapeHtml(s.author.display_name)}</button></div>`}
    <div id="report-area" style="margin-top:1rem"></div>`;
  openTab('sd', 'diag');
  loadNotes(s.scan_id, s.is_mine);
  renderAdvice('sd-advice', s.scan_id, d.name);
  if (s.is_mine && s.alert && isUrgent(d)) renderFollowUp(s.scan_id, s.alert);
}

async function deleteScan(id) {
  if (!confirm('Delete this scan and its photo? This cannot be undone.')) return;
  const { res, data } = await api('/scans/' + id, { method: 'DELETE' });
  if (!res.ok) { notice(data.message || 'Could not delete it.', true); return; }
  notice('Scan deleted.');
  refreshAlertBadge();
  showView('home');
}

// ── File handling ──────────────────────────────────
