(() => {
  const settings = document.getElementById("push-settings");
  const status = document.getElementById("push-status");
  const enable = document.getElementById("push-enable");
  const disable = document.getElementById("push-disable");
  let registration;

  function show(enabled, message) {
    status.textContent = message;
    enable.hidden = enabled;
    disable.hidden = !enabled;
    enable.disabled = false;
    disable.disabled = false;
  }

  async function post(url, values) {
    const form = new FormData();
    form.append("csrf_token", settings.dataset.csrfToken);
    for (const [key, value] of Object.entries(values)) form.append(key, value);
    const response = await fetch(url, { method: "POST", body: form, credentials: "same-origin", redirect: "error" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response;
  }

  function publicKey(value) {
    const raw = atob(value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - value.length % 4) % 4));
    return Uint8Array.from(raw, (character) => character.charCodeAt(0));
  }

  function usesCurrentKey(subscription) {
    const stored = subscription.options.applicationServerKey;
    if (!stored) return false;
    const actual = new Uint8Array(stored);
    const expected = publicKey(settings.dataset.publicKey);
    return actual.length === expected.length && actual.every((value, index) => value === expected[index]);
  }

  async function initialize() {
    if (!window.isSecureContext || !("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      status.textContent = "Az értesítésekhez HTTPS és Web Push-t támogató böngésző szükséges. iPhone-on előbb add az appot a főképernyőhöz.";
      return;
    }
    try {
      registration = await navigator.serviceWorker.register(settings.dataset.workerUrl);
      const subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        if (!usesCurrentKey(subscription)) {
          show(false, "Az értesítési kulcs megváltozott. Kapcsold be újra az értesítéseket.");
          return;
        }
        const response = await post(settings.dataset.statusUrl, { endpoint: subscription.endpoint });
        const result = await response.json();
        if (result.enabled) {
          show(true, "Az értesítések ezen az eszközön be vannak kapcsolva.");
          return;
        }
      }
      show(false, "Kapcsold be az értesítéseket az új tanári üzenetekhez.");
    } catch (error) {
      status.textContent = "Az értesítések beállítását nem sikerült ellenőrizni. Frissítsd az oldalt.";
    }
  }

  enable.addEventListener("click", async () => {
    enable.disabled = true;
    try {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        show(false, "Az értesítési engedély nincs megadva. A böngésző beállításaiban módosíthatod.");
        return;
      }
      let subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        await post(settings.dataset.unsubscribeUrl, { endpoint: subscription.endpoint });
        if (!await subscription.unsubscribe()) throw new Error("Unsubscribe failed");
        subscription = null;
      }
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: publicKey(settings.dataset.publicKey),
        });
      }
      await post(settings.dataset.subscribeUrl, { subscription: JSON.stringify(subscription.toJSON()) });
      show(true, "Az értesítések ezen az eszközön be vannak kapcsolva.");
    } catch (error) {
      show(false, "Nem sikerült bekapcsolni az értesítéseket. Ellenőrizd a jogosultságokat, és próbáld újra.");
    }
  });

  disable.addEventListener("click", async () => {
    disable.disabled = true;
    try {
      const subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        await post(settings.dataset.unsubscribeUrl, { endpoint: subscription.endpoint });
        if (!await subscription.unsubscribe()) throw new Error("Unsubscribe failed");
      }
      show(false, "Az értesítéseket ezen az eszközön kikapcsoltad.");
    } catch (error) {
      show(true, "Nem sikerült teljesen kikapcsolni az értesítéseket. Próbáld újra.");
    }
  });

  initialize();
})();
