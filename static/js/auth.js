// PhytoScan · auth.js
// Signing in, signing up, two-step codes, password reset, and the signed-in shell.

// ── Sign-in screen ─────────────────────────────────
const AUTH_COPY = {
  signin: ['Sign in to PhytoScan', 'Check rice leaves for disease and keep every result, with its photo, in your own history.'],
  signup: ['Create your account', 'Free. Your scans and photos stay private to you.'],
  mfa:    ['Enter your sign-in code', 'Open your authenticator app and type the 6-digit code for PhytoScan.'],
  forgot: ['Reset your password', 'We will email you a link to choose a new one.'],
  reset:  ['Choose a new password', 'At least 10 characters.'],
};

function showAuth(mode = 'signin', token = '') {
  document.body.classList.add('signed-out');
  setActiveView('auth');
  const [title, sub] = AUTH_COPY[mode];
  document.getElementById('auth-title').textContent = title;
  document.getElementById('auth-sub').textContent = sub;
  const card = document.getElementById('auth-card');
  const roleOptions = Object.entries(ROLES).map(([k, v]) => `<option value="${k}">${v}</option>`).join('');
  const forms = {
    signin: `
      <form onsubmit="event.preventDefault(); doSignIn()">
        <label class="field"><span>Email</span><input class="input" type="email" id="au-email" autocomplete="email" required /></label>
        <label class="field"><span>Password</span><input class="input" type="password" id="au-pw" autocomplete="current-password" required /></label>
        <label class="check"><input type="checkbox" id="au-remember" checked /> Keep me signed in on this device</label>
        <button class="btn btn-primary" type="submit">Sign in</button>
        <p class="form-error" id="au-err" role="alert" hidden></p>
      </form>
      ${window.PHYTO.google ? `<div class="auth-or">or</div>
        <a class="btn btn-secondary btn-google" href="/auth/google/start?remember=1"><i class="ph-bold ph-google-logo" aria-hidden="true"></i>Continue with Google</a>` : ''}
      <div class="auth-switch"><button class="btn-text" onclick="showAuth('forgot')">Forgot your password?</button></div>
      <div class="auth-switch">New here? <button class="btn-text" onclick="showAuth('signup')">Create an account</button></div>
      <div class="auth-switch" translate="no"><button class="btn-text" onclick="quickLanguage('en'); syncLangQuick()">English</button> ·
        <button class="btn-text" onclick="quickLanguage('ms'); syncLangQuick()">Bahasa Melayu</button></div>`,
    signup: `
      <form onsubmit="event.preventDefault(); doSignUp()">
        <label class="field"><span>Name</span><input class="input" id="au-name" maxlength="80" autocomplete="name" required /></label>
        <label class="field"><span>Email</span><input class="input" type="email" id="au-email" autocomplete="email" required /></label>
        <label class="field"><span>Password</span><input class="input" type="password" id="au-pw" autocomplete="new-password" minlength="10" required />
          <small>At least 10 characters.</small></label>
        <label class="field"><span>I am a</span>
          <div class="select-wrap"><select id="au-role" onchange="document.getElementById('au-evidence-wrap').hidden = this.value === 'farmer'">${roleOptions}</select></div>
        </label>
        <label class="field" id="au-evidence-wrap" hidden><span>What an admin can check</span>
          <textarea class="input" id="au-evidence" maxlength="2000" placeholder="For example your organisation, job title, or licence number"></textarea>
          <small>You can use the app straight away; the verified badge appears after review.</small></label>
        <button class="btn btn-primary" type="submit">Create account</button>
        <p class="form-error" id="au-err" role="alert" hidden></p>
      </form>
      <div class="auth-switch">Already have an account? <button class="btn-text" onclick="showAuth('signin')">Sign in</button></div>`,
    mfa: `
      <form onsubmit="event.preventDefault(); doMfa()">
        <label class="field"><span>Code</span><input class="input code" id="au-code" inputmode="numeric" autocomplete="one-time-code" maxlength="11" required />
          <small>Lost your phone? Enter one of your recovery codes instead.</small></label>
        <button class="btn btn-primary" type="submit">Verify</button>
        <p class="form-error" id="au-err" role="alert" hidden></p>
      </form>
      <div class="auth-switch"><button class="btn-text" onclick="showAuth('signin')">Start again</button></div>`,
    forgot: `
      <form onsubmit="event.preventDefault(); doForgot()">
        <label class="field"><span>Email</span><input class="input" type="email" id="au-email" autocomplete="email" required /></label>
        <button class="btn btn-primary" type="submit">Send reset link</button>
        <p class="form-error" id="au-err" role="alert" hidden></p>
        <p class="form-ok" id="au-ok" hidden></p>
      </form>
      <div class="auth-switch"><button class="btn-text" onclick="showAuth('signin')">Back to sign in</button></div>`,
    reset: `
      <form onsubmit="event.preventDefault(); doReset()">
        <input type="hidden" id="au-token" value="${escapeHtml(token)}" />
        <label class="field"><span>New password</span><input class="input" type="password" id="au-pw" autocomplete="new-password" minlength="10" required /></label>
        <button class="btn btn-primary" type="submit">Set new password</button>
        <p class="form-error" id="au-err" role="alert" hidden></p>
      </form>`,
  };
  card.innerHTML = forms[mode];
  const first = card.querySelector('input:not([type=hidden])');
  if (first) first.focus();
}

async function doSignIn() {
  const data = await submitJSON('/auth/login', {
    email: document.getElementById('au-email').value,
    password: document.getElementById('au-pw').value,
    remember: document.getElementById('au-remember').checked }, 'au-err');
  if (!data) return;
  if (data.mfa_required) { showAuth('mfa'); return; }
  enterApp(data.user);
}

async function doSignUp() {
  const data = await submitJSON('/auth/signup', {
    display_name: document.getElementById('au-name').value,
    email: document.getElementById('au-email').value,
    password: document.getElementById('au-pw').value,
    role: document.getElementById('au-role').value,
    role_evidence: document.getElementById('au-evidence').value, language: PhytoI18n.current() }, 'au-err');
  if (data) { enterApp(data.user); notice('Account created. Check your email to confirm your address.'); }
}

async function doMfa() {
  const data = await submitJSON('/auth/login/mfa', { code: document.getElementById('au-code').value }, 'au-err');
  if (data) enterApp(data.user);
}

async function doForgot() {
  const data = await submitJSON('/auth/forgot-password', { email: document.getElementById('au-email').value }, 'au-err');
  if (data) { const ok = document.getElementById('au-ok'); ok.textContent = data.message; ok.hidden = false; }
}

async function doReset() {
  const data = await submitJSON('/auth/reset-password', {
    token: document.getElementById('au-token').value,
    password: document.getElementById('au-pw').value }, 'au-err');
  if (data) {
    history.replaceState(null, '', '#');
    showAuth('signin');
    notice('Password changed. Sign in with your new password.');
  }
}

function enterApp(user) {
  currentUser = user;
  // A language picked before signing in becomes the account's; otherwise the account's wins.
  if (PhytoI18n.wasPicked() && PhytoI18n.choice() !== (user.language || 'en')) {
    user.language = PhytoI18n.choice();
    api('/account/preferences', { method: 'PATCH', json: { language: user.language } });
  }
  PhytoI18n.clearPicked();
  PhytoI18n.set(user.language || 'en');
  syncLangQuick();
  document.body.classList.remove('signed-out');
  loadModels();
  loadFields();
  refreshAlertBadge();
  const h = location.hash.slice(1);
  route(h.startsWith('reset=') ? 'detect' : h);
}

function signedOut() {
  currentUser = null;
  clearImage();
  document.getElementById('results-section').classList.remove('visible');
  setAlertBadge(0);
  myFields = []; fieldsLoaded = false;
  renderFieldSelect();
  showAuth('signin');
}

async function signOut() {
  await api('/auth/logout', { method: 'POST' });
  await refreshCsrf();
  signedOut();
}
