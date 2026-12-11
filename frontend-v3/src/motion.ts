// Bevægelse i Studio v3 (1.14.0-beta.33): små, billige animationer.
// Kun transform/opacity i CSS og let SVG. Alt står stille, når brugeren har bedt
// om mindre bevægelse, og når fanen er skjult (spar strøm på telefon og Pi).
import { useEffect, useRef, useState } from "react";

const REDUCED_QUERY = "(prefers-reduced-motion: reduce)";

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia(REDUCED_QUERY).matches;
}

/** Følger et media query (fx smal skærm eller mindre bevægelse). */
export function useMediaQuery(query: string): boolean {
  const get = () => typeof window !== "undefined" && typeof window.matchMedia === "function"
    && window.matchMedia(query).matches;
  const [match, setMatch] = useState(get);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia(query);
    const on = () => setMatch(mq.matches);
    on();
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, [query]);
  return match;
}

export function useReducedMotion(): boolean {
  return useMediaQuery(REDUCED_QUERY);
}

/** Blød kurve: hurtig start, rolig landing. */
export function easeOutCubic(t: number): number {
  const c = Math.max(0, Math.min(1, t));
  return 1 - Math.pow(1 - c, 3);
}

/** Værdien undervejs fra `from` til `to` efter `elapsed` ms af `duration` ms. */
export function tweenAt(from: number, to: number, elapsed: number, duration: number): number {
  if (duration <= 0 || elapsed >= duration) return to;
  return from + (to - from) * easeOutCubic(elapsed / duration);
}

/**
 * Et tal, der glider til sin nye værdi. Første visning og null springer direkte.
 * Står stille (springer) ved mindre bevægelse og i en skjult fane.
 */
export function useTweenedNumber(value: number | null, duration = 650): number | null {
  const [shown, setShown] = useState<number | null>(value);
  const shownRef = useRef<number | null>(value);
  useEffect(() => {
    const from = shownRef.current;
    if (value === null || from === null || from === value || prefersReducedMotion()
        || (typeof document !== "undefined" && document.hidden)) {
      shownRef.current = value;
      setShown(value);
      return;
    }
    let frame = 0;
    const start = performance.now();
    const step = (now: number) => {
      const next = tweenAt(from, value, now - start, duration);
      shownRef.current = next;
      setShown(next);
      if (now - start < duration) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value, duration]);
  return shown;
}

/**
 * Sætter html.is-hidden, når fanen er skjult, og stopper SVG-animationer
 * (animateMotion) imens. CSS-animationerne stoppes af klassen.
 */
export function installMotionPause(): () => void {
  const apply = () => {
    const hidden = document.hidden;
    document.documentElement.classList.toggle("is-hidden", hidden);
    document.querySelectorAll("svg.motion-svg").forEach(el => {
      const svg = el as SVGSVGElement;
      try {
        if (hidden) svg.pauseAnimations();
        else svg.unpauseAnimations();
      } catch {
        /* ældre browser uden SMIL-styring */
      }
    });
  };
  document.addEventListener("visibilitychange", apply);
  apply();
  return () => document.removeEventListener("visibilitychange", apply);
}

/** Blæserens omløbstid i tegningen: følger de målte omdrejninger (ellers procent), set i "slowmotion". */
export function fanSpinDuration(percent: number | null, paused: boolean, rpm: number | null = null): string {
  if (paused) return "0s";
  if (rpm !== null && rpm > 0) {
    // 1500 rpm ≈ 1,6 s pr. omgang; 3000 rpm ≈ 0,8 s. Hurtigere ses ikke som rotation.
    const seconds = Math.max(0.55, Math.min(4, 2400 / rpm));
    return `${seconds.toFixed(2)}s`;
  }
  if (percent === null || percent <= 0) return "0s";
  const clamped = Math.max(15, Math.min(100, percent));
  const seconds = 2.0 - ((clamped - 15) / 85) * 1.4;
  return `${seconds.toFixed(2)}s`;
}
