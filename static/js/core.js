// PhytoScan · core.js
// Shared by every screen: disease names, requests (CSRF, sign-in), small helpers, tabs, the router.

let selectedFile = null;

// ── Disease id -> display name (shared by every view) ──
const DISEASE_NAMES = {
  bacterial_leaf_blight: 'Bacterial leaf blight',
  brown_spot: 'Brown spot',
  healthy: 'Healthy',
  leaf_blast: 'Leaf blast',
  leaf_scald: 'Leaf scald',
  narrow_brown_spot: 'Narrow brown spot',
  neck_blast: 'Neck blast',
  rice_hispa: 'Rice hispa',
  sheath_blight: 'Sheath blight',
  tungro: 'Tungro',
  unknown: 'Unknown'
};

function prettyName(id) { return DISEASE_NAMES[id] || id; }

// Sentence case for display: 'Bacterial Leaf Blight' -> 'Bacterial leaf blight'.
function sentence(name) { const t = String(name || ''); return t.charAt(0) + t.slice(1).toLowerCase(); }

function escapeHtml(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g, c => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function emptyState(msg) {
  return `<div class="empty-state">${escapeHtml(msg)}</div>`;
}

// ── Requests ───────────────────────────────────────
let CSRF = document.querySelector('meta[name="csrf-token"]').content;

let currentUser = null;

async function refreshCsrf() {
  try { CSRF = (await (await fetch('/auth/csrf', { credentials: 'same-origin' })).json()).csrf_token; }
  catch (err) { /* the next request reports the problem */ }
}

// Every server response is JSON. Change requests carry the CSRF token; an
// expired token is renewed once, and a lost session returns to sign-in.
async function api(url, { method = 'GET', json, body, retry = true } = {}) {
  const headers = {};
  if (method !== 'GET') headers['X-CSRFToken'] = CSRF;
  let payload = body;
  if (json !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(json); }
  const res = await fetch(url, { method, headers, body: payload, credentials: 'same-origin' });
  const data = await res.json().catch(() => ({}));
  if (res.status === 400 && data.error === 'csrf_failed' && retry) {
    await refreshCsrf();
    return api(url, { method, json, body, retry: false });
  }
  if (res.status === 401 && data.error === 'not_signed_in' && !url.startsWith('/auth/')) signedOut();
  return { res, data };
}

async function getJSON(url) {
  const { res, data } = await api(url);
  if (!res.ok) throw new Error(data.message || ('Request failed (' + res.status + ')'));
  return data;
}

function notice(msg, isError) {
  const el = document.createElement('div');
  el.className = 'notice' + (isError ? ' error' : '');
  el.setAttribute('role', 'status');
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

// SQLite stores scanned_at as a UTC "YYYY-MM-DD HH:MM:SS" string.
function timeAgo(ts) {
  if (!ts) return 'unknown time';
  const d = new Date(String(ts).replace(' ', 'T') + 'Z');
  if (isNaN(d)) return String(ts);
  const secs = Math.max(0, (Date.now() - d.getTime()) / 1000);
  if (secs < 60)    return 'just now';
  if (secs < 3600)  return Math.floor(secs / 60) + 'm ago';
  if (secs < 86400) return Math.floor(secs / 3600) + 'h ago';
  return Math.floor(secs / 86400) + 'd ago';
}

function isUrgent(scan) {
  const sev = (scan.severity || '').toLowerCase();
  return sev === 'high' || sev === 'critical';
}

function scanRow(s) {
  const sev = (s.severity || '').toLowerCase();
  const cls = isUrgent(s) ? 'sev-high' : (sev.includes('medium') ? 'sev-medium' : '');
  const pin = (s.latitude != null && s.longitude != null) ? ' · <i class="ph-bold ph-map-pin" aria-label="located"></i>' : '';
  return `
    <button class="mini-row ${cls}" onclick="openScan(${Number(s.scan_id)})">
      <div class="mr-main">
        <div class="mr-name">${escapeHtml(sentence(s.disease_name))}</div>
        <div class="mr-sub">${escapeHtml(s.severity)} · ${timeAgo(s.scanned_at)}${pin}</div>
      </div>
      <div class="mr-val">${s.confidence}%</div>
      <i class="ph-bold ph-caret-right chev" aria-hidden="true"></i>
    </button>`;
}

// ── Sections (tabs) ────────────────────────────────
// A tab bar is <div class="tabs" data-tabs="GROUP"> with buttons data-tab="NAME";
// its panes are [data-pane="GROUP:NAME"]. One pane shows at a time.
function openTab(group, name) {
  const bar = document.querySelector(`.tabs[data-tabs="${group}"]`);
  if (!bar) return;
  const btn = bar.querySelector(`button[data-tab="${name}"]`);
  if (!btn || btn.hidden) name = bar.querySelector('button[data-tab]:not([hidden])').dataset.tab;
  bar.querySelectorAll('button[data-tab]').forEach(b => b.setAttribute('aria-selected', b.dataset.tab === name));
  document.querySelectorAll(`[data-pane^="${group}:"]`).forEach(p => { p.hidden = p.dataset.pane !== `${group}:${name}`; });
  if (group === 'pf' && location.hash.slice(1).split('/')[0] === 'profile') {
    history.replaceState(null, '', '#profile/' + name);
  }
  if (bar.getBoundingClientRect().top < 0) bar.scrollIntoView({ block: 'start' });
}

document.addEventListener('click', e => {
  const btn = e.target.closest('.tabs button[data-tab]');
  if (btn) openTab(btn.closest('.tabs').dataset.tabs, btn.dataset.tab);
});

function setCount(id, n) {
  const el = document.getElementById(id);
  if (el) el.textContent = n ? String(n) : '';
}

// ── View router ────────────────────────────────────
const VIEWS = ['home', 'detect', 'map', 'alerts', 'profile'];       // the five tabs

const ALL_VIEWS = ['auth', 'scan', ...VIEWS];

function setActiveView(name) {
  ALL_VIEWS.forEach(v => document.getElementById('view-' + v).classList.toggle('active', v === name));
  document.querySelectorAll('.nav-item').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.view === name);
  });
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function showView(name) {
  if (!currentUser) { showAuth('signin'); return; }
  if (!VIEWS.includes(name)) name = 'detect';
  setActiveView(name);
  if (location.hash.slice(1) !== name) history.replaceState(null, '', '#' + name);

  if (name === 'home')    homeTab(homeTabName);
  if (name === 'map')     loadMap();
  if (name === 'alerts')  loadAlerts();
  if (name === 'profile') { loadProfile(); loadComparison(); }
}

function showProfile(tab) {
  showView('profile');
  openTab('pf', tab || 'account');
}

// Hash routes: #home … #profile, #scan=ID, #reset=TOKEN
function route(hash) {
  if (hash.startsWith('reset=')) { showAuth('reset', decodeURIComponent(hash.slice(6))); return; }
  if (!currentUser) { showAuth('signin'); return; }
  if (hash.startsWith('scan=')) { openScan(parseInt(hash.slice(5), 10), false); return; }
  if (hash.startsWith('profile/')) { showProfile(hash.slice(8)); return; }
  showView(hash || 'detect');
}

const AV_COLORS = ['#1f7a3d', '#0f5226', '#2e7d6b', '#5a6b2e', '#8a5a1f', '#3d5a80'];

function avatarHtml(a, size = 28) {
  const name = (a && a.display_name) || '?';
  const style = `--av:${Number(size)}px`;
  if (a && a.avatar_url) {
    return `<img class="avatar" style="${style}" src="${escapeHtml(a.avatar_url)}" alt="" loading="lazy" width="${size}" height="${size}" />`;
  }
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase();
  let h = 0; for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `<span class="avatar" style="${style};background:${AV_COLORS[h % AV_COLORS.length]}" aria-hidden="true">${escapeHtml(initials)}</span>`;
}

function authorLine(a) {
  const badge = a && a.verified
    ? ` <span class="verified"><i class="ph-bold ph-seal-check" aria-hidden="true"></i>${escapeHtml(a.role_label)}</span>` : '';
  return `${escapeHtml(a ? a.display_name : 'Someone')}${badge}`;
}

// ── Profile ────────────────────────────────────────
function kvRow(k, v) {
  return `<div class="kv-row"><span class="kv-k">${escapeHtml(k)}</span><span class="kv-v">${escapeHtml(v)}</span></div>`;
}

function formError(id, msg) {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = msg || '';
  el.hidden = !msg;
}

async function submitJSON(url, payload, errId, method = 'POST') {
  formError(errId, '');
  try {
    const { res, data } = await api(url, { method, json: payload });
    if (!res.ok) { formError(errId, data.message || 'That did not work. Please try again.'); return null; }
    return data;
  } catch (err) {
    formError(errId, 'Could not reach the server. Check your connection and try again.');
    return null;
  }
}

function toggleBox(id) { const el = document.getElementById(id); el.hidden = !el.hidden; if (!el.hidden) el.querySelector('input')?.focus(); }

// ── One saved scan ─────────────────────────────────
function sevStyle(sev) {
  const SEV = { Critical: ['#fdeceb', '#b23336'], High: ['#fdeceb', '#b23336'],
                Medium: ['#fbf1df', '#8a5a10'], Low: ['#e8f3ea', '#1b6b34'], None: ['#e8f3ea', '#1b6b34'] };
  const [bg, fg] = SEV[sev] || ((sev || '').toLowerCase().includes('medium') ? SEV.Medium : ['#eef1ef', '#5e6c63']);
  return `background:${bg};color:${fg}`;
}

function localTime(ts) {
  const d = new Date(String(ts).replace(' ', 'T') + 'Z');
  return isNaN(d) ? ts : d.toLocaleString(uiLocale(), { dateStyle: 'medium', timeStyle: 'short' });
}
