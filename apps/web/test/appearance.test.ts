// Appearance engine (Oasis only). One layout; the employee picks the mode, density, font,
// corners and four colours per mode (accent, background, cards, sidebar and dock). Every other
// colour is derived so text meets WCAG AA. Only validated display preferences are kept, and
// preferences saved by the three-skin version (Studio, Atlas, Oasis) migrate to Oasis.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ACCENT_PRESETS,
  cleanAppearance,
  COLOUR_PRESETS,
  contrastRatio,
  DEFAULT_APPEARANCE,
  hasCustomColours,
  migrateLegacy,
  OASIS,
  palette,
  parseHex,
  themeVariables,
  type Appearance,
  type Colours,
} from "../src/appearance.js";

const withColours = (light: Colours, dark: Colours = light, mode: Appearance["mode"] = "light"): Appearance => ({
  ...DEFAULT_APPEARANCE,
  mode,
  colours: { light, dark },
});

/** Every pair a person reads must reach 4.5:1 (focus ring and status colours 3:1). */
function assertReadable(a: Appearance, dark: boolean, label: string) {
  const p = palette({ ...a, mode: dark ? "dark" : "light" }, dark);
  const text: [string, string, string][] = [
    ["text on background", p.fg, p.bg],
    ["text on cards", p.fg, p.surface],
    ["text on secondary surface", p.fg, p.surface2],
    ["muted on cards", p.muted, p.surface],
    ["muted on secondary surface", p.muted, p.surface2],
    ["muted on background", p.muted, p.bg],
    ["text on accent", p.onAccent, p.accent],
    ["links on cards", p.accentText, p.surface],
    ["links on background", p.accentText, p.bg],
    ["sidebar text", p.navFg, p.nav],
    ["sidebar muted", p.navMuted, p.nav],
    ["sidebar text on hover", p.navFg, p.nav2],
  ];
  for (const [what, fg, bg] of text) {
    const r = contrastRatio(fg, bg);
    assert.ok(r >= 4.5, `${label} (${dark ? "dark" : "light"}): ${what} ${fg} on ${bg} is ${r.toFixed(2)}:1`);
  }
  for (const [what, c] of [
    ["focus ring", p.focus],
    ["success", p.ok],
    ["warning", p.warn],
    ["error", p.crit],
  ] as const) {
    const r = Math.min(contrastRatio(c, p.surface), contrastRatio(c, p.bg));
    assert.ok(r >= 3, `${label} (${dark ? "dark" : "light"}): ${what} ${c} is ${r.toFixed(2)}:1`);
  }
}

test("new people start on Oasis, light, comfortable, with no colours of their own", () => {
  assert.deepEqual(DEFAULT_APPEARANCE, {
    mode: "light",
    density: "comfortable",
    font: "default",
    radius: "default",
    colours: { light: {}, dark: {} },
  });
  const p = palette(DEFAULT_APPEARANCE, false);
  assert.equal(p.bg, OASIS.light.bg);
  assert.equal(p.accent, OASIS.light.accent);
  assert.equal(p.surface, OASIS.light.surface);
  assert.equal(p.nav, p.surface, "sidebar and dock default to the card colour");
});

test("the saved record holds display choices only; no layout, skin or anything else survives", () => {
  const v = cleanAppearance({
    skin: "atlas",
    mode: "dark",
    density: "compact",
    font: "plex",
    radius: "square",
    colours: { light: { accent: "#1d6fb8", bg: "red", token: "#123456" }, dark: { nav: "#123", surface: "#0A0A0A" } },
    token: "secret",
    chats: ["q2 sales"],
  });
  assert.deepEqual(v, {
    mode: "dark",
    density: "compact",
    font: "plex",
    radius: "square",
    colours: { light: { accent: "#1D6FB8" }, dark: { surface: "#0A0A0A" } },
  });
  assert.equal(cleanAppearance(null), null);
  assert.equal(cleanAppearance("dark"), null);
  const odd = cleanAppearance({ mode: "neon", density: "tiny", font: "__proto__", radius: "blob" });
  assert.deepEqual(odd, DEFAULT_APPEARANCE);
});

test("HEX input: #abc, abc, #aabbcc and aabbcc are accepted; anything else is rejected", () => {
  assert.equal(parseHex("#abc"), "#AABBCC");
  assert.equal(parseHex("abc"), "#AABBCC");
  assert.equal(parseHex(" #1d6fb8 "), "#1D6FB8");
  assert.equal(parseHex("1D6FB8"), "#1D6FB8");
  for (const bad of ["", "#", "#ab", "#abcd", "#12345", "#1234567", "#GGGGGG", "red", "rgb(0,0,0)", "#12 345", "url(x)", "#abc;color:red"]) {
    assert.equal(parseHex(bad), null, bad);
  }
});

test("Studio and Atlas preferences move to Oasis, keeping mode, density and the chosen accent", () => {
  for (const skin of ["studio", "atlas", "oasis"]) {
    const m = migrateLegacy({ skin, mode: "dark", theme: "skin", accent: "#0891B2", font: "skin", radius: "skin", density: "compact", custom: { light: {}, dark: {} } });
    assert.ok(m, skin);
    assert.equal(m.mode, "dark");
    assert.equal(m.density, "compact");
    assert.equal(m.font, "default");
    assert.equal(m.radius, "default");
    assert.deepEqual(m.colours, { light: { accent: "#0891B2" }, dark: { accent: "#0891B2" } });
    assert.ok(!("skin" in m));
  }
  // A skin with no accent of its own keeps the Oasis colours.
  assert.deepEqual(migrateLegacy({ skin: "atlas", mode: "system", accent: "skin" })?.colours, { light: {}, dark: {} });
});

test("first-version preferences migrate: colour presets, named accents, custom backgrounds", () => {
  const m = migrateLegacy({ theme: "sand", mode: "light", accent: "purple", font: "plex", radius: "rounded", custom: { light: { bg: "#fffaf0", fg: "#000000" } } });
  assert.ok(m);
  assert.equal(m.font, "default", "the first version's default font was Plex; it maps to the new default");
  assert.equal(m.radius, "default");
  assert.equal(m.colours.light.accent, "#8B5CF6");
  assert.equal(m.colours.light.bg, "#FFFAF0");
  assert.equal(m.colours.dark.bg, "#1B1612");
  assert.ok(!("fg" in m.colours.light), "text colour is derived now, not stored");
  assert.equal(migrateLegacy(42), null);
});

test("the Oasis defaults and every curated preset meet WCAG AA in light and dark", () => {
  assertReadable(DEFAULT_APPEARANCE, false, "Oasis");
  assertReadable(DEFAULT_APPEARANCE, true, "Oasis");
  assert.deepEqual(
    ACCENT_PRESETS.map((a) => a.name),
    ["Oasis Green", "Ocean Blue", "Purple", "Orange", "Rose", "Teal", "Indigo", "Graphite"],
  );
  for (const a of ACCENT_PRESETS) {
    assertReadable(withColours({ accent: a.light }, { accent: a.dark }), false, a.name);
    assertReadable(withColours({ accent: a.light }, { accent: a.dark }), true, a.name);
  }
  for (const key of ["bg", "surface", "nav"] as const) {
    for (const mode of ["light", "dark"] as const) {
      for (const p of COLOUR_PRESETS[key][mode]) {
        assertReadable(withColours({ [key]: p.hex }), mode === "dark", `${key} ${p.name}`);
      }
    }
  }
});

test("very light, very dark and clashing custom colours still give readable text", () => {
  const extremes: Colours[] = [
    { bg: "#FFFFFF", surface: "#FFFFFF", nav: "#FFFFFF", accent: "#FFFF00" },
    { bg: "#000000", surface: "#000000", nav: "#000000", accent: "#000080" },
    { bg: "#FFFFFF", surface: "#000000" },
    { bg: "#777777", surface: "#808080", nav: "#7F7F7F", accent: "#777777" },
    { accent: "#F2EFE6" }, // accent the same as the background
    { nav: "#0B0F12", accent: "#FF00FF" },
  ];
  for (const c of extremes) {
    assertReadable(withColours(c), false, JSON.stringify(c));
    assertReadable(withColours(c), true, JSON.stringify(c));
  }
});

test("success, warning and error stay distinguishable from each other and from the accent", () => {
  for (const dark of [false, true]) {
    for (const a of ACCENT_PRESETS) {
      const p = palette(withColours({ accent: a.light }, { accent: a.dark }, dark ? "dark" : "light"), dark);
      const set = new Set([p.ok, p.warn, p.crit]);
      assert.equal(set.size, 3);
      assert.notEqual(p.warn, p.accent);
      assert.notEqual(p.crit, p.accent);
    }
  }
});

test("light and dark colours are customised separately", () => {
  const a = withColours({ accent: "#BE123C" }, {}, "light");
  assert.equal(palette(a, false).accent, "#BE123C");
  assert.equal(palette({ ...a, mode: "dark" }, true).accent, OASIS.dark.accent);
  assert.equal(hasCustomColours(a, "light"), true);
  assert.equal(hasCustomColours(a, "dark"), false);
  const sys = { ...a, mode: "system" as const };
  assert.equal(palette(sys, false).accent, "#BE123C");
  assert.equal(palette(sys, true).accent, OASIS.dark.accent);
});

test("CSS variables are plain #RRGGBB values or known stacks; nothing else can be injected", () => {
  const vars = themeVariables(withColours({ accent: "#1D6FB8", nav: "#0B0F12" }), false);
  for (const k of ["--bg", "--fg", "--surface", "--surface2", "--line", "--muted", "--accent", "--on-accent", "--accent-text", "--focus", "--nav", "--nav-fg", "--nav-muted", "--nav-2", "--nav-line", "--ok", "--warn", "--crit"]) {
    assert.match(String(vars[k]), /^#[0-9A-F]{6}$/i, k);
  }
  assert.equal(vars["--font"], null, "the default font comes from the stylesheet");
  assert.equal(themeVariables({ ...DEFAULT_APPEARANCE, radius: "square" }, false)["--r"], "6px");
});
