// PhytoScan · moderation.js
// Moderators and admins: reported scans and notes, role requests, reporting.

async function removeAvatar(avatarId) {
  if (!confirm('Remove this person\'s profile picture? They will be told.')) return;
  const { res, data } = await api('/moderation/avatars/' + avatarId, { method: 'POST' });
  notice(res.ok ? 'Picture removed.' : (data.message || 'Could not remove it.'), !res.ok);
  if (res.ok) renderModeration();
}

async function renderAdmin() {
  const wrap = document.getElementById('admin-panel-wrap');
  wrap.hidden = !currentUser.is_admin;
  if (!currentUser.is_admin) return;
  const el = document.getElementById('admin-panel');
  try {
    const data = await getJSON('/admin/role-requests');
    el.innerHTML = data.requests.length ? data.requests.map(r => `
      <div class="request-row">
        <strong>${escapeHtml(r.display_name)}</strong> asks to be <strong>${escapeHtml(r.requested_role_label)}</strong>
        <div class="mr-sub">${escapeHtml(r.email)} · email ${r.email_verified ? 'confirmed' : 'not confirmed'}</div>
        <p>${escapeHtml(r.evidence || 'No details given.')}</p>
        <div class="btn-row-inline">
          <button class="btn-text" onclick="decideRole(${Number(r.user_id)}, 'approve')">Approve</button>
          <button class="btn-text danger" onclick="decideRole(${Number(r.user_id)}, 'reject')">Reject</button>
        </div>
      </div>`).join('') : emptyState('No role requests waiting.');
  } catch (err) {
    el.innerHTML = emptyState('Could not load role requests: ' + err.message);
  }
}

async function decideRole(userId, decision) {
  const { res, data } = await api(`/admin/role-requests/${userId}`, { method: 'POST', json: { decision } });
  notice(res.ok ? (decision === 'approve' ? 'Approved.' : 'Rejected.') : (data.message || 'That did not work.'), !res.ok);
  renderAdmin();
}

let REPORT_REASONS = null;

async function showReportForm(scanId) {
  if (!REPORT_REASONS) REPORT_REASONS = (await getJSON('/report-reasons')).reasons;
  const opts = Object.entries(REPORT_REASONS).map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('');
  document.getElementById('report-area').innerHTML = `
    <form class="panel" onsubmit="event.preventDefault(); sendReport(${Number(scanId)})">
      <h3 class="panel-title">Report this scan</h3>
      <label class="field"><span>What's wrong?</span><div class="select-wrap"><select id="report-reason">${opts}</select></div></label>
      <label class="field"><span>Details (optional)</span><textarea class="input" id="report-details" maxlength="1000"></textarea></label>
      <div class="btn-row two">
        <button class="btn btn-primary" type="submit">Send report</button>
        <button class="btn btn-secondary" type="button" onclick="document.getElementById('report-area').innerHTML=''">Cancel</button>
      </div>
      <p class="form-error" id="report-err" role="alert" hidden></p>
    </form>`;
}

async function sendReport(scanId) {
  const data = await submitJSON(`/scans/${scanId}/report`, {
    reason: document.getElementById('report-reason').value,
    details: document.getElementById('report-details').value }, 'report-err');
  if (data) {
    document.getElementById('report-area').innerHTML =
      `<p class="form-ok">${data.already_reported ? 'You already reported this scan.' : 'Thanks. A moderator will look at it.'}</p>`;
  }
}

async function renderModeration() {
  const staff = currentUser.is_admin || currentUser.is_moderator;
  document.getElementById('mod-panel-wrap').hidden = !staff;
  document.getElementById('tab-mod').hidden = !(currentUser.is_moderator || currentUser.is_admin);
  if (!staff) return;
  const el = document.getElementById('mod-panel');
  try {
    const data = await getJSON('/moderation/reports');
    el.innerHTML = data.items.length ? data.items.map(it => it.type === 'note' ? `
      <div class="request-row">
        <div class="note ${it.hidden ? 'is-hidden' : ''}">
          <div class="note-head"><strong>Note by ${authorLine(it.note.author)}</strong>
            <span>on <a href="#scan=${Number(it.scan.scan_id)}">${escapeHtml(sentence(it.scan.disease_name))}</a> · ${it.hidden ? 'hidden' : 'visible'}</span></div>
          <div class="note-body">${escapeHtml(it.note.body)}</div>
        </div>
        <p>${it.reports.map(r => `• ${escapeHtml(r.reason)}${r.details ? ': ' + escapeHtml(r.details) : ''}`).join('\n')}</p>
        <div class="btn-row-inline">
          <button class="btn-text" onclick="moderateNote(${Number(it.note.id)}, 'keep')">Keep it up</button>
          <button class="btn-text danger" onclick="moderateNote(${Number(it.note.id)}, 'hide')">Hide it</button>
        </div>
      </div>` : `
      <div class="request-row">
        <button class="feed-card" onclick="openScan(${Number(it.scan_id)})" style="box-shadow:none">
          ${it.photo_url ? `<img class="thumb" src="${it.photo_url}" alt="" loading="lazy" />` : '<div class="thumb"></div>'}
          <div class="feed-main"><div class="feed-title">${escapeHtml(sentence(it.disease_name))}</div>
            <div class="feed-sub"><span class="who">${avatarHtml(it.author, 22)}${authorLine(it.author)}</span> · ${it.hidden ? 'hidden' : 'visible'}</div></div>
        </button>
        <p>${it.reports.map(r => `• ${escapeHtml(r.reason)}${r.details ? ': ' + escapeHtml(r.details) : ''}`).join('\n')}</p>
        <div class="btn-row-inline">
          <button class="btn-text" onclick="moderate(${Number(it.scan_id)}, 'keep')">Keep it up</button>
          <button class="btn-text danger" onclick="moderate(${Number(it.scan_id)}, 'hide')">Hide it</button>
          ${it.author && it.author.avatar_url ? `<button class="btn-text danger" onclick="removeAvatar('${escapeHtml(it.author.avatar_url.split('/').pop())}')">Remove their profile picture</button>` : ''}
        </div>
      </div>`).join('') : emptyState('No reported scans waiting.');
  } catch (err) {
    el.innerHTML = emptyState('Could not load reports: ' + err.message);
  }
}

async function moderateNote(noteId, action) {
  const { res, data } = await api(`/moderation/notes/${noteId}`, { method: 'POST', json: { action } });
  notice(res.ok ? (action === 'hide' ? 'Note hidden.' : 'Note kept; reports closed.') : (data.message || 'That did not work.'), !res.ok);
  renderModeration();
}

async function moderate(scanId, action) {
  const { res, data } = await api(`/moderation/scans/${scanId}`, { method: 'POST', json: { action } });
  notice(res.ok ? (action === 'hide' ? 'Hidden from the community.' : 'Kept up; reports closed.') : (data.message || 'That did not work.'), !res.ok);
  renderModeration();
}
