/**
 * Appearance engine for the NileTech Assistant (ui-demo/eaios-interactive-prototype.html).
 *
 * A **skin** (Studio, Atlas or Oasis) sets the layout and the palette; on top of it the
 * employee picks the mode (light, dark or system), one of the skin's accent swatches and
 * the density, exactly as on the prototype's Settings page. The app's earlier options stay
 * available as overrides: a colour theme preset, custom background and text colours per
 * mode, a font and the corner style. Each override defaults to "follow the skin".
 *
 * The pure functions run under node:test; applyAppearance and the storage helpers touch the
 * browser. Preferences are visual only and contain nothing about the user or the session,
 * so they are remembered on this device. The session token never leaves memory (ADR 0101).
 */

export type Skin = "studio" | "atlas" | "oasis";
export type Mode = "system" | "light" | "dark";
export type Radius = "skin" | "square" | "rounded" | "round";
export type Density = "comfortable" | "compact";

interface Palette {
  bg: string;
  fg: string;
  accent: string;
}

/** The prototype's three skins: light palette, the tint dark mode mixes from, dark accent. */
export const SKINS: Record<
  Skin,
  {
    name: string;
    description: string;
    light: Palette & { surface: string };
    tint: string;
    darkAccent: string;
    darkOnAccent: string;
    /** The four accent swatches of the prototype (the first is the skin's own). */
    swatches: string[];
    /** Settings preview tile (prototype `.skin .pv`). */
    preview: { bg: string; accent: string };
  }
> = {
  studio: {
    name: "Studio",
    description: "Warm white, orange accent, top bar",
    light: { bg: "#FBFAF7", fg: "#16161A", accent: "#FF5A1F", surface: "#FFFFFF" },
    tint: "#FF5A1F",
    darkAccent: "#FF5A1F",
    darkOnAccent: "#FFFFFF",
    swatches: ["#FF5A1F", "#E11D48", "#7C3AED", "#0F766E"],
    preview: { bg: "#FBFAF7", accent: "#FF5A1F" },
  },
  atlas: {
    name: "Atlas",
    description: "Labelled side rail, docked sources",
    light: { bg: "#F3F6FB", fg: "#0E1726", accent: "#2563EB", surface: "#FFFFFF" },
    tint: "#3B82F6",
    darkAccent: "#60A5FA",
    darkOnAccent: "#0B1220",
    swatches: ["#2563EB", "#0891B2", "#16A34A", "#C026D3"],
    preview: { bg: "#0E1726", accent: "#2563EB" },
  },
  oasis: {
    name: "Oasis",
    description: "Floating dock, soft green, serif answers",
    light: { bg: "#F2EFE6", fg: "#1F2A24", accent: "#2F7D5B", surface: "#FBF9F3" },
    tint: "#2F7D5B",
    darkAccent: "#5FBF8F",
    darkOnAccent: "#0D1A13",
    swatches: ["#2F7D5B", "#B45309", "#1D4ED8", "#9F1239"],
    preview: { bg: "#F2EFE6", accent: "#2F7D5B" },
  },
};

export const SKIN_KEYS = Object.keys(SKINS) as Skin[];

/** Optional colour presets kept from the earlier appearance settings ("skin" = none). */
export const THEMES: Record<string, { name: string; light: Palette; dark: Palette }> = {
  niletech: { name: "NileTech teal", light: { bg: "#F7F8F8", fg: "#15212B", accent: "#0F8A94" }, dark: { bg: "#0E1418", fg: "#E6EEF2", accent: "#2FB3BD" } },
  midnight: { name: "Midnight", light: { bg: "#FFFFFF", fg: "#111111", accent: "#2563EB" }, dark: { bg: "#000000", fg: "#FFFFFF", accent: "#3B82F6" } },
  sand: { name: "Desert sand", light: { bg: "#FAF6EF", fg: "#2B2118", accent: "#C46A1E" }, dark: { bg: "#1B1612", fg: "#F3EBE0", accent: "#E08A3C" } },
  nile: { name: "Nile green", light: { bg: "#F4F8F4", fg: "#132016", accent: "#2E8B57" }, dark: { bg: "#0D1510", fg: "#E3EFE5", accent: "#4FBF7E" } },
  contrast: { name: "High contrast", light: { bg: "#FFFFFF", fg: "#000000", accent: "#0033CC" }, dark: { bg: "#000000", fg: "#FFFFFF", accent: "#FFD400" } },
};

/** Named accents kept from the earlier settings ("theme" = the skin's or preset's own). */
export const ACCENTS: Record<string, { name: string; hex: string | null }> = {
  theme: { name: "Skin default", hex: null },
  teal: { name: "Teal", hex: "#14A3AD" },
  blue: { name: "Blue", hex: "#3B82F6" },
  green: { name: "Green", hex: "#2FA866" },
  orange: { name: "Orange", hex: "#E07A1F" },
  purple: { name: "Purple", hex: "#8B5CF6" },
  pink: { name: "Pink", hex: "#E0458B" },
  red: { name: "Red", hex: "#D44139" },
};

export const FONTS: Record<string, { name: string; stack: string | null }> = {
  skin: { name: "Skin default", stack: null },
  system: { name: "System", stack: 'system-ui,-apple-system,"Segoe UI","IBM Plex Sans Arabic",sans-serif' },
  plex: { name: "IBM Plex Sans", stack: '"IBM Plex Sans","IBM Plex Sans Arabic",sans-serif' },
  inter: { name: "Inter", stack: 'Inter,"IBM Plex Sans Arabic",sans-serif' },
  manrope: { name: "Manrope", stack: '"Manrope","IBM Plex Sans Arabic",system-ui,sans-serif' },
  mono: { name: "Mono", stack: '"IBM Plex Mono",ui-monospace,monospace' },
};

export interface Appearance {
  skin: Skin;
  mode: Mode;
  /** "skin" (the skin's palette) or a THEMES key. */
  theme: string;
  /** "theme", an ACCENTS key, or a #RRGGBB swatch. */
  accent: string;
  font: string;
  radius: Radius;
  density: Density;
  custom: { light: { bg?: string; fg?: string }; dark: { bg?: string; fg?: string } };
}

/** New users: Studio, light, its own accent, comfortable (the prototype's defaults). */
export const DEFAULT_APPEARANCE: Appearance = {
  skin: "studio",
  mode: "light",
  theme: "skin",
  accent: "theme",
  font: "skin",
  radius: "skin",
  density: "comfortable",
  custom: { light: {}, dark: {} },
};

const HEX = /^#[0-9a-fA-F]{6}$/;
const has = (o: object, k: unknown) => typeof k === "string" && Object.prototype.hasOwnProperty.call(o, k);

/** Accepts only known keys and #RRGGBB colours; anything else falls back to the default. */
export function cleanAppearance(value: unknown): Appearance | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  const o: Appearance = { ...DEFAULT_APPEARANCE, custom: { light: {}, dark: {} } };
  if (typeof v.skin === "string" && (SKIN_KEYS as string[]).includes(v.skin)) o.skin = v.skin as Skin;
  if (v.mode === "system" || v.mode === "light" || v.mode === "dark") o.mode = v.mode;
  if (v.theme === "skin" || has(THEMES, v.theme)) o.theme = v.theme as string;
  if (has(ACCENTS, v.accent)) o.accent = v.accent as string;
  else if (typeof v.accent === "string" && HEX.test(v.accent)) o.accent = v.accent.toUpperCase();
  if (has(FONTS, v.font)) o.font = v.font as string;
  if (v.radius === "skin" || v.radius === "square" || v.radius === "rounded" || v.radius === "round") o.radius = v.radius;
  if (v.density === "comfortable" || v.density === "compact") o.density = v.density;
  const custom = v.custom as Record<string, Record<string, unknown>> | undefined;
  for (const m of ["light", "dark"] as const) {
    for (const k of ["bg", "fg"] as const) {
      const c = custom?.[m]?.[k];
      if (typeof c === "string" && HEX.test(c)) o.custom[m][k] = c.toUpperCase();
    }
  }
  return o;
}

/** Settings saved by the earlier one-skin app (NileTech teal by default): explicit choices
 * are kept, defaults now follow the Studio skin. */
export function migrateLegacy(value: unknown): Appearance | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  return cleanAppearance({
    ...v,
    skin: "studio",
    theme: v.theme === "niletech" ? "skin" : v.theme,
    font: v.font === "plex" ? "skin" : v.font,
    radius: v.radius === "rounded" ? "skin" : v.radius,
  });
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

/** Text on an accent fill (send button, active chips): whichever ink reads better. */
export function accentForeground(accent: string): string {
  return contrastRatio(PAPER, accent) >= contrastRatio(INK, accent) ? PAPER : INK;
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

/** The citation chip fill: the prototype's color-mix(accent 15%, transparent) over the card. */
export function softAccent(accent: string, bg: string): string {
  return mixHex(accent, bg, 0.15);
}

/** Accent-coloured text (citation numbers): the accent, moved toward the foreground only as
 * far as needed for 4.5:1 on the soft accent fill and on the card behind it. */
export function accentText(accent: string, bg: string, fg: string): string {
  const soft = softAccent(accent, bg);
  for (let t = 0; t <= 1.0001; t += 0.05) {
    const c = mixHex(fg, accent, t);
    if (contrastRatio(c, soft) >= 4.5 && contrastRatio(c, bg) >= 4.5) return c;
  }
  return fg;
}

export function resolvedMode(a: Appearance, systemDark: boolean): "light" | "dark" {
  return a.mode === "system" ? (systemDark ? "dark" : "light") : a.mode;
}

/** The skin's own colours in a mode (dark mode follows the prototype's color-mix rules). */
export function skinColors(skin: Skin, mode: "light" | "dark"): Palette & { surface: string; onAccent: string } {
  const s = SKINS[skin];
  if (mode === "light") return { ...s.light, onAccent: "#FFFFFF" };
  return {
    bg: mixHex(s.tint, "#0E1014", 0.06),
    fg: "#E9EBF0",
    surface: mixHex(s.tint, "#161920", 0.07),
    accent: s.darkAccent,
    onAccent: s.darkOnAccent,
  };
}

export function currentColors(
  a: Appearance,
  systemDark: boolean,
): Palette & { mode: "light" | "dark"; surface: string } {
  const mode = resolvedMode(a, systemDark);
  const skin = skinColors(a.skin, mode);
  const preset = a.theme !== "skin" ? THEMES[a.theme]?.[mode] : undefined;
  const custom = a.custom[mode];
  const bg = custom.bg ?? preset?.bg ?? skin.bg;
  const accent = HEX.test(a.accent) ? a.accent : (ACCENTS[a.accent]?.hex ?? preset?.accent ?? skin.accent);
  return {
    mode,
    bg,
    fg: custom.fg ?? preset?.fg ?? skin.fg,
    accent,
    surface: preset || custom.bg ? bg : skin.surface,
  };
}

/** The CSS variables applyAppearance sets on <html> over the skin's own. A null value
 * removes the override, so the skin's stylesheet value applies. */
export function themeVariables(a: Appearance, systemDark: boolean): Record<string, string | null> {
  const c = currentColors(a, systemDark);
  const skin = skinColors(a.skin, c.mode);
  const preset = a.theme !== "skin" ? THEMES[a.theme]?.[c.mode] : undefined;
  const custom = a.custom[c.mode];
  const recolour = Boolean(preset || custom.bg || custom.fg);
  const accentChosen = c.accent.toUpperCase() !== skin.accent.toUpperCase();
  const dark = luminance(c.bg) < 0.2;
  return {
    // A preset or custom colours recolour the whole surface family from the new bg/fg.
    "--bg": recolour ? c.bg : null,
    "--fg": recolour ? c.fg : null,
    "--surface": recolour ? `color-mix(in srgb, ${c.fg} 4%, ${c.bg})` : null,
    "--surface2": recolour ? `color-mix(in srgb, ${c.fg} 9%, ${c.bg})` : null,
    "--line": recolour ? `color-mix(in srgb, ${c.fg} 14%, ${c.bg})` : null,
    "--muted": recolour ? `color-mix(in srgb, ${c.fg} 60%, ${c.bg})` : null,
    "--tint": recolour ? c.accent : null,
    "--accent": accentChosen || recolour ? c.accent : null,
    "--on-accent": accentChosen || recolour ? accentForeground(c.accent) : null,
    "--accent-text": accentText(c.accent, c.surface, c.fg),
    "--ok": recolour ? (dark ? "#5CC98D" : "#1F8A5B") : null,
    "--warn": recolour ? (dark ? "#E7A54D" : "#B26A00") : null,
    "--crit": recolour ? (dark ? "#F08A82" : "#C2362B") : null,
    "--font": FONTS[a.font]?.stack ?? null,
    "--r": a.radius === "square" ? "4px" : a.radius === "round" ? "18px" : a.radius === "rounded" ? "12px" : null,
  };
}

// ---- browser side -------------------------------------------------------------------

const KEY = "eaios-appearance-v2";
const LEGACY_KEY = "eaios-appearance";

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
    const legacy = storage()?.getItem(LEGACY_KEY);
    return (legacy && migrateLegacy(JSON.parse(legacy))) || DEFAULT_APPEARANCE;
  } catch {
    return DEFAULT_APPEARANCE;
  }
}

export function saveAppearance(a: Appearance): void {
  try {
    storage()?.setItem(KEY, JSON.stringify(a));
  } catch {
    /* storage unavailable: the choice still applies for this page */
  }
}

export function systemPrefersDark(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

/** Sets the skin class, the data attributes and the overrides on <html> (through the CSSOM,
 * which the CSP's style-src 'self' allows). */
export function applyAppearance(a: Appearance): void {
  const root = document.documentElement;
  const dark = systemPrefersDark();
  for (const s of SKIN_KEYS) root.classList.toggle(`skin-${s}`, s === a.skin);
  root.dataset.mode = resolvedMode(a, dark);
  root.dataset.density = a.density;
  root.dataset.skin = a.skin;
  for (const [k, v] of Object.entries(themeVariables(a, dark))) {
    if (v === null) root.style.removeProperty(k);
    else root.style.setProperty(k, v);
  }
  root.style.colorScheme = luminance(currentColors(a, dark).bg) < 0.2 ? "dark" : "light";
}
