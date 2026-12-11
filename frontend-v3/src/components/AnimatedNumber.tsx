import { useTweenedNumber } from "../motion";

/** Et tal, der glider blødt til nye værdier. `format` laver teksten (samme som uden animation). */
export function AnimatedNumber({
  value,
  format,
  duration,
}: {
  value: number | null;
  format: (v: number | null) => string;
  duration?: number;
}) {
  const shown = useTweenedNumber(value, duration);
  return <span className="tabular anim-num">{format(shown)}</span>;
}
