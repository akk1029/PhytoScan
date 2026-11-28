// PhytoScan · settings.js
// Profile settings: language, region, email summary, push notifications, sharing default.

// ── Region, language, email summary ──
let countryList = null;

async function renderRegion() {
  const el = document.getElementById('region-panel');
  if (!countryList) {
    try { countryList = await getJSON('/countries'); } catch (err) { el.innerHTML = emptyState(err.message); return; }
  }
  const u = currentUser;
  const opts = countryList.countries.map(c =>
    `<option value="${c.code}" ${u.country === c.code ? 'selected' : ''}>${escapeHtml(c.name)}${c.has_sources ? '' : ' (IRRI advice only for now)'}</option>`).join('');
  const langs = countryList.languages.map(l =>
    `<option value="${l.code}" ${u.language === l.code ? 'selected' : ''}>${escapeHtml(l.name)}${l.whole_interface ? '' : ' (national advice only)'}</option>`).join('');
  el.innerHTML = `
    <label class="field"><span>Language</span><div class="select-wrap"><select id="pref-lang" translate="no" onchange="savePref({ language: this.value })">${langs}</select></div>
      <small>Buttons, labels and national advice are shown in this language. Quotes from IRRI stay in English, as published.</small></label>
    <label class="field"><span>Where you farm</span><div class="select-wrap"><select id="pref-country" onchange="savePref({ country: this.value })">
      <option value="">Not set</option>${opts}</select></div>
      <small>Adds your national agriculture department's advice, such as which products are registered there.</small></label>
    <label class="toggle-row" for="pref-digest">
      <span class="tr-text"><strong>Email me a daily summary</strong>
        <em>New notes, replies, hidden posts and diseases shared near your fields, once a day.${u.email_verified ? '' : ' Confirm your email first.'}</em></span>
      <input type="checkbox" id="pref-digest" ${u.email_digest ? 'checked' : ''} ${u.email_verified ? '' : 'disabled'} onchange="savePref({ email_digest: this.checked })" />
    </label>
    <div id="push-area"></div>
    <p class="form-error" id="pref-err" role="alert" hidden></p>`;
  renderPush();
}

// ── Push notifications on this device ──
async function pushState() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) return { supported: false };
  const reg = await navigator.serviceWorker.getRegistration('/');
  const sub = reg ? await reg.pushManager.getSubscription() : null;
  return { supported: true, sub, permission: Notification.permission };
}

async function renderPush() {
  const el = document.getElementById('push-area');
  if (!el) return;
  let key;
  try { key = await getJSON('/push/key'); } catch (err) { el.innerHTML = ''; return; }
  if (!key.enabled) { el.innerHTML = ''; return; }
  const st = await pushState();
  if (!st.supported) {
    const ios = /iPhone|iPad/.test(navigator.userAgent);
    el.innerHTML = `<p class="form-note">${ios ? 'On iPhone, add PhytoScan to your Home Screen (Share → Add to Home Screen) and open it from there to turn on notifications.' : 'This browser cannot show push notifications.'}</p>`;
    return;
  }
  el.innerHTML = `
    <label class="toggle-row" for="pref-push">
      <span class="tr-text"><strong>Notifications on this device</strong>
        <em>${st.permission === 'denied' ? 'Blocked in this browser\'s settings. Allow notifications for this site to turn them on.'
          : 'A notification on this phone or computer for each new update, even when PhytoScan is closed.'}</em></span>
      <input type="checkbox" id="pref-push" ${st.sub ? 'checked' : ''} ${st.permission === 'denied' ? 'disabled' : ''} onchange="togglePush(this)" />
    </label>
    ${st.sub ? '<div class="btn-row-inline"><button class="btn-text" onclick="testPush()">Send a test notification</button></div>' : ''}`;
}

function urlB64ToBytes(s) {
  const pad = '='.repeat((4 - s.length % 4) % 4);
  const raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from([...raw].map(c => c.charCodeAt(0)));
}

async function togglePush(input) {
  try {
    if (input.checked) {
      if (await Notification.requestPermission() !== 'granted') { input.checked = false; renderPush(); return; }
      const reg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
      await navigator.serviceWorker.ready;
      const { public_key } = await getJSON('/push/key');
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToBytes(public_key) });
      const { res, data } = await api('/push/subscribe', { method: 'POST', json: sub.toJSON() });
      if (!res.ok) { await sub.unsubscribe(); throw new Error(data.message); }
      notice('Notifications are on for this device.');
    } else {
      const st = await pushState();
      if (st.sub) {
        await api('/push/subscribe', { method: 'DELETE', json: { endpoint: st.sub.endpoint } });
        await st.sub.unsubscribe();
      }
      notice('Notifications are off for this device.');
    }
  } catch (err) {
    input.checked = !input.checked;
    notice('Could not change notifications: ' + err.message, true);
  }
  renderPush();
}

async function testPush() {
  const { res, data } = await api('/push/test', { method: 'POST' });
  notice(res.ok && data.delivered ? 'Test sent. It should appear in a moment.' : 'The test did not reach this device.', !(res.ok && data.delivered));
}

function syncLangQuick() {
  const sel = document.getElementById('lang-quick');
  if (sel) sel.value = (currentUser && currentUser.language) || PhytoI18n.choice();
}

async function quickLanguage(code) {
  if (currentUser) {
    const data = await submitJSON('/account/preferences', { language: code }, 'pref-err', 'PATCH');
    if (data) { currentUser = data.user; PhytoI18n.set(code); if (document.getElementById('region-panel')) renderRegion(); }
    syncLangQuick();
  } else {
    PhytoI18n.set(code, true);                       // remembered, and saved to the account at sign-in
  }
}

async function savePref(change) {
  const data = await submitJSON('/account/preferences', change, 'pref-err', 'PATCH');
  if (data) {
    currentUser = data.user; notice('Saved.');
    if (change.language) { PhytoI18n.set(change.language); syncLangQuick(); }
  }
}

function renderSharing() {
  const u = currentUser;
  const on = u.default_visibility === 'public';
  document.getElementById('sharing-panel').innerHTML = `
    <label class="toggle-row" for="pref-share">
      <span class="tr-text">
        <strong>Share my new scans by default</strong>
        <em>You can still change each scan on its page. Shared scans show the photo, diagnosis, your name and a location rounded to about 1 km.</em>
      </span>
      <input type="checkbox" id="pref-share" ${on ? 'checked' : ''} onchange="setDefaultSharing(this)" />
    </label>
    ${u.email_verified ? '' : '<p class="form-note">Confirm your email to share scans.</p>'}
    <p class="form-error" id="pref-share-err" role="alert" hidden></p>`;
}

async function setDefaultSharing(input) {
  const data = await submitJSON('/account/preferences',
    { default_visibility: input.checked ? 'public' : 'private' }, 'pref-share-err', 'PATCH');
  if (!data) { input.checked = !input.checked; return; }
  currentUser = data.user;
  notice(input.checked ? 'New scans will be shared.' : 'New scans will stay private.');
}
