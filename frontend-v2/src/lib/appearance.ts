import { useEffect, useState } from "react";

/** Udseende som i Fleetdeck: stil (Command/Aurora), tema og menuens placering.
 *  Gemmes kun i denne browser (localStorage), ligesom tema og sidemenu i forvejen. */
export type Skin = "command" | "aurora";
export type NavPosition = "side" | "top";
export type ThemeMode = "system" | "light" | "dark";

export const SKIN_KEY = "hch5-v2-skin";
export const NAV_KEY = "hch5-v2-nav";
export const THEME_KEY = "hch5-v2-theme";
/** Udseendet: "classic" (standard, med stil/menu/tema som hidtil), "glass" eller "pearl".
 *  Perle bygger på Glas (samme data-skin) og lægger data-variant="pearl" ovenpå, se styles/pearl.css.
 *  Glas har sit eget tema og rører aldrig de klassiske valg, så Klassisk kommer tilbage præcis som før. */
export type Look = "classic" | "glass" | "pearl";
export const LOOK_KEY = "hch5-v2-look";
export const GLASS_THEME_KEY = "hch5-v2-glass-theme";
export const PEARL_THEME_KEY = "hch5-v2-pearl-theme";
/** Glas og Perle deler menu og grundflader. */
export const usesGlass = (look: Look) => look !== "classic";
export function asLook(value: string | null): Look { return value === "glass" || value === "pearl" ? value : "classic"; }
export const PREFERENCES_EVENT = "hch5-ui-preferences";

/** Forslag A (standard): Command, mørkt, sidemenu. Forslag B: Aurora, lyst, topmenu. */
export const SKIN_PRESETS: Record<Skin, { theme: ThemeMode; nav: NavPosition }> = {
  command: { theme: "dark", nav: "side" },
  aurora: { theme: "light", nav: "top" },
};

function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function write(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* privat tilstand: valget gælder kun nu */ }
}

export function readSkin(): Skin { return read(SKIN_KEY) === "aurora" ? "aurora" : "command"; }
export function readNav(): NavPosition { return read(NAV_KEY) === "top" ? "top" : "side"; }
export function readLook(): Look { return asLook(read(LOOK_KEY)); }
function asTheme(value: string | null): ThemeMode { return value === "light" || value === "dark" ? value : "system"; }
/** Temaet i det valgte udseende (Glas starter med det tema, man havde i Klassisk). */
export function readTheme(look: Look = readLook()): ThemeMode {
  const classic = asTheme(read(THEME_KEY) ?? "dark");
  if (look === "pearl") return asTheme(read(PEARL_THEME_KEY) ?? "light");
  return look === "glass" ? asTheme(read(GLASS_THEME_KEY) ?? classic) : classic;
}
/** Temaet hører til udseendet: i Glas gemmes det ved siden af det klassiske. */
export function writeTheme(theme: ThemeMode, look: Look = readLook()) { write(look === "pearl" ? PEARL_THEME_KEY : look === "glass" ? GLASS_THEME_KEY : THEME_KEY, theme); }

/** Sætter udseendet på <html>; bruges både før første billede og når valget ændres. */
export function applyAppearance(root: HTMLElement, look: Look, skin: Skin, nav: NavPosition, theme: "light" | "dark") {
  root.dataset.theme = theme;
  root.dataset.skin = usesGlass(look) ? "glass" : skin;
  root.dataset.nav = usesGlass(look) ? "glass" : nav;
  if (look === "pearl") root.dataset.variant = "pearl"; else delete root.dataset.variant;
}

export function saveAppearance(next: { look?: Look; skin?: Skin; nav?: NavPosition; theme?: ThemeMode }) {
  if (next.look) write(LOOK_KEY, next.look);
  if (next.skin) write(SKIN_KEY, next.skin);
  if (next.nav) write(NAV_KEY, next.nav);
  if (next.theme) writeTheme(next.theme);
  window.dispatchEvent(new Event(PREFERENCES_EVENT));
}

const SYNCED = new Set([LOOK_KEY, GLASS_THEME_KEY, PEARL_THEME_KEY, SKIN_KEY, NAV_KEY, THEME_KEY]);
/** Kald ved hver ændring af udseendet, også når den kommer fra et andet faneblad. */
export function onAppearance(callback: () => void): () => void {
  const onStorage = (event: StorageEvent) => { if (event.key === null || SYNCED.has(event.key)) callback(); };
  window.addEventListener(PREFERENCES_EVENT, callback);
  window.addEventListener("storage", onStorage);
  return () => { window.removeEventListener(PREFERENCES_EVENT, callback); window.removeEventListener("storage", onStorage); };
}

/** Vælg en stil med dens tema og menu (forslag A eller B). Tema og menu kan bagefter ændres hver for sig. */
export function chooseSkin(skin: Skin) {
  saveAppearance({ skin, ...SKIN_PRESETS[skin] });
}


/** Sidernes layout: den valgte stil (Glas bruger Commands layout). Opdateres når udseendet ændres. */
export function useSkin(): Skin {
  const layout = () => usesGlass(readLook()) ? "command" : readSkin();
  const [skin, setSkin] = useState<Skin>(layout);
  useEffect(() => onAppearance(() => setSkin(layout())), []);
  return skin;
}

export function useLook(): Look {
  const [look, setLook] = useState<Look>(readLook);
  useEffect(() => onAppearance(() => setLook(readLook())), []);
  return look;
}
