// PhytoScan · security.js
// Profile security: password, two-step sign-in, people you blocked, deleting the account.

async function renderBlocks() {
  let data;
  try { data = await getJSON('/account/blocks'); } catch (err) { return; }
  document.getElementById('blocks-wrap').hidden = !data.blocks.length;
  document.getElementById('blocks-panel').innerHTML = data.blocks.map(b => `
    <div class="kv-row"><span class="kv-k" style="color:var(--ink)">${escapeHtml(b.display_name)}</span>
      <button class="btn-text" onclick="unblock(${Number(b.id)})">Unblock</button></div>`).join('');
}

async function unblock(id) {
  const { res } = await api('/account/blocks/' + id, { method: 'DELETE' });
  if (res.ok) { notice('Unblocked.'); renderBlocks(); }
}

function renderSecurity() {
  const u = currentUser;
  const mfa = u.mfa_enabled
    ? `<p><span class="role-badge"><i class="ph-bold ph-shield-check" aria-hidden="true"></i>Two-step sign-in is on</span></p>
       <form class="sub-panel" onsubmit="event.preventDefault()">
         <label class="field"><span>Your password</span>
           <input class="input" type="password" id="mfa-pw" autocomplete="current-password" /></label>
         <div class="btn-row two">
           <button class="btn btn-secondary" onclick="newRecoveryCodes()">New recovery codes</button>
           <button class="btn btn-secondary" onclick="disableMfa()" style="color:var(--red-text)">Turn off two-step sign-in</button>
         </div>
         <p class="form-error" id="mfa-err" role="alert" hidden></p>
       </form>`
    : `<p class="form-note" style="margin-top:0">Add a code from Google Authenticator, Microsoft Authenticator or a similar app each time you sign in. It keeps your account safe even if your password leaks.</p>
       <div class="btn-row"><button class="btn btn-secondary" onclick="startMfaSetup()">
         <i class="ph-bold ph-lock-key" aria-hidden="true"></i>Set up two-step sign-in</button></div>`;
  document.getElementById('security-panel').innerHTML = `
    <div id="mfa-area">${mfa}</div>
    <form class="sub-panel" onsubmit="event.preventDefault(); changePassword()">
      <label class="field"><span>Current password</span>
        <input class="input" type="password" id="pw-current" autocomplete="current-password" required /></label>
      <label class="field"><span>New password</span>
        <input class="input" type="password" id="pw-new" autocomplete="new-password" minlength="10" required />
        <small>At least 10 characters.</small></label>
      <button class="btn btn-secondary" type="submit">Change password</button>
      <p class="form-error" id="pw-err" role="alert" hidden></p>
    </form>`;
}

async function changePassword() {
  const data = await submitJSON('/account/password', {
    current_password: document.getElementById('pw-current').value,
    new_password: document.getElementById('pw-new').value }, 'pw-err');
  if (data) { renderSecurity(); notice('Password changed.'); }
}

async function startMfaSetup() {
  const { res, data } = await api('/account/mfa/setup', { method: 'POST' });
  if (!res.ok) { notice(data.message || 'Could not start the setup.', true); return; }
  document.getElementById('mfa-area').innerHTML = `
    <p class="form-note" style="margin-top:0">1. Scan this code with your authenticator app.</p>
    <img class="qr" src="${data.qr_svg}" alt="QR code for your authenticator app" />
    <p class="secret">Can't scan it? Enter this key: ${escapeHtml(data.secret)}</p>
    <form onsubmit="event.preventDefault(); confirmMfa()" style="margin-top:1rem">
      <label class="field"><span>2. Enter the 6-digit code it shows</span>
        <input class="input code" id="mfa-code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" required /></label>
      <div class="btn-row two">
        <button class="btn btn-primary" type="submit">Turn on</button>
        <button class="btn btn-secondary" type="button" onclick="renderSecurity()">Cancel</button>
      </div>
      <p class="form-error" id="mfa-err" role="alert" hidden></p>
    </form>`;
  document.getElementById('mfa-code').focus();
}

async function confirmMfa() {
  const data = await submitJSON('/account/mfa/enable', { code: document.getElementById('mfa-code').value }, 'mfa-err');
  if (data) { currentUser = data.user; showRecoveryCodes(data.recovery_codes, true); }
}

function showRecoveryCodes(codes, justEnabled) {
  document.getElementById('mfa-area').innerHTML = `
    <p class="form-ok" style="margin-top:0">${justEnabled ? 'Two-step sign-in is on.' : 'New recovery codes made; the old ones no longer work.'}</p>
    <p class="form-note">Save these recovery codes somewhere safe. Each works once, if you lose your phone. They won't be shown again.</p>
    <div class="codes">${codes.map(c => `<span>${escapeHtml(c)}</span>`).join('')}</div>
    <div class="btn-row"><button class="btn btn-secondary" onclick="renderSecurity()">I saved them</button></div>`;
}

async function newRecoveryCodes() {
  const data = await submitJSON('/account/mfa/recovery-codes', { password: document.getElementById('mfa-pw').value }, 'mfa-err');
  if (data) showRecoveryCodes(data.recovery_codes, false);
}

async function disableMfa() {
  const data = await submitJSON('/account/mfa/disable', { password: document.getElementById('mfa-pw').value }, 'mfa-err');
  if (data) { currentUser = data.user; renderSecurity(); notice('Two-step sign-in is off.'); }
}

function showDeleteAccount() {
  document.getElementById('delete-account-area').innerHTML = `
    <form class="sub-panel" onsubmit="event.preventDefault(); deleteAccount()">
      <p class="form-note" style="margin-top:0">This deletes your account, every scan, photo and heatmap. It cannot be undone. Download your data first if you want a copy.</p>
      <label class="field"><span>Your password</span>
        <input class="input" type="password" id="del-pw" autocomplete="current-password" required /></label>
      <button class="btn btn-secondary" type="submit" style="color:var(--red-text)">
        <i class="ph-bold ph-trash" aria-hidden="true"></i>Delete everything</button>
      <p class="form-error" id="del-err" role="alert" hidden></p>
    </form>`;
  document.getElementById('del-pw').focus();
}

async function deleteAccount() {
  const data = await submitJSON('/account/delete', { password: document.getElementById('del-pw').value }, 'del-err');
  if (data) { await refreshCsrf(); signedOut(); notice('Your account and all its data are deleted.'); }
}
