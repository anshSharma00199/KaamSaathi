self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('push', (event) => {
  const data = event.data ? event.data.json() : {};
  const title = data.title || 'KaamSaathi Reminder';
  const body = data.body || 'Aaj ka follow-up task check karein.';
  event.waitUntil(
    self.registration.showNotification(title, {
      body,
      tag: data.tag || 'kaamsaathi-reminder',
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil(self.clients.openWindow('/'));
});
