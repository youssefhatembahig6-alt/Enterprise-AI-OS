/**
 * Appearance engine for the NileTech Assistant. There is one layout, Oasis (floating dock,
 * rounded cards, serif answers). On top of it the employee chooses:
 *
 * - the mode (light, dark or follow the device) and the density;
 * - four colours per mode: accent, background, cards and surfaces, sidebar and dock;
 * - a font and the corner style.
 *
 * Every other colour (text, muted text, borders, hover and selected fills, focus ring, text on
 * the accent, accent-coloured text) is derived here so it stays readable (WCAG AA) whatever is
 * chosen. With no colour chosen for a mode the exact Oasis palette applies.
 *
 * The pure functions run under node:test; applyAppearance and the storage helpers touch the
 * browser. Preferences are visual only and contain nothing about the user, the session or
 * any business data, so they are remembered on this device. The session token never leaves
 * memory (ADR 0101).
 */

export type Mode = "system" | "light" | "dark";
export type Radius = "default" | "square" | "rounded" | "round";
export type Density = "comfortable" | "compact";
export type ColourKey = "accent" | "bg" | "surface" | "nav";
export type Colours = Partial<Record<ColourKey, string>>;

export const COLOUR_KEYS: ColourKey[] = ["accent", "bg", "surface", "nav"];

export interface Appearance {
  mode: Mode;
  density: Density;
  /** A FONTS key ("default" = the Oasis font). */
  font: string;
  radius: Radius;
  /** Colours chosen per mode; a missing key follows Oasis (or is derived from the others). */
  colours: { light: Colours; dark: Colours };
}

export const DEFAULT_APPEARANCE: Appearance = {
  mode: "light",
  density: "comfortable",
  font: "default",
  radius: "default",
  colours: { light: {}, dark: {} },
};

/** The Oasis palette, light and dark (dark follows the stylesheet's color-mix from the tint). */
export const OASIS = {
  light: {
    bg: "#F2EFE6",
    fg: "#1F2A24",
    surface: "#FBF9F3",
    surface2: "#E9E4D6",
    line: "#DCD5C3",
    muted: "#5D645E",
    accent: "#2F7D5B",
  },
  dark: {
    bg: mixHex("#2F7D5B", "#0E1014", 0.06),
    fg: "#E9EBF0",
    surface: mixHex("#2F7D5B", "#161920", 0.07),
    surface2: mixHex("#2F7D5B", "#1F232C", 0.1),
    line: mixHex("#2F7D5B", "#2B303B", 0.12),
    muted: "#99A0B0",
    accent: "#5FBF8F",
  },
} as const;

/** Curated accents; each has a light-mode and a dark-mode shade. The first is Oasis's own. */
export const ACCENT_PRESETS: { key: string; name: string; light: string; dark: string }[] = [
  { key: "oasis", name: "Oasis Green", light: "#2F7D5B", dark: "#5FBF8F" },
  { key: "ocean", name: "Ocean Blue", light: "#1D6FB8", dark: "#6CB2EE" },
  { key: "purple", name: "Purple", light: "#7C3AED", dark: "#B79CFA" },
  { key: "orange", name: "Orange", light: "#C2410C", dark: "#F59E5B" },
  { key: "rose", name: "Rose", light: "#BE123C", dark: "#F48FA8" },
  { key: "teal", name: "Teal", light: "#0F766E", dark: "#4FD1C5" },
  { key: "indigo", name: "Indigo", light: "#4338CA", dark: "#A5B4FC" },
  { key: "graphite", name: "Graphite", light: "#3F4650", dark: "#B8C0CC" },
];

/** Curated choices for the other colours, per mode (the first is Oasis's own). */
export const COLOUR_PRESETS: Record<Exclude<ColourKey, "accent">, Record<"light" | "dark", { name: string; hex: string }[]>> = {
  bg: {
    light: [
      { name: "Oasis sand", hex: OASIS.light.bg },
      { name: "White", hex: "#FFFFFF" },
      { name: "Mist", hex: "#F3F5F7" },
      { name: "Sage", hex: "#EDF2EC" },
      { name: "Linen", hex: "#F6F0E8" },
    ],
    dark: [
      { name: "Oasis night", hex: OASIS.dark.bg },
      { name: "Black", hex: "#0A0B0D" },
      { name: "Slate", hex: "#11161D" },
      { name: "Forest", hex: "#0F1712" },
      { name: "Plum", hex: "#16121A" },
    ],
  },
  surface: {
    light: [
      { name: "Oasis card", hex: OASIS.light.surface },
      { name: "White", hex: "#FFFFFF" },
      { name: "Cloud", hex: "#F8FAFC" },
      { name: "Cream", hex: "#FFFBF2" },
    ],
    dark: [
      { name: "Oasis card", hex: OASIS.dark.surface },
      { name: "Charcoal", hex: "#1B1D22" },
      { name: "Slate", hex: "#19212B" },
      { name: "Moss", hex: "#17211B" },
    ],
  },
  nav: {
    light: [
      { name: "Same as cards", hex: OASIS.light.surface },
      { name: "White", hex: "#FFFFFF" },
      { name: "Stone", hex: "#E9E4D6" },
      { name: "Deep green", hex: "#1F3A2E" },
      { name: "Ink", hex: "#1F2A24" },
    ],
    dark: [
      { name: "Same as cards", hex: OASIS.dark.surface },
      { name: "Black", hex: "#0B0C0E" },
      { name: "Graphite", hex: "#23262D" },
      { name: "Deep green", hex: "#14271E" },
    ],
  },
};

export const FONTS: Record<string, { name: string; stack: string | null }> = {
  default: { name: "Inter (Oasis)", stack: null },
  system: { name: "System", stack: 'system-ui,-apple-system,"Segoe UI","IBM Plex Sans Arabic",sans-serif' },
  plex: { name: "IBM Plex Sans", stack: '"IBM Plex Sans","IBM Plex Sans Arabic",sans-serif' },
  manrope: { name: "Manrope", stack: '"Manrope","IBM Plex Sans Arabic",system-ui,sans-serif' },
  mono: { name: "Mono", stack: '"IBM Plex Mono",ui-monospace,monospace' },
};

export const HEX = /^#[0-9a-fA-F]{6}$/;
const has = (o: object, k: unknown) => typeof k === "string" && Object.prototype.hasOwnProperty.call(o, k);

/** "#abc", "abc", "#AABBCC" or "aabbcc" → "#AABBCC"; anything else → null. */
export function parseHex(input: string): string | null {
  const s = input.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(s)) return `#${s.split("").map((c) => c + c).join("")}`.toUpperCase();
  if (/^[0-9a-fA-F]{6}$/.test(s)) return `#${s}`.toUpperCase();
  return null;
}

function cleanColours(value: unknown): Colours {
  const out: Colours = {};
  if (!value || typeof value !== "object") return out;
  const v = value as Record<string, unknown>;
  for (const k of COLOUR_KEYS) {
    const c = v[k];
    if (typeof c === "string" && HEX.test(c)) out[k] = c.toUpperCase();
  }
  return out;
}

/** Accepts only known values and #RRGGBB colours; anything else falls back to the default. */
export function cleanAppearance(value: unknown): Appearance | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  const o: Appearance = { ...DEFAULT_APPEARANCE, colours: { light: {}, dark: {} } };
  if (v.mode === "system" || v.mode === "light" || v.mode === "dark") o.mode = v.mode;
  if (v.density === "comfortable" || v.density === "compact") o.density = v.density;
  if (has(FONTS, v.font)) o.font = v.font as string;
  if (v.radius === "default" || v.radius === "square" || v.radius === "rounded" || v.radius === "round") o.radius = v.radius;
  const colours = v.colours as Record<string, unknown> | undefined;
  o.colours.light = cleanColours(colours?.light);
  o.colours.dark = cleanColours(colours?.dark);
  return o;
}

/** Colour presets and named accents of the earlier settings, kept only to migrate them. */
const LEGACY_THEMES: Record<string, Record<"light" | "dark", { bg: string; accent: string }>> = {
  midnight: { light: { bg: "#FFFFFF", accent: "#2563EB" }, dark: { bg: "#000000", accent: "#3B82F6" } },
  sand: { light: { bg: "#FAF6EF", accent: "#C46A1E" }, dark: { bg: "#1B1612", accent: "#E08A3C" } },
  nile: { light: { bg: "#F4F8F4", accent: "#2E8B57" }, dark: { bg: "#0D1510", accent: "#4FBF7E" } },
  contrast: { light: { bg: "#FFFFFF", accent: "#0033CC" }, dark: { bg: "#000000", accent: "#FFD400" } },
};
const LEGACY_ACCENTS: Record<string, string> = {
  teal: "#14A3AD",
  blue: "#3B82F6",
  green: "#2FA866",
  orange: "#E07A1F",
  purple: "#8B5CF6",
  pink: "#E0458B",
  red: "#D44139",
};

/** Preferences saved by earlier versions (the three-skin version, or the first one-theme
 * version): Studio and Atlas become Oasis; mode, density, font, corners, a chosen accent, a
 * colour preset and custom background colours carry over. The old custom text colour is not
 * kept: text colour is now derived so it always reads. */
export function migrateLegacy(value: unknown): Appearance | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  const o = cleanAppearance({
    mode: v.mode,
    density: v.density,
    font: v.font === "skin" || v.font === "inter" || (v.font === "plex" && v.skin === undefined) ? "default" : v.font,
    radius: v.radius === "skin" || (v.radius === "rounded" && v.skin === undefined) ? "default" : v.radius,
  });
  if (!o) return null;
  const theme = typeof v.theme === "string" && has(LEGACY_THEMES, v.theme) ? LEGACY_THEMES[v.theme] : undefined;
  const accent =
    typeof v.accent === "string" && HEX.test(v.accent)
      ? v.accent.toUpperCase()
      : typeof v.accent === "string" && has(LEGACY_ACCENTS, v.accent)
        ? LEGACY_ACCENTS[v.accent]
        : undefined;
  const custom = v.custom as Record<string, Record<string, unknown>> | undefined;
  for (const m of ["light", "dark"] as const) {
    if (theme) o.colours[m] = { bg: theme[m].bg, accent: theme[m].accent };
    if (accent) o.colours[m].accent = accent;
    const bg = custom?.[m]?.bg;
    if (typeof bg === "string" && HEX.test(bg)) o.colours[m].bg = bg.toUpperCase();
  }
  return o;
}

export function luminance(hex: string): number {
  const n = Number.parseInt(hex.slice(1), 16);
  const [r, g, b] = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map((x) => {
    const c = x / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  }) as [number, number, number];
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a: string, b: string): number {
  const x = luminance(a);
  const y = luminance(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

export const INK = "#0B0F12";
export const PAPER = "#FFFFFF";

/** The better of pure black and white: at least 4.58:1 on any colour. */
function extreme(bg: string): string {
  return contrastRatio("#000000", bg) >= contrastRatio("#FFFFFF", bg) ? "#000000" : "#FFFFFF";
}

/** The better of two text colours if it reaches 4.5:1, else pure black or white. */
function readableOf(a: string, b: string, bg: string): string {
  const best = contrastRatio(a, bg) >= contrastRatio(b, bg) ? a : b;
  return contrastRatio(best, bg) >= 4.5 ? best : extreme(bg);
}

/** Text on an accent fill (send button, active dock item, badges): whichever reads better. */
export function accentForeground(accent: string): string {
  return readableOf(PAPER, INK, accent);
}

/** color-mix(in srgb, a p, b) for #RRGGBB. */
export function mixHex(a: string, b: string, p: number): string {
  const na = Number.parseInt(a.slice(1), 16);
  const nb = Number.parseInt(b.slice(1), 16);
  const channel = (shift: number) =>
    Math.round(((na >> shift) & 255) * p + ((nb >> shift) & 255) * (1 - p))
      .toString(16)
      .padStart(2, "0");
  return `#${channel(16)}${channel(8)}${channel(0)}`.toUpperCase();
}

/** The citation chip fill: color-mix(accent 15%, transparent) over the card. */
export function softAccent(accent: string, bg: string): string {
  return mixHex(accent, bg, 0.15);
}

/** Accent-coloured text (citation numbers, links): the accent, moved toward the text colour
 * only as far as needed for 4.5:1 on the soft accent fill and on the card behind it. */
export function accentText(accent: string, bg: string, fg: string, others: string[] = []): string {
  const soft = softAccent(accent, bg);
  const ok = (c: string) => [soft, bg, ...others].every((b) => contrastRatio(c, b) >= 4.5);
  for (let t = 0; t <= 1.0001; t += 0.05) {
    const c = mixHex(fg, accent, t);
    if (ok(c)) return c;
  }
  return fg;
}

/** Body text for a background: the Oasis ink or the Oasis light text, whichever reads better. */
export function textOn(bg: string): string {
  return readableOf(OASIS.light.fg, OASIS.dark.fg, bg);
}

/** A hover or secondary shade of a surface that keeps `fg` at 4.5:1: a step toward the text
 * colour, or away from it when that would cost readability (mid-tone surfaces). */
function shadeOf(surface: string, fg: string, p: number): string {
  const toward = mixHex(fg, surface, p);
  if (contrastRatio(fg, toward) >= 4.5) return toward;
  return mixHex(luminance(fg) > 0.5 ? "#000000" : "#FFFFFF", surface, p);
}

/** Secondary text: the text colour faded toward the surface, but never below 4.5:1 on any of
 * the given backgrounds. */
export function mutedOn(fg: string, surface: string, backgrounds: string[]): string {
  for (let p = 0.6; p <= 1.0001; p += 0.04) {
    const c = mixHex(fg, surface, p);
    if (backgrounds.every((b) => contrastRatio(c, b) >= 4.5)) return c;
  }
  return fg;
}

export function resolvedMode(a: Appearance, systemDark: boolean): "light" | "dark" {
  return a.mode === "system" ? (systemDark ? "dark" : "light") : a.mode;
}

export interface Palette {
  mode: "light" | "dark";
  bg: string;
  fg: string;
  surface: string;
  surface2: string;
  line: string;
  muted: string;
  accent: string;
  onAccent: string;
  accentText: string;
  focus: string;
  nav: string;
  navFg: string;
  navMuted: string;
  nav2: string;
  navLine: string;
  ok: string;
  warn: string;
  crit: string;
}

/** Every colour the interface uses, for the resolved mode. */
export function palette(a: Appearance, systemDark: boolean): Palette {
  const mode = resolvedMode(a, systemDark);
  const base = OASIS[mode];
  const c = a.colours[mode];
  const accent = c.accent ?? base.accent;
  const bg = c.bg ?? base.bg;
  const recoloured = Boolean(c.bg || c.surface);
  const darkBg = luminance(bg) < 0.18;
  // A chosen background without a chosen surface gets a card shade derived from it.
  const wanted = c.surface ?? (c.bg ? mixHex("#FFFFFF", bg, darkBg ? 0.05 : 0.6) : base.surface);
  // One text colour serves the page and the cards: chosen for the background, and a card
  // colour that cannot carry it (white page, black cards) is moved toward the background
  // just far enough to read.
  const cardFg = recoloured ? textOn(c.bg ? bg : wanted) : base.fg;
  let surface = wanted;
  for (let t = 0.05; contrastRatio(cardFg, surface) < 4.5 && t <= 1.0001; t += 0.05) surface = mixHex(bg, wanted, t);
  if (contrastRatio(cardFg, bg) < 4.5) surface = bg; // only when the surface was chosen alone
  const surface2 = recoloured ? shadeOf(surface, cardFg, 0.08) : base.surface2;
  const line = recoloured ? mixHex(cardFg, surface, 0.16) : base.line;
  // Muted text must reach 4.5:1 on every surface it sits on, including the secondary surface
  // (chips, hover rows). The prototype's light muted grey did not (3.9:1 on surface2).
  const readable = (c: string) => [surface, surface2, bg].every((b) => contrastRatio(c, b) >= 4.5);
  const muted = !recoloured && readable(base.muted) ? base.muted : mutedOn(cardFg, surface, [surface, surface2, bg]);
  const nav = c.nav ?? surface;
  const navFg = c.nav ? textOn(nav) : cardFg;
  const nav2 = c.nav ? shadeOf(nav, navFg, 0.1) : surface2;
  const navLine = c.nav ? mixHex(navFg, nav, 0.18) : line;
  const navMuted = c.nav ? mutedOn(navFg, nav, [nav, nav2]) : muted;
  // Success, warning and error keep their hue; the shade is the one that stands out (3:1) on
  // the cards and the page, moved toward the text colour only if neither does.
  const status = (onLight: string, onDark: string) => {
    const worst = (x: string) => Math.min(contrastRatio(x, surface), contrastRatio(x, bg));
    const base = worst(onLight) >= worst(onDark) ? onLight : onDark;
    let best = base;
    for (let t = 0.1; worst(best) < 3 && t <= 1.0001; t += 0.1) best = mixHex(cardFg, base, t);
    return best;
  };
  return {
    mode,
    bg,
    fg: cardFg,
    surface,
    surface2,
    line,
    muted,
    accent,
    onAccent: accentForeground(accent),
    accentText: accentText(accent, surface, cardFg, [bg]),
    // A focus ring needs 3:1 against what it surrounds; the accent if it has it, else the text.
    focus: contrastRatio(accent, bg) >= 3 && contrastRatio(accent, surface) >= 3 ? accent : cardFg,
    nav,
    navFg,
    navMuted,
    nav2,
    navLine,
    ok: status("#1F7A51", "#5CC98D"),
    warn: status("#9A5B00", "#E7A54D"),
    crit: status("#B3261E", "#F08A82"),
  };
}

/** The CSS variables applyAppearance sets on <html>. A null value removes the override. */
export function themeVariables(a: Appearance, systemDark: boolean): Record<string, string | null> {
  const p = palette(a, systemDark);
  return {
    "--bg": p.bg,
    "--fg": p.fg,
    "--surface": p.surface,
    "--surface2": p.surface2,
    "--line": p.line,
    "--muted": p.muted,
    "--tint": p.accent,
    "--accent": p.accent,
    "--on-accent": p.onAccent,
    "--accent-text": p.accentText,
    "--focus": p.focus,
    "--nav": p.nav,
    "--nav-fg": p.navFg,
    "--nav-muted": p.navMuted,
    "--nav-2": p.nav2,
    "--nav-line": p.navLine,
    "--ok": p.ok,
    "--warn": p.warn,
    "--crit": p.crit,
    "--font": FONTS[a.font]?.stack ?? null,
    "--r": a.radius === "square" ? "6px" : a.radius === "rounded" ? "12px" : a.radius === "round" ? "24px" : null,
  };
}

/** True when the mode has any chosen colour (Reset is offered). */
export function hasCustomColours(a: Appearance, mode: "light" | "dark"): boolean {
  return Object.keys(a.colours[mode]).length > 0;
}

// ---- browser side -------------------------------------------------------------------

const KEY = "eaios-appearance-v3";
const OLD_KEYS = ["eaios-appearance-v2", "eaios-appearance"];

function storage(): Storage | null {
  try {
    return window.localStorage; // visual preferences only; never tokens (ADR 0101)
  } catch {
    return null;
  }
}

export function loadAppearance(): Appearance {
  try {
    const saved = storage()?.getItem(KEY);
    if (saved) return cleanAppearance(JSON.parse(saved)) ?? DEFAULT_APPEARANCE;
    for (const k of OLD_KEYS) {
      const old = storage()?.getItem(k);
      if (old) return migrateLegacy(JSON.parse(old)) ?? DEFAULT_APPEARANCE;
    }
  } catch {
    /* unreadable: defaults */
  }
  return DEFAULT_APPEARANCE;
}

export function saveAppearance(a: Appearance): void {
  try {
    const s = storage();
    s?.setItem(KEY, JSON.stringify(a));
    for (const k of OLD_KEYS) s?.removeItem(k); // migrated
  } catch {
    /* storage unavailable: the choice still applies for this page */
  }
}

export function systemPrefersDark(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

/** Sets the data attributes and the colour variables on <html> (through the CSSOM, which the
 * CSP's style-src 'self' allows). Nothing is re-mounted: chats, drafts and streams carry on. */
export function applyAppearance(a: Appearance): void {
  const root = document.documentElement;
  const dark = systemPrefersDark();
  const p = palette(a, dark);
  root.dataset.mode = p.mode;
  root.dataset.density = a.density;
  for (const [k, v] of Object.entries(themeVariables(a, dark))) {
    if (v === null) root.style.removeProperty(k);
    else root.style.setProperty(k, v);
  }
  root.style.colorScheme = luminance(p.bg) < 0.18 ? "dark" : "light";
}
