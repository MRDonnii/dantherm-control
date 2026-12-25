/* Dantherm Control Service Worker (PWA + Web Push notifications) */
self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let data = { title: "Dantherm Control", body: "Ny hændelse fra ventilationsanlægget.", url: "/", tag: "dantherm" };
  try {
    if (event.data) {
      const parsed = event.data.json();
      if (parsed && typeof parsed === "object") {
        data = { ...data, ...parsed };
      }
    }
  } catch (_err) {
    try {
      const txt = event.data ? event.data.text() : "";
      if (txt) data.body = txt;
    } catch (_e2) {}
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "Dantherm Control", {
      body: data.body || "",
      icon: "/assets/apple-touch-icon.png?v=2",
      badge: "/assets/apple-touch-icon.png?v=2",
      tag: data.tag || "dantherm",
      data: { url: data.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ("focus" in client) {
          client.navigate(targetUrl).catch(() => {});
          return client.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
