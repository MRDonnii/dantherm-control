import { useEffect, useRef } from "react";
import { knobAngle, KNOB_VALUES } from "../fanCommissioning";
// The same drawing as docs/hcp4-indregulering.da.md (scripts/make_hcp4_guide_svgs.py draws it).
import rearSvg from "../../../docs/images/hcp4-guide/hcp4-rear.svg?raw";

const ORANGE = "#ea580c";
const INK = "#111827";

/**
 * The HCP 4's rear: left switch = extract, right switch = supply, 16 printed numbers each.
 * The arrows point at the chosen numbers; with no choice the arrow is hidden.
 */
export function Hcp4RearIllustration({ extract, supply }: { extract: number | null; supply: number | null }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    for (const [side, value] of [["extract", extract], ["supply", supply]] as const) {
      const knob = root.querySelector(`[data-knob="${side}"]`);
      if (!knob) continue;
      const chosen = value !== null && KNOB_VALUES.includes(value) ? value : null;
      const pointer = knob.querySelector("[data-pointer]");
      const transform = pointer?.getAttribute("transform") ?? "";
      const centre = /rotate\([^ ]+ ([^ ]+ [^ )]+)\)/.exec(transform)?.[1];
      if (pointer && centre) {
        pointer.setAttribute("transform", `rotate(${chosen === null ? 0 : knobAngle(chosen)} ${centre})`);
        pointer.setAttribute("opacity", chosen === null ? "0" : "1");
      }
      for (const entry of knob.querySelectorAll("[data-value]")) {
        const on = Number(entry.getAttribute("data-value")) === chosen;
        entry.querySelector("circle")?.setAttribute("opacity", on ? "1" : "0");
        const label = entry.querySelector("text");
        label?.setAttribute("fill", on ? ORANGE : INK);
        label?.setAttribute("font-weight", on ? "800" : "600");
      }
      const readout = root.querySelector(`[data-readout="${side}"]`);
      if (readout) readout.textContent = chosen === null ? "?" : String(chosen);
    }
  }, [extract, supply]);
  return (
    <div
      ref={ref}
      className="fc-figure"
      role="img"
      aria-label={`Bagsiden af HCP 4. Venstre knap er udsugning${extract !== null ? `, pilen peger på ${extract}` : ""}. Højre knap er indblæsning${supply !== null ? `, pilen peger på ${supply}` : ""}.`}
      dangerouslySetInnerHTML={{ __html: rearSvg }}
    />
  );
}
