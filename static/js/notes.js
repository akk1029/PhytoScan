// PhytoScan · notes.js
// Notes on a scan: list, replies, helpful marks, edit, delete, report, block.

// ── Notes ──────────────────────────────────────────
let notesScan = null;          // { id, isMine }

function noteHtml(n) {
  const who = n.is_mine ? 'You' : authorLine(n.author);
  const badges = [
    n.visibility === 'private' ? '<span class="pill-private"><i class="ph-bold ph-lock-simple" aria-hidden="true"></i>Only you</span>' : '',
    n.by_scan_owner && !n.is_mine ? '<span class="pill-private">Scan owner</span>' : '',
    n.hidden ? '<span class="pill-private" style="background:var(--amber-tint);color:var(--amber-text)">Hidden by moderation</span>' : '',
  ].join('');
  const helpful = n.can_mark_helpful
    ? `<button class="btn-text ${n.helped_by_me ? 'on' : ''}" aria-pressed="${n.helped_by_me}" onclick="toggleHelpful(${n.id}, ${!n.helped_by_me})">
         <i class="ph-bold ph-thumbs-up" aria-hidden="true"></i> Helpful${n.helpful_count ? ' · ' + n.helpful_count : ''}</button>`
    : (n.helpful_count ? `<span class="form-note" style="margin:0 0.6rem">${n.helpful_count} found this helpful</span>` : '');
  const actions = [
    helpful,
    n.can_reply && !n.parent_id ? `<button class="btn-text" onclick="replyForm(${n.id})">Reply</button>` : '',
    n.can_edit ? `<button class="btn-text" onclick="editNote(${n.id})">Edit</button>` : '',
    n.can_delete ? `<button class="btn-text danger" onclick="deleteNote(${n.id})">Delete</button>` : '',
    n.can_report ? `<button class="btn-text" onclick="reportNoteForm(${n.id})">Report</button>` : '',
    n.can_block ? `<button class="btn-text" onclick="blockNoteAuthor(${n.id})">Block</button>` : '',
  ].join('');
  return `
    <div class="note ${n.visibility === 'private' ? 'private' : ''} ${n.hidden ? 'is-hidden' : ''}" id="note-${n.id}">
      <div class="note-head"><span class="who">${avatarHtml(n.is_mine ? currentUser : n.author, 24)}<strong>${who}</strong></span>${badges}
        <span>${timeAgo(n.created_at)}${n.edited_at ? ' · edited' : ''}</span></div>
      <div class="note-body" id="note-body-${n.id}">${escapeHtml(n.body)}</div>
      ${actions ? `<div class="note-actions">${actions}</div>` : ''}
      <div id="note-extra-${n.id}"></div>
      ${(n.replies || []).length ? `<div class="note-replies">${n.replies.map(noteHtml).join('')}</div>` : ''}
    </div>`;
}

function threadNotes(flat) {
  const byId = Object.fromEntries(flat.map(n => [n.id, { ...n, replies: [] }]));
  const top = [];
  flat.forEach(n => {
    const node = byId[n.id];
    if (n.parent_id && byId[n.parent_id]) byId[n.parent_id].replies.push(node); else top.push(node);
  });
  return top;
}

async function toggleHelpful(id, on) {
  const { res, data } = await api(`/notes/${id}/helpful`, { method: on ? 'POST' : 'DELETE' });
  if (!res.ok) { notice(data.message || 'That did not work.', true); return; }
  loadNotes(notesScan.id, notesScan.isMine);
}

function replyForm(id) {
  document.getElementById('note-extra-' + id).innerHTML = `
    <form onsubmit="event.preventDefault(); sendReply(${id})" style="margin-top:0.6rem">
      <textarea class="input" id="reply-${id}" maxlength="2000" placeholder="Your reply is public and shows your name"></textarea>
      <div class="btn-row-inline"><button class="btn-text" type="submit">Reply</button>
        <button class="btn-text" type="button" onclick="document.getElementById('note-extra-${id}').innerHTML=''">Cancel</button></div>
      <p class="form-error" id="reply-err-${id}" role="alert" hidden></p>
    </form>`;
  document.getElementById('reply-' + id).focus();
}

async function sendReply(id) {
  const data = await submitJSON(`/scans/${notesScan.id}/notes`,
    { body: document.getElementById('reply-' + id).value, parent_id: id, visibility: 'public' }, 'reply-err-' + id);
  if (data) loadNotes(notesScan.id, notesScan.isMine);
}

async function blockNoteAuthor(id) {
  const n = window._notes[id];
  if (!confirm(`Block ${n.author.display_name}? You won't see their scans, notes or alerts, and they can't write notes on your scans. You can undo this in Profile.`)) return;
  const { res, data } = await api(`/notes/${id}/block-author`, { method: 'POST' });
  notice(res.ok ? data.message : (data.message || 'Could not block.'), !res.ok);
  if (res.ok) loadNotes(notesScan.id, notesScan.isMine);
}

async function blockScanAuthor(scanId, name) {
  if (!confirm(`Block ${name}? You won't see their scans, notes or alerts, and they can't write notes on your scans. You can undo this in Profile.`)) return;
  const { res, data } = await api(`/scans/${scanId}/block-author`, { method: 'POST' });
  notice(res.ok ? data.message : (data.message || 'Could not block.'), !res.ok);
  if (res.ok) showView('home');
}

async function loadNotes(scanId, isMine) {
  notesScan = { id: scanId, isMine };
  const el = document.getElementById('sd-notes');
  if (!el) return;
  let data;
  try { data = await getJSON(`/scans/${scanId}/notes`); }
  catch (err) { el.innerHTML = emptyState('Could not load notes: ' + err.message); return; }
  window._notes = Object.fromEntries(data.notes.map(n => [n.id, n]));
  setCount('n-notes', data.notes.length);
  const list = data.notes.length
    ? `<div class="notes-list">${threadNotes(data.notes).map(noteHtml).join('')}</div>`
    : `<p class="form-note" style="margin:0 0 1rem">${isMine ? 'No notes yet. Keep track of what you did and what happened next.' : 'No notes yet.'}</p>`;
  let composer = '';
  if (data.can_write) {
    const vis = data.can_write_private
      ? `<label class="field"><span>Who can see it</span><div class="select-wrap"><select id="note-vis">
           <option value="private">Only me</option><option value="public">Everyone who can see this scan</option>
         </select></div></label>`
      : '<p class="form-note" style="margin:0 0 0.75rem">Notes on other people\'s scans are public and show your name.</p>';
    composer = `
      <form onsubmit="event.preventDefault(); addNote()">
        <label class="field"><span>Add a note</span>
          <textarea class="input" id="note-body" maxlength="2000" placeholder="${isMine ? 'For example: sprayed copper on Monday, field 3' : 'Share what you know about this, kindly and specifically'}"></textarea></label>
        ${vis}
        <button class="btn btn-secondary" type="submit"><i class="ph-bold ph-chat-circle" aria-hidden="true"></i>Add note</button>
        <p class="form-error" id="note-err" role="alert" hidden></p>
      </form>`;
  } else if (data.needs_confirmed_email) {
    composer = '<p class="form-note">Confirm your email in Profile to add notes on other people\'s scans.</p>';
  }
  el.innerHTML = list + composer;
}

async function addNote() {
  const vis = document.getElementById('note-vis');
  const data = await submitJSON(`/scans/${notesScan.id}/notes`, {
    body: document.getElementById('note-body').value,
    visibility: vis ? vis.value : 'public' }, 'note-err');
  if (data) loadNotes(notesScan.id, notesScan.isMine);
}

function editNote(id) {
  const n = window._notes[id];
  document.getElementById('note-extra-' + id).innerHTML = `
    <form onsubmit="event.preventDefault(); saveNote(${id})" style="margin-top:0.6rem">
      <textarea class="input" id="note-edit-${id}" maxlength="2000">${escapeHtml(n.body)}</textarea>
      <div class="btn-row-inline"><button class="btn-text" type="submit">Save</button>
        <button class="btn-text" type="button" onclick="document.getElementById('note-extra-${id}').innerHTML=''">Cancel</button></div>
      <p class="form-error" id="note-edit-err-${id}" role="alert" hidden></p>
    </form>`;
  document.getElementById('note-edit-' + id).focus();
}

async function saveNote(id) {
  const data = await submitJSON(`/notes/${id}`, { body: document.getElementById('note-edit-' + id).value },
                                'note-edit-err-' + id, 'PATCH');
  if (data) loadNotes(notesScan.id, notesScan.isMine);
}

async function deleteNote(id) {
  if (!confirm('Delete this note?')) return;
  const { res, data } = await api(`/notes/${id}`, { method: 'DELETE' });
  if (!res.ok) { notice(data.message || 'Could not delete it.', true); return; }
  loadNotes(notesScan.id, notesScan.isMine);
}

async function reportNoteForm(id) {
  if (!REPORT_REASONS) REPORT_REASONS = (await getJSON('/report-reasons')).reasons;
  const opts = Object.entries(REPORT_REASONS).filter(([k]) => k !== 'not_rice' && k !== 'wrong_diagnosis')
    .map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join('');
  document.getElementById('note-extra-' + id).innerHTML = `
    <form onsubmit="event.preventDefault(); sendNoteReport(${id})" style="margin-top:0.6rem">
      <div class="select-wrap"><select id="note-report-${id}">${opts}</select></div>
      <div class="btn-row-inline"><button class="btn-text" type="submit">Send report</button>
        <button class="btn-text" type="button" onclick="document.getElementById('note-extra-${id}').innerHTML=''">Cancel</button></div>
      <p class="form-error" id="note-report-err-${id}" role="alert" hidden></p>
    </form>`;
}

async function sendNoteReport(id) {
  const data = await submitJSON(`/notes/${id}/report`, { reason: document.getElementById('note-report-' + id).value },
                                'note-report-err-' + id);
  if (data) document.getElementById('note-extra-' + id).innerHTML =
    `<p class="form-ok">${data.already_reported ? 'You already reported this note.' : 'Thanks. A moderator will look at it.'}</p>`;
}
