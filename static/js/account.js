// PhytoScan · account.js
// Profile: account details, picture, email, role.

async function loadProfile() {
  const modelEl = document.getElementById('profile-model');
  const storeEl = document.getElementById('profile-storage');
  try {
    const me = await getJSON('/auth/me');
    currentUser = me.user;
  } catch (err) { /* keep the last known account */ }
  renderAccount(); renderSharing(); renderRole(); renderSecurity(); renderModeration(); renderAdmin();
  renderRegion(); renderBlocks();
  loadFields();
  document.getElementById('delete-account-area').innerHTML = '';

  try {
    const [info, stats] = await Promise.all([getJSON('/model-info'), getJSON('/stats')]);
    const meta = info.metadata || {};
    const ood  = info.ood_config || {};
    modelEl.innerHTML = [
      kvRow('Status',         info.loaded ? 'Trained model loaded' : 'Demo classifier (no weights found)'),
      kvRow('Model',          (info.models || []).find(m => m.is_default)?.label || info.source),
      kvRow('Test accuracy',  meta.test_accuracy_pct != null ? meta.test_accuracy_pct + '%' : 'unknown'),
      kvRow('Classes',        meta.num_classes != null ? meta.num_classes : 'unknown'),
      kvRow('Input size',     meta.img_size ? meta.img_size.join(' x ') : 'unknown'),
      kvRow('Dataset',        meta.dataset || 'unknown'),
      kvRow('Rice check',     info.ood_enabled ? 'On' : 'Off'),
      kvRow('OOD percentile', ood.percentile != null ? 'p' + ood.percentile : 'n/a')
    ].join('');
    storeEl.innerHTML = [
      kvRow('Your scans',        stats.total_scans),
      kvRow('Photos kept',       stats.total_uploads),
      kvRow('Location tagging',  locSharingOn() ? 'On' : 'Off')
    ].join('');
  } catch (err) {
    modelEl.innerHTML = emptyState('Could not load model info: ' + err.message);
    storeEl.innerHTML = '';
  }
}

const ROLES = { farmer: 'Farmer', agronomist: 'Agronomist', extension_officer: 'Extension officer', researcher: 'Researcher' };

function renderAccount() {
  const u = currentUser;
  document.getElementById('profile-title').textContent = u.display_name;
  document.getElementById('profile-sub').textContent = 'Signed in as ' + u.email;
  const verified = u.email_verified
    ? '<span class="role-badge"><i class="ph-bold ph-check" aria-hidden="true"></i>Confirmed</span>'
    : '<span class="role-badge pending">Not confirmed yet</span>';
  document.getElementById('account-panel').innerHTML = `
    <div class="avatar-row">
      ${avatarHtml(u, 72)}
      <div>
        <div class="btn-row-inline" style="margin-top:0">
          <button class="btn-text" onclick="document.getElementById('avatar-file').click()">${u.avatar_url ? 'Change picture' : 'Add a profile picture'}</button>
          ${u.avatar_url ? '<button class="btn-text danger" onclick="deleteAvatar()">Remove</button>' : ''}
        </div>
        <small class="form-note" style="display:block;margin:0">Shown with your shared scans and notes, to signed-in people only.</small>
        <input type="file" id="avatar-file" accept=".jpg,.jpeg,.png,.webp" hidden onchange="uploadAvatar(this)" />
        <p class="form-error" id="avatar-err" role="alert" hidden></p>
      </div>
    </div>
    <form onsubmit="event.preventDefault(); saveName()">
      <label class="field"><span>Name</span>
        <input class="input" id="acc-name" maxlength="80" autocomplete="name" value="${escapeHtml(u.display_name)}" required />
      </label>
      <button class="btn btn-secondary" type="submit">Save name</button>
      <p class="form-error" id="acc-name-err" role="alert" hidden></p>
    </form>
    <div class="sub-panel">
      <div class="kv-row"><span class="kv-k">Email</span><span class="kv-v">${escapeHtml(u.email)}</span></div>
      <div class="btn-row-inline">${verified}
        ${u.email_verified ? '' : '<button class="btn-text" onclick="resendVerification()">Send the confirmation email again</button>'}
      </div>
    </div>
    <div class="btn-row-inline">
      <button class="btn-text" onclick="toggleBox('email-box')">Change email address</button>
      <button class="btn-text" onclick="toggleBox('devices-box')">Sign out other devices</button>
    </div>
    <form class="sub-panel" id="email-box" hidden onsubmit="event.preventDefault(); changeEmail()">
      <label class="field"><span>New email address</span>
        <input class="input" type="email" id="em-new" autocomplete="email" required /></label>
      <label class="field"><span>Your password</span>
        <input class="input" type="password" id="em-pw" autocomplete="current-password" required />
        <small>We send a link to the new address. Nothing changes until you open it.</small></label>
      <button class="btn btn-secondary" type="submit">Send confirmation link</button>
      <p class="form-error" id="em-err" role="alert" hidden></p>
    </form>
    <form class="sub-panel" id="devices-box" hidden onsubmit="event.preventDefault(); signOutOthers()">
      <p class="form-note" style="margin-top:0">Every other phone or computer signed in to your account is signed out. This one stays signed in.</p>
      <label class="field"><span>Your password</span>
        <input class="input" type="password" id="dv-pw" autocomplete="current-password" required /></label>
      <button class="btn btn-secondary" type="submit">Sign out other devices</button>
      <p class="form-error" id="dv-err" role="alert" hidden></p>
    </form>
    <div class="btn-row"><button class="btn btn-secondary" onclick="signOut()">
      <i class="ph-bold ph-sign-out" aria-hidden="true"></i>Sign out</button></div>`;
}

async function uploadAvatar(input) {
  const f = input.files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append('image', f);
  formError('avatar-err', '');
  const { res, data } = await api('/account/avatar', { method: 'POST', body: fd });
  input.value = '';
  if (!res.ok) { formError('avatar-err', data.message || 'Could not use that picture.'); return; }
  currentUser.avatar_url = data.avatar_url;
  renderAccount(); notice('Profile picture saved.');
}

async function deleteAvatar() {
  const { res } = await api('/account/avatar', { method: 'DELETE' });
  if (res.ok) { currentUser.avatar_url = null; renderAccount(); notice('Profile picture removed.'); }
}

async function changeEmail() {
  const data = await submitJSON('/account/email', { email: document.getElementById('em-new').value,
    password: document.getElementById('em-pw').value }, 'em-err');
  if (data) { notice(data.message); document.getElementById('email-box').hidden = true; }
}

async function signOutOthers() {
  const data = await submitJSON('/account/sessions/revoke', { password: document.getElementById('dv-pw').value }, 'dv-err');
  if (data) { notice('Other devices are signed out.'); document.getElementById('devices-box').hidden = true; }
}

async function saveName() {
  const data = await submitJSON('/account/profile', { display_name: document.getElementById('acc-name').value }, 'acc-name-err', 'PATCH');
  if (data) { currentUser = data.user; renderAccount(); notice('Name saved.'); }
}

async function resendVerification() {
  const { res, data } = await api('/auth/resend-verification', { method: 'POST' });
  notice(res.ok ? 'Confirmation email sent. Check your inbox.' : (data.message || 'Could not send it. Try again later.'), !res.ok);
}

function renderRole() {
  const u = currentUser;
  let status = `<span class="role-badge">${escapeHtml(u.role_label)}${u.verified_professional ? ' · verified' : ''}</span>`;
  if (u.role_status === 'pending') status += ` <span class="role-badge pending">${escapeHtml(u.requested_role_label)} · waiting for review</span>`;
  if (u.role_status === 'rejected') status += ` <span class="role-badge rejected">${escapeHtml(u.requested_role_label)} · not approved</span>`;
  const options = Object.entries(ROLES).filter(([k]) => k !== 'farmer')
    .map(([k, v]) => `<option value="${k}">${v}</option>`).join('');
  document.getElementById('role-panel').innerHTML = `
    <div class="btn-row-inline">${status}</div>
    <p class="form-note">Farmers can use everything. Professional roles show a verified badge on your shared posts once an admin checks them, so the community knows whose advice to weigh.</p>
    <form class="sub-panel" onsubmit="event.preventDefault(); requestRole()">
      <label class="field"><span>Ask for a professional role</span>
        <div class="select-wrap"><select id="role-choice">${options}</select></div>
      </label>
      <label class="field"><span>What an admin can check</span>
        <textarea class="input" id="role-evidence" maxlength="2000" placeholder="For example your organisation, job title, or licence number"></textarea>
      </label>
      <button class="btn btn-secondary" type="submit">Send for review</button>
      ${u.role !== 'farmer' || u.role_status === 'pending' ? '<button class="btn-text" type="button" onclick="becomeFarmer()">Switch back to farmer</button>' : ''}
      <p class="form-error" id="role-err" role="alert" hidden></p>
    </form>`;
}

async function requestRole() {
  const data = await submitJSON('/account/role', {
    role: document.getElementById('role-choice').value,
    evidence: document.getElementById('role-evidence').value }, 'role-err');
  if (data) { currentUser = data.user; renderRole(); notice('Sent. An admin will review it.'); }
}

async function becomeFarmer() {
  const data = await submitJSON('/account/role', { role: 'farmer' }, 'role-err');
  if (data) { currentUser = data.user; renderRole(); }
}
