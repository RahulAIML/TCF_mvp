"use client";

import { useEffect, useState } from "react";

/**
 * True once a loading flag has stayed on for `ms`. The spinner should be replaced by a retry.
 * Live generation normally takes 10-40 s, so this only fires for a request that is genuinely stuck.
 */
export function useSlow(active: boolean, ms = 90000): boolean {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!active) {
      setSlow(false);
      return;
    }
    const timer = window.setTimeout(() => setSlow(true), ms);
    return () => window.clearTimeout(timer);
  }, [active, ms]);
  return slow;
}

export const SLOW_MESSAGE = "The service is temporarily unavailable. Please try again.";

/**
 * Pages that prepare content on mount wait this long first. A visitor who leaves within it (a mis-click, a quick
 * look) costs no AI call; the cleanup of the effect cancels the timer and aborts anything already sent.
 */
export const GENERATE_DEBOUNCE_MS = 2500;
