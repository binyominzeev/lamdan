self.addEventListener("push", (event) => {
  event.waitUntil(self.registration.showNotification("LAMDAN", {
    body: "Új tanári üzeneted érkezett.",
    icon: "/static/icon-192.png",
    badge: "/static/notification-badge.png?v=2",
    data: { url: "/tanulo#uzenetek" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const url = new URL(event.notification.data.url, self.location.origin).href;
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const existing = windows.find((client) => new URL(client.url).origin === self.location.origin);
    if (existing) {
      await existing.navigate(url);
      return existing.focus();
    }
    return self.clients.openWindow(url);
  })());
});
