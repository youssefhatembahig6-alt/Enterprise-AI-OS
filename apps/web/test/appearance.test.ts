// Appearance engine: three prototype skins (Studio, Atlas, Oasis) with light/dark, accent
// swatches and density, plus the older presets, custom colours, fonts and corners. Only known
// values survive; the skin's own stylesheet supplies its palette unless the person overrides it.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ACCENTS,
  cleanAppearance,
  contrastRatio,
  currentColors,
  DEFAULT_APPEARANCE,
  migrateLegacy,
  SKIN_KEYS,
  SKINS,
  skinColors,
  THEMES,
  themeVariables,
  type Appearance,
} from "../src/appearance.js";

test("new people start on Studio, light, comfortable, with the skin's own colours", () => {
  assert.equal(DEFAULT_APPEARANCE.skin, "studio");
  assert.equal(DEFAULT_APPEARANCE.mode, "light");
  assert.equal(DEFAULT_APPEARANCE.density, "comfortable");
  assert.deepEqual(SKIN_KEYS, ["studio", "atlas", "oasis"]);
});

test("unknown or malformed values fall back to the defaults", () => {
  const v = cleanAppearance({
    skin: "vaporwave",
    mode: "neon",
    theme: "__proto__",
    accent: "chartreuse",
    font: "comic",
    radius: "blob",
    density: "tiny",
    custom: { light: { bg: "red", fg: "#12345" }, dark: { bg: "#abcdef" } },
  });
  assert.ok(v);
  assert.equal(v.skin, "studio");
  assert.equal(v.mode, DEFAULT_APPEARANCE.mode);
  assert.equal(v.theme, "skin");
  assert.equal(v.accent, "theme");
  assert.equal(v.font, "skin");
  assert.equal(v.radius, "skin");
  assert.equal(v.density, "comfortable");
  assert.deepEqual(v.custom, { light: {}, dark: { bg: "#ABCDEF" } });
  assert.equal(cleanAppearance("nope"), null);
});

test("each skin keeps its prototype palette and accent swatches", () => {
  assert.equal(skinColors("studio", "light").accent.toUpperCase(), "#FF5A1F");
  assert.equal(skinColors("atlas", "light").accent.toUpperCase(), "#2563EB");
  assert.equal(skinColors("oasis", "light").accent.toUpperCase(), "#2F7D5B");
  assert.equal(skinColors("atlas", "dark").accent.toUpperCase(), "#60A5FA");
  for (const k of SKIN_KEYS) assert.equal(SKINS[k].swatches.length, 4);
  // A swatch colour is accepted as the accent.
  const a = cleanAppearance({ skin: "atlas", accent: "#0891B2" });
  assert.equal(a?.accent.toUpperCase(), "#0891B2");
});

test("a skin with no overrides leaves its colours to the stylesheet", () => {
  for (const skin of SKIN_KEYS) {
    for (const mode of ["light", "dark"] as const) {
      const vars = themeVariables({ ...DEFAULT_APPEARANCE, skin, mode }, false);
      for (const k of ["--bg", "--fg", "--surface", "--accent", "--on-accent", "--font", "--r"]) {
        assert.equal(vars[k], null, `${skin}/${mode} ${k}`);
      }
      assert.match(vars["--accent-text"] ?? "", /^#[0-9A-F]{6}$/i);
    }
  }
});

test("the old single-theme preference moves to Studio without losing mode or custom colours", () => {
  const m = migrateLegacy({ mode: "dark", theme: "niletech", accent: "theme", font: "plex", radius: "rounded", density: "compact", custom: { dark: { bg: "#101010" } } });
  assert.ok(m);
  assert.equal(m.skin, "studio");
  assert.equal(m.mode, "dark");
  assert.equal(m.theme, "skin");
  assert.equal(m.font, "skin");
  assert.equal(m.radius, "skin");
  assert.equal(m.density, "compact");
  assert.deepEqual(m.custom.dark, { bg: "#101010" });
  // A non-default preset and font survive the move.
  const k = migrateLegacy({ theme: "sand", font: "mono", radius: "square" });
  assert.equal(k?.theme, "sand");
  assert.equal(k?.font, "mono");
  assert.equal(k?.radius, "square");
});

test("system mode follows the device; custom colours apply only to their mode", () => {
  const a = cleanAppearance({ mode: "system", theme: "sand", custom: { dark: { bg: "#101010" } } });
  assert.ok(a);
  const light = currentColors(a, false);
  assert.equal(light.mode, "light");
  assert.equal(light.bg, "#FAF6EF");
  assert.equal(currentColors(a, true).bg, "#101010");
  assert.equal(currentColors({ ...a, mode: "light" }, true).mode, "light");
});

test("a preset, accent, font and corners reach the CSS variables", () => {
  const a = cleanAppearance({ mode: "dark", theme: "contrast", accent: "theme", font: "mono", radius: "square" });
  assert.ok(a);
  const vars = themeVariables(a, false);
  assert.equal(vars["--bg"], "#000000");
  assert.equal(vars["--accent"], "#FFD400");
  assert.equal(vars["--on-accent"], "#0B0F12"); // bright accent gets dark text
  assert.equal(vars["--r"], "4px");
  assert.match(vars["--font"] ?? "", /IBM Plex Mono/);
  assert.equal(vars["--ok"], "#5CC98D"); // dark background uses the light status colours
});

test("contrast ratio matches the WCAG formula", () => {
  assert.equal(contrastRatio("#FFFFFF", "#000000").toFixed(1), "21.0");
  assert.equal(contrastRatio("#777777", "#777777"), 1);
});

test("accent-coloured text reaches 4.5:1 on every skin, mode, swatch and preset", () => {
  const failures: string[] = [];
  const check = (label: string, a: Appearance) => {
    const c = currentColors(a, false);
    const vars = themeVariables(a, false);
    const text = vars["--accent-text"] ?? "";
    const ratio = contrastRatio(text, c.surface);
    if (ratio < 4.5) failures.push(`${label} accent text ${ratio.toFixed(2)}`);
    if (vars["--on-accent"]) {
      const on = contrastRatio(vars["--on-accent"], c.accent);
      if (on < 4.5) failures.push(`${label} on-accent ${on.toFixed(2)}`);
    }
  };
  for (const skin of SKIN_KEYS) {
    for (const mode of ["light", "dark"] as const) {
      for (const accent of ["theme", ...SKINS[skin].swatches.slice(1)]) {
        check(`${skin}/${mode}/${accent}`, { ...DEFAULT_APPEARANCE, skin, mode, accent });
      }
      for (const theme of Object.keys(THEMES)) {
        for (const accent of Object.keys(ACCENTS)) {
          check(`${skin}/${mode}/${theme}/${accent}`, { ...DEFAULT_APPEARANCE, skin, mode, theme, accent });
        }
      }
    }
  }
  assert.deepEqual(failures, []);
});
