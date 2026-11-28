// PhytoScan · sharing.js
// The share switch on a scan.

// ── Sharing ────────────────────────────────────────
function shareToggleHtml(scanId, visibility, hidden, hiddenReason) {
  const on = visibility === 'public';
  return `
    <label class="toggle-row" for="share-${scanId}">
      <span class="tr-text">
        <strong>Share with the community</strong>
        <em>${on ? 'Everyone signed in can see this scan, your name and a location rounded to about 1 km.'
                 : 'Only you can see this scan.'}</em>
      </span>
      <input type="checkbox" id="share-${scanId}" ${on ? 'checked' : ''} onchange="setShared(${Number(scanId)}, this)" />
    </label>
    ${hidden ? `<p class="hidden-note">Hidden from the community: ${escapeHtml(hiddenReason || 'by a moderator')}.</p>` : ''}
    <p class="form-error" id="share-err-${scanId}" role="alert" hidden></p>`;
}

async function setShared(scanId, input) {
  const visibility = input.checked ? 'public' : 'private';
  const { res, data } = await api('/scans/' + scanId, { method: 'PATCH', json: { visibility } });
  if (!res.ok) {
    input.checked = !input.checked;
    formError('share-err-' + scanId, data.message || 'Could not change sharing.');
    return;
  }
  formError('share-err-' + scanId, '');
  input.closest('.toggle-row').querySelector('em').textContent = visibility === 'public'
    ? 'Everyone signed in can see this scan, your name and a location rounded to about 1 km.'
    : 'Only you can see this scan.';
  notice(visibility === 'public' ? 'Shared with the community.' : 'Now private.');
}
