// PhytoScan service worker: shows push notifications and opens the right page.
// It does not cache anything; the app always loads fresh from the server.
self.addEventListener('push', event => {
  let msg = { title: 'PhytoScan', body: 'You have a new update.', url: '/#alerts' };
  try { msg = { ...msg, ...event.data.json() }; } catch (e) { /* keep the default */ }
  event.waitUntil(self.registration.showNotification(msg.title, {
    body: msg.body,
    icon: '/static/icons/icon-192.png',
    badge: '/static/icons/icon-192.png',
    tag: msg.tag,
    data: { url: msg.url },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || '/', self.location.origin).href;
  event.waitUntil((async () => {
    const wins = await clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const w of wins) {
      if (new URL(w.url).origin === self.location.origin) { await w.focus(); return w.navigate(url); }
    }
    return clients.openWindow(url);
  })());
});
