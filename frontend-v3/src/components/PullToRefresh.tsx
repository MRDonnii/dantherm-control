import { useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import {
  PTR_THRESHOLD,
  canStartPull,
  classifyGesture,
  pullDistance,
  pullProgress,
  type PtrNode,
} from "../pullToRefresh";

type Phase = "idle" | "pulling" | "refreshing" | "settling";

const MIN_SPIN_MS = 450;
const SETTLE_MS = 220;

/**
 * Træk ned øverst på siden for at hente data med det samme (telefon/hjemmeskærm-app).
 * Lytter kun på berøring, så mus og touchpad på computeren ikke mærker noget.
 */
export function PullToRefresh({ onRefresh }: { onRefresh: () => Promise<unknown> | void }) {
  const [distance, setDistance] = useState(0);
  const [phase, setPhase] = useState<Phase>("idle");
  const refreshRef = useRef(onRefresh);
  refreshRef.current = onRefresh;

  useEffect(() => {
    const g = { mode: "none" as "none" | "undecided" | "pull" | "scroll", x: 0, y: 0, dist: 0, busy: false };
    const timers = new Set<number>();
    const later = (fn: () => void, ms: number) => {
      const id = window.setTimeout(() => {
        timers.delete(id);
        fn();
      }, ms);
      timers.add(id);
    };
    const pageTop = () => Math.max(window.scrollY, document.scrollingElement?.scrollTop ?? 0);
    const settle = () => {
      setPhase("settling");
      setDistance(0);
      later(() => setPhase(p => (p === "settling" ? "idle" : p)), SETTLE_MS);
    };

    const onStart = (e: TouchEvent) => {
      g.mode = "none";
      if (g.busy || e.touches.length !== 1 || pageTop() > 0) return;
      const target = e.target instanceof Element ? e.target : null;
      if (!canStartPull(target as unknown as PtrNode, n => getComputedStyle(n as unknown as Element).overflowY)) return;
      g.x = e.touches[0].clientX;
      g.y = e.touches[0].clientY;
      g.dist = 0;
      g.mode = "undecided";
    };

    const onMove = (e: TouchEvent) => {
      if (g.mode === "none" || g.mode === "scroll") return;
      if (e.touches.length !== 1) {
        g.mode = "none";
        settle();
        return;
      }
      const dx = e.touches[0].clientX - g.x;
      const dy = e.touches[0].clientY - g.y;
      if (g.mode === "undecided") {
        const kind = classifyGesture(dx, dy, pageTop());
        if (kind === "undecided") return;
        if (kind === "scroll") {
          g.mode = "scroll";
          return;
        }
        g.mode = "pull";
      }
      if (e.cancelable) e.preventDefault();
      g.dist = pullDistance(dy);
      setDistance(g.dist);
      setPhase("pulling");
    };

    const onEnd = (e: TouchEvent) => {
      const pulled = g.mode === "pull";
      g.mode = "none";
      if (!pulled) return;
      if (e.type === "touchend" && g.dist >= PTR_THRESHOLD) {
        g.busy = true;
        setPhase("refreshing");
        setDistance(PTR_THRESHOLD * 0.8);
        const started = performance.now();
        Promise.resolve()
          .then(() => refreshRef.current())
          .catch(() => undefined)
          .finally(() => {
            later(() => {
              g.busy = false;
              settle();
            }, Math.max(0, MIN_SPIN_MS - (performance.now() - started)));
          });
      } else {
        settle();
      }
      g.dist = 0;
    };

    window.addEventListener("touchstart", onStart, { passive: true });
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onEnd, { passive: true });
    window.addEventListener("touchcancel", onEnd, { passive: true });
    return () => {
      window.removeEventListener("touchstart", onStart);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onEnd);
      window.removeEventListener("touchcancel", onEnd);
      timers.forEach(id => window.clearTimeout(id));
    };
  }, []);

  if (phase === "idle") return null;
  const progress = pullProgress(distance);
  const ready = phase === "pulling" && progress >= 1;
  const refreshing = phase === "refreshing";
  return (
    <div
      className={`ptr-indicator${phase === "pulling" ? " is-pulling" : ""}${ready ? " is-ready" : ""}${refreshing ? " is-refreshing" : ""}`}
      style={{ transform: `translate(-50%, ${distance - 48}px)`, opacity: refreshing ? 1 : Math.min(1, progress * 1.4) }}
      aria-hidden={!refreshing}
    >
      <span className="ptr-bubble">
        <RefreshCw
          size={18}
          className={refreshing ? "spin" : undefined}
          style={refreshing ? undefined : { transform: `rotate(${Math.round(progress * 270)}deg)` }}
        />
      </span>
      <span className="ptr-label" role="status">
        {refreshing ? "Henter nye tal…" : ready ? "Slip for at opdatere" : "Træk for at opdatere"}
      </span>
    </div>
  );
}
