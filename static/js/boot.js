// PhytoScan · boot.js
// Start-up: navigation wiring, notices from emailed links, restoring the session.

document.addEventListener('DOMContentLoaded', () => {
  document.getElementById('ood-overlay').addEventListener('click', (e) => {
    if (e.target === e.currentTarget) dismissOOD();
  });

  document.querySelectorAll('.nav-item').forEach(btn => {
    btn.addEventListener('click', () => showView(btn.dataset.view));
  });
  window.addEventListener('hashchange', () => route(location.hash.slice(1)));

  initLocationToggle();
  boot();
});

const NOTICES = {
  'verified': ['Email confirmed. Thank you.', false],
  'verify-expired': ['That confirmation link has expired. Send a new one from your profile.', true],
  'verify-invalid': ['That confirmation link is not valid.', true],
  'email-changed': ['Your new email address is confirmed.', false],
  'email-change-expired': ['That link has expired. Ask for a new one in Profile.', true],
  'email-change-invalid': ['That link is not valid any more.', true],
  'email-change-taken': ['Another account now uses that email address.', true],
  'google-failed': ['Google sign-in did not work. Try again, or use your email and password.', true],
  'google-cancelled': ['Google sign-in was cancelled.', false],
  'mfa-needed': ['Enter the code from your authenticator app to finish signing in.', false],
  'invite-only': ['PhytoScan is invite-only for now. Ask the person who runs it to add your email address.', true],
};

async function boot() {
  syncLangQuick();
  const params = new URLSearchParams(location.search);
  const n = NOTICES[params.get('notice')];
  if (params.has('notice')) history.replaceState(null, '', location.pathname + location.hash);
  try {
    const { res, data } = await api('/auth/me');
    if (res.ok) enterApp(data.user);
    else if (params.get('notice') === 'mfa-needed') showAuth('mfa');
    else route(location.hash.slice(1));
  } catch (err) {
    showAuth('signin');
  }
  if (n) notice(n[0], n[1]);
}
