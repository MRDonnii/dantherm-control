/**
 * Træk-ned-for-at-opdatere (kun berøring). Ren logik uden React, så den kan testes med node --test.
 */

/** Så langt (px) indikatoren skal trækkes, før et slip opdaterer. */
export const PTR_THRESHOLD = 64;
/** Længst indikatoren kan trækkes ned. */
export const PTR_MAX = 110;
/** Fingeren skal flytte sig så meget lodret, før vi tager over fra den normale rulning. */
export const PTR_SLOP = 5;

/** Fingerens vej → indikatorens vej: følger først fingeren halvt, bremser så blødt op mod PTR_MAX. */
export function pullDistance(dy: number): number {
  if (!(dy > 0)) return 0;
  const half = dy * 0.5;
  if (half <= PTR_THRESHOLD) return half;
  const extra = half - PTR_THRESHOLD;
  const room = PTR_MAX - PTR_THRESHOLD;
  return PTR_THRESHOLD + room * (1 - Math.exp(-extra / room));
}

/** 0..1 hvor tæt på at slippe-for-at-opdatere. */
export function pullProgress(distance: number): number {
  return Math.max(0, Math.min(1, distance / PTR_THRESHOLD));
}

/**
 * Hvad et træk er blevet til: "pull" (vores), "scroll" (normal rulning, eller sidelæns) eller "undecided" (for lille endnu).
 * Kun nedad, når siden allerede står helt i toppen, og mest lodret.
 */
export function classifyGesture(dx: number, dy: number, scrollTop: number): "pull" | "scroll" | "undecided" {
  if (scrollTop > 0) return "scroll";
  if (Math.abs(dx) < PTR_SLOP && Math.abs(dy) < PTR_SLOP) return "undecided";
  if (dy <= 0) return "scroll";
  if (Math.abs(dx) > dy) return "scroll";
  return "pull";
}

/** Minimal DOM-form, så testene kan bruge almindelige objekter. */
export interface PtrNode {
  parentElement: PtrNode | null;
  scrollTop?: number;
  scrollHeight?: number;
  clientHeight?: number;
  tagName?: string;
  isContentEditable?: boolean;
  getAttribute?: (name: string) => string | null;
}

const SKIP_TAGS = new Set(["INPUT", "TEXTAREA", "SELECT", "OPTION", "VIDEO", "CANVAS"]);

/**
 * Må et træk der starter på `target` blive til træk-for-at-opdatere?
 * Nej i felter, i dialoger/skuffer, i områder markeret data-no-ptr og inde i en indre rulleflade, der ikke står i toppen.
 */
export function canStartPull(
  target: PtrNode | null,
  overflowY: (node: PtrNode) => string = () => "visible",
): boolean {
  for (let node = target; node; node = node.parentElement) {
    if (node.tagName && SKIP_TAGS.has(node.tagName.toUpperCase())) return false;
    if (node.isContentEditable) return false;
    const attr = (name: string) => node?.getAttribute?.(name) ?? null;
    if (attr("data-no-ptr") !== null) return false;
    if (attr("role") === "dialog" || attr("aria-modal") === "true") return false;
    const sh = node.scrollHeight ?? 0;
    const ch = node.clientHeight ?? 0;
    if ((node.scrollTop ?? 0) > 0 && sh > ch) {
      const ov = overflowY(node);
      if (ov === "auto" || ov === "scroll" || ov === "overlay") return false;
    }
  }
  return true;
}
