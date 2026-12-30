import { useCallback, useSyncExternalStore } from "react";

export function isExpired(expiresAt?: string) {
  if (expiresAt === undefined) return false;
  const deadline = Date.parse(expiresAt);
  return !Number.isFinite(deadline) || Date.now() >= deadline;
}

// One deadline per visible confirmation. Recheck after a suspended tab wakes,
// and drop the old timer when the ticket, confirmation or decision changes.
export function useExpiry(expiresAt?: string) {
  const subscribe = useCallback(
    (notify: () => void) => {
      if (!expiresAt) return () => {};
      const deadline = Date.parse(expiresAt);
      let timer: number;
      function check() {
        window.clearTimeout(timer);
        const remaining = deadline - Date.now();
        if (remaining > 0)
          timer = window.setTimeout(check, Math.min(remaining, 2_147_483_647));
        notify();
      }
      check();
      window.addEventListener("focus", check);
      document.addEventListener("visibilitychange", check);
      return () => {
        window.clearTimeout(timer);
        window.removeEventListener("focus", check);
        document.removeEventListener("visibilitychange", check);
      };
    },
    [expiresAt],
  );
  return useSyncExternalStore(subscribe, () => isExpired(expiresAt));
}
