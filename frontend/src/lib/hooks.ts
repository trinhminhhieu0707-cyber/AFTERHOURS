"use client";

import { useEffect, useRef } from "react";

function createUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/**
 * Generates an Idempotency-Key UUID when a form opens, keeps the SAME key across
 * network retries of identical content, and rotates to a fresh UUID whenever
 * the form content signature changes.
 */
export function useIdempotencyKey(signature: string): {
  key: string;
  rotate: () => string;
} {
  const sigRef = useRef<string>(signature);
  const keyRef = useRef<string>(createUuid());

  if (sigRef.current !== signature) {
    sigRef.current = signature;
    keyRef.current = createUuid();
  }

  const rotate = () => {
    keyRef.current = createUuid();
    return keyRef.current;
  };

  return { key: keyRef.current, rotate };
}

/**
 * Polls `callback` every `intervalMs` ONLY while the browser tab is visible.
 * Pauses automatically when `document.visibilityState !== "visible"` and runs an
 * immediate refresh when the tab becomes visible again.
 */
export function useVisibilityPolling(
  callback: () => void | Promise<void>,
  intervalMs: number,
  enabled = true
): void {
  const cbRef = useRef(callback);
  cbRef.current = callback;

  useEffect(() => {
    if (!enabled) return;

    let timer: ReturnType<typeof setInterval> | null = null;

    const start = () => {
      if (timer !== null) return;
      timer = setInterval(() => {
        if (typeof document === "undefined" || document.visibilityState === "visible") {
          void cbRef.current();
        }
      }, intervalMs);
    };

    const stop = () => {
      if (timer !== null) {
        clearInterval(timer);
        timer = null;
      }
    };

    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void cbRef.current();
        start();
      } else {
        stop();
      }
    };

    if (typeof document === "undefined" || document.visibilityState === "visible") {
      start();
    }

    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [intervalMs, enabled]);
}

