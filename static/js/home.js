// PhytoScan · home.js
// Home: your scans and the community feed, with search and filters (disease; when: recent days or a custom range).

// ── Home ───────────────────────────────────────────
let homeTabName = 'yours';

let feedCursor = null;

function homeTab(name) {
  homeTabName = name;
  document.getElementById('scan-q').placeholder = name === 'yours'
    ? 'Search by disease, field or note' : 'Search by disease, person or note';
  document.getElementById('tab-yours').setAttribute('aria-selected', name === 'yours');
  document.getElementById('tab-community').setAttribute('aria-selected', name === 'community');
  document.getElementById('home-yours').hidden = name !== 'yours';
  document.getElementById('home-community').hidden = name !== 'community';
  document.getElementById('home-title').textContent = name === 'yours' ? 'Your scans' : 'Community';
  document.getElementById('home-sub').textContent = name === 'yours'
    ? 'Every scan you saved, newest first. Open one to see its photo and advice again.'
    : 'Scans people shared, newest first. Professional roles show a verified badge.';
  loadFilterOptions();
  if (name === 'community') loadFeed(false); else loadYours(false);
}

let searchTimer = null, yoursOffset = 0, filtersLoaded = false;
let scanRange = null;     // the custom date-time range picker, made on first use

function range() {
  scanRange = scanRange || rangePicker({
    from: document.getElementById('scan-from'), to: document.getElementById('scan-to'),
    panel: document.getElementById('scan-picker'), onChange: runSearch });
  return scanRange;
}

// Each search gets a number; a reply that arrives after a newer search started is dropped.
let searchSeq = 0;

function searchSoon() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(runSearch, 300);
}

function runSearch() {
  if (homeTabName === 'community') loadFeed(false); else loadYours(false);
}

function searchParams() {
  const p = new URLSearchParams();
  const q = document.getElementById('scan-q').value.trim();
  const dz = document.getElementById('scan-disease').value;
  const when = document.getElementById('scan-days').value;
  if (q) p.set('q', q);
  if (dz) p.set('disease', dz);
  if (when === 'custom') {
    // The picker gives local minutes; send UTC, with the end covering its whole minute.
    const from = range().value('from'), to = range().value('to');
    if (from) p.set('from', new Date(from).toISOString());
    if (to) p.set('to', new Date(to + ':59.999').toISOString());
  } else if (when) {
    p.set('days', when);
  }
  return p;
}

function searching() { return [...searchParams().keys()].length > 0; }

async function loadFilterOptions() {
  if (filtersLoaded) return;
  try {
    const f = await getJSON('/scan-filters');
    const sel = document.getElementById('scan-disease');
    sel.insertAdjacentHTML('beforeend', f.diseases.map(d =>
      `<option value="${escapeHtml(d.id)}">${escapeHtml(prettyName(d.id))}</option>`).join(''));
    filtersLoaded = true;
  } catch (err) { /* filters are optional */ }
}

function pickWhen() {
  const custom = document.getElementById('scan-days').value === 'custom';
  document.getElementById('scan-range').hidden = !custom;
  if (!custom) range().close();
  runSearch();
}

async function loadYours(more) {
  const list = document.getElementById('home-recent');
  const btn = document.getElementById('yours-more');
  if (!more) yoursOffset = 0;
  const p = searchParams();
  p.set('limit', '20');
  p.set('offset', String(yoursOffset));
  const seq = ++searchSeq;
  try {
    const h = await getJSON('/history?' + p.toString());
    if (seq !== searchSeq) return;
    const rows = h.scans.map(scanRow).join('');
    if (more) list.insertAdjacentHTML('beforeend', rows);
    else list.innerHTML = rows || emptyState(searching()
      ? 'No scans match. Try another word, or clear the filters.'
      : 'No scans yet. Open the Detect tab to run your first one.');
    yoursOffset += h.scans.length;
    btn.hidden = !h.has_more;
    document.getElementById('yours-count').textContent = h.total
      ? (searching() ? `${h.total} matching scan${h.total === 1 ? '' : 's'}` : `${h.total} scan${h.total === 1 ? '' : 's'}`) : '';
  } catch (err) {
    if (seq !== searchSeq) return;
    list.innerHTML = emptyState('Could not load your scans: ' + err.message);
  }
}

function feedCard(c) {
  const thumb = c.photo_url
    ? `<img class="thumb" src="${c.photo_url}" alt="" loading="lazy" />`
    : '<div class="thumb"></div>';
  const sev = c.severity === 'None' ? 'Healthy' : c.severity;
  return `
    <button class="feed-card" onclick="openScan(${Number(c.scan_id)})">
      ${thumb}
      <div class="feed-main">
        <div class="feed-title">${escapeHtml(sentence(c.disease_name))}</div>
        <div class="feed-sub"><span class="pill-sev" style="${sevStyle(c.severity)}">${escapeHtml(sev)}</span>
          <span>${c.confidence}%</span><span>·</span><span>${timeAgo(c.shared_at || c.scanned_at)}</span>
          ${c.notes_count ? `<span>·</span><span class="note-count"><i class="ph-bold ph-chat-circle" aria-hidden="true"></i>${c.notes_count}</span>` : ''}</div>
        <div class="feed-sub"><span class="who">${avatarHtml(c.is_mine ? currentUser : c.author, 22)}${c.is_mine ? 'You' : authorLine(c.author)}</span></div>
      </div>
      <i class="ph-bold ph-caret-right chev" aria-hidden="true"></i>
    </button>`;
}

async function loadFeed(more) {
  const list = document.getElementById('feed-list');
  const btn = document.getElementById('feed-more');
  if (!more) feedCursor = null;
  const seq = ++searchSeq;
  try {
    const p = searchParams();
    p.set('limit', '20');
    if (feedCursor) p.set('before', String(feedCursor));
    const data = await getJSON('/feed?' + p.toString());
    if (seq !== searchSeq) return;
    if (!more) list.innerHTML = '';
    document.getElementById('feed-count').textContent = searching() && !more
      ? (data.items.length ? (data.has_more ? 'Showing the newest matches' : `${data.items.length} matching scan${data.items.length === 1 ? '' : 's'}`) : '') : '';
    if (!more && !data.items.length) {
      list.innerHTML = emptyState(searching() ? 'No shared scans match. Try another word, or clear the filters.'
                                               : 'Nobody has shared a scan yet. Share one of yours from its page.');
    } else {
      list.insertAdjacentHTML('beforeend', data.items.map(feedCard).join(''));
    }
    if (data.items.length) feedCursor = data.items[data.items.length - 1].scan_id;
    btn.hidden = !data.has_more;
  } catch (err) {
    if (seq !== searchSeq) return;
    list.innerHTML = emptyState('Could not load the community feed: ' + err.message);
  }
}
