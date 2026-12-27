import type { Ball } from "./types";

const PREF_KEY = "krikbuzz_wicket_alerts_enabled";

export function isNotificationSupported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

export function getWicketAlertPreference(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(PREF_KEY) === "true";
  } catch {
    return false;
  }
}

export function setWicketAlertPreference(enabled: boolean): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(PREF_KEY, enabled ? "true" : "false");
  } catch {
    // Ignore storage errors
  }
}

export async function requestWicketAlertPermission(): Promise<
  NotificationPermission | "unsupported"
> {
  if (!isNotificationSupported()) return "unsupported";
  if (Notification.permission === "granted") return "granted";
  if (Notification.permission === "denied") return "denied";
  try {
    return await Notification.requestPermission();
  } catch {
    return "denied";
  }
}

export async function triggerWicketNotification(ball: Ball): Promise<void> {
  if (!isNotificationSupported() || Notification.permission !== "granted") {
    return;
  }

  const title = `WICKET! ${ball.batter} is OUT`;
  const wicketInfo = ball.wicket_type ? ` (${ball.wicket_type})` : "";
  const body = `${ball.over_num}.${ball.ball_in_over} — ${ball.bowler} strikes${wicketInfo}. ${ball.commentary ?? ""}`.trim();

  try {
    if ("serviceWorker" in navigator) {
      const reg = await navigator.serviceWorker.getRegistration();
      if (reg && "showNotification" in reg) {
        await reg.showNotification(title, {
          body,
          icon: "/icons/icon-192.png",
          badge: "/icons/icon-192.png",
          tag: `wicket-${ball.match_id}-${ball.seq}`,
        });
        return;
      }
    }
    new Notification(title, {
      body,
      icon: "/icons/icon-192.png",
      tag: `wicket-${ball.match_id}-${ball.seq}`,
    });
  } catch {
    // Gracefully ignore notification dispatch errors
  }
}
