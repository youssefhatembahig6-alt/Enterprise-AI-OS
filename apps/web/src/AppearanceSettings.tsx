/** Settings › Appearance. One layout (Oasis); the employee chooses the mode, the density and
 * four colours per mode (accent, background, cards, sidebar and dock). Everything else is
 * derived in appearance.ts so text stays readable. Changes apply at once, without a reload. */

import { useEffect, useState, type CSSProperties } from "react";
import {
  ACCENT_PRESETS,
  cleanAppearance,
  COLOUR_PRESETS,
  contrastRatio,
  DEFAULT_APPEARANCE,
  FONTS,
  hasCustomColours,
  migrateLegacy,
  palette,
  parseHex,
  resolvedMode,
  systemPrefersDark,
  type Appearance,
  type ColourKey,
  type Density,
  type Mode,
  type Palette,
  type Radius,
} from "./appearance";
import { copyWhole } from "./clipboard";

type EditMode = "light" | "dark";

const ROWS: { key: ColourKey; label: string; hint: string }[] = [
  { key: "accent", label: "Accent", hint: "Buttons, the active dock item, links and citations" },
  { key: "bg", label: "Background", hint: "Behind everything" },
  { key: "surface", label: "Cards and surfaces", hint: "Answers, pages, panels and inputs" },
  { key: "nav", label: "Sidebar and dock", hint: "Conversations list and the floating dock" },
];

/** The worst contrast among the pairs people read, for the status line. */
function weakest(p: Palette): number {
  return Math.min(
    contrastRatio(p.fg, p.bg),
    contrastRatio(p.fg, p.surface),
    contrastRatio(p.muted, p.surface),
    contrastRatio(p.muted, p.surface2),
    contrastRatio(p.onAccent, p.accent),
    contrastRatio(p.accentText, p.surface),
    contrastRatio(p.navFg, p.nav),
    contrastRatio(p.navMuted, p.nav),
  );
}

/** A small live sample drawn with the palette being edited (styles through React, CSP-safe). */
function Preview({ p }: { p: Palette }) {
  const v = { background: p.bg, color: p.fg, borderColor: p.line } satisfies CSSProperties;
  return (
    <div className="ap-preview" style={v} aria-label={`Preview of the ${p.mode} colours`} role="img">
      <div className="ap-side" style={{ background: p.nav, color: p.navFg, borderColor: p.navLine }}>
        <span className="ap-new" style={{ background: p.accent, color: p.onAccent }}>
          + New chat
        </span>
        <span className="ap-row" style={{ background: p.nav2 }}>
          Q2 net sales
        </span>
        <span className="ap-row" style={{ color: p.navMuted }}>
          Expense policy
        </span>
      </div>
      <div className="ap-main">
        <span className="ap-q" style={{ background: p.accent, color: p.onAccent }}>
          What were net sales in Q2?
        </span>
        <div className="ap-card" style={{ background: p.surface, borderColor: p.line, color: p.fg }}>
          <span className="ap-chip" style={{ background: p.surface2, color: p.ok }}>
            ✓ Checked
          </span>
          <span>
            Net sales were USD 89.8M{" "}
            <span className="ap-cite" style={{ background: `color-mix(in srgb, ${p.accent} 15%, ${p.surface})`, color: p.accentText }}>
              1
            </span>
          </span>
          <small style={{ color: p.muted }}>Fulfilled orders, tax-exclusive</small>
        </div>
        <div className="ap-dock" style={{ background: p.nav, borderColor: p.navLine, color: p.navMuted }}>
          <span style={{ background: p.accent, color: p.onAccent }}>Ask</span>
          <span>Files</span>
          <span>Approvals</span>
        </div>
      </div>
    </div>
  );
}

/** One colour: curated swatches, a picker and a HEX field (validated before it applies). */
function ColourRow({
  label,
  hint,
  presets,
  value,
  chosen,
  onPick,
  onClear,
}: {
  label: string;
  hint: string;
  presets: { name: string; hex: string }[];
  value: string;
  chosen: boolean;
  onPick: (hex: string) => void;
  onClear: () => void;
}) {
  const [text, setText] = useState(value);
  const [invalid, setInvalid] = useState(false);
  useEffect(() => {
    setText(value);
    setInvalid(false);
  }, [value]);
  const id = `ap-${label.replace(/\W+/g, "-").toLowerCase()}`;
  const commit = () => {
    const hex = parseHex(text);
    if (!hex) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    if (hex !== value) onPick(hex);
    else setText(hex);
  };
  return (
    <div className="ap-colour" role="group" aria-labelledby={`${id}-l`}>
      <div className="ap-label">
        <b id={`${id}-l`}>{label}</b>
        <small className="muted">{chosen ? "Your colour" : hint}</small>
      </div>
      <div className="ap-pick">
        <div className="sw">
          {presets.map((p) => (
            <button
              key={p.hex}
              type="button"
              title={`${p.name} ${p.hex}`}
              aria-label={`${label}: ${p.name}`}
              aria-pressed={value.toUpperCase() === p.hex.toUpperCase()}
              style={{ background: p.hex }}
              onClick={() => onPick(p.hex.toUpperCase())}
            />
          ))}
        </div>
        <span className="swatch" style={{ background: value }} title="Choose any colour">
          <input type="color" aria-label={`${label}: choose any colour`} value={value.toLowerCase()} onChange={(e) => onPick(e.target.value.toUpperCase())} />
        </span>
        <input
          id={id}
          type="text"
          className="f mono ap-hex"
          aria-label={`${label}: hex colour`}
          aria-invalid={invalid}
          aria-describedby={invalid ? `${id}-err` : undefined}
          maxLength={7}
          spellCheck={false}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit();
            }
          }}
        />
        {chosen ? (
          <button type="button" className="btn sm" onClick={onClear} aria-label={`${label}: use the Oasis colour`}>
            Default
          </button>
        ) : null}
      </div>
      {invalid ? (
        <p id={`${id}-err`} className="ap-err" role="alert">
          Use a hex colour such as #2F7D5B.
        </p>
      ) : null}
    </div>
  );
}

export function AppearanceSettings({ appearance, onChange }: { appearance: Appearance; onChange: (next: Appearance) => void }) {
  const shown = resolvedMode(appearance, systemPrefersDark());
  const [editing, setEditing] = useState<EditMode>(shown);
  useEffect(() => setEditing(shown), [shown]);
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [message, setMessage] = useState<string | null>(null);

  const set = (patch: Partial<Appearance>) => onChange({ ...appearance, ...patch });
  const edited = palette({ ...appearance, mode: editing }, editing === "dark");
  const current = palette(appearance, systemPrefersDark());
  const colours = appearance.colours[editing];
  const setColour = (key: ColourKey, hex: string | null) => {
    const next = Object.fromEntries(Object.entries(colours).filter(([k]) => k !== key)) as typeof colours;
    if (hex) next[key] = hex;
    onChange({ ...appearance, colours: { ...appearance.colours, [editing]: next } });
  };
  const minimum = weakest(current);

  const copy = async () => {
    const ok = await copyWhole(JSON.stringify(appearance));
    setMessage(ok ? "Appearance copied. Paste it under Import on another device." : "Could not copy here.");
  };
  const applyImport = () => {
    try {
      const raw: unknown = JSON.parse(importText);
      const looksOld = Boolean(raw && typeof raw === "object" && ("skin" in raw || "custom" in raw || "theme" in raw));
      const next = looksOld ? migrateLegacy(raw) : cleanAppearance(raw);
      if (!next) throw new Error("bad");
      onChange(next);
      setImportOpen(false);
      setImportText("");
      setMessage("Appearance imported.");
    } catch {
      setMessage("That text is not an appearance copied from this app.");
    }
  };

  return (
    <>
      <section className="card">
        <h3>Appearance</h3>
        <div className="kv">
          <div id="ap-mode-l">Mode</div>
          <div className="seg" role="group" aria-labelledby="ap-mode-l">
            {(["light", "dark", "system"] as Mode[]).map((m) => (
              <button key={m} type="button" aria-pressed={appearance.mode === m} onClick={() => set({ mode: m })}>
                {m === "system" ? "System" : m === "light" ? "Light" : "Dark"}
              </button>
            ))}
          </div>
          <div id="ap-density-l">Density</div>
          <div className="seg" role="group" aria-labelledby="ap-density-l">
            {(["comfortable", "compact"] as Density[]).map((d) => (
              <button key={d} type="button" aria-pressed={appearance.density === d} onClick={() => set({ density: d })}>
                {d === "compact" ? "Compact" : "Comfortable"}
              </button>
            ))}
          </div>
        </div>
      </section>

      <section className="card ap-colours">
        <h3>
          Colours
          <span className="grow" />
          <span className="seg" role="group" aria-label="Colours for which mode">
            {(["light", "dark"] as EditMode[]).map((m) => (
              <button key={m} type="button" aria-pressed={editing === m} onClick={() => setEditing(m)}>
                {m === "light" ? "Light mode" : "Dark mode"}
              </button>
            ))}
          </span>
        </h3>
        {editing !== shown ? (
          <p className="muted small ap-note">
            You are editing the {editing} colours. They show when the app is in {editing} mode.
          </p>
        ) : null}
        <div className="ap-grid">
          <div className="ap-rows">
            {ROWS.map((row) => (
              <ColourRow
                key={`${editing}-${row.key}`}
                label={row.label}
                hint={row.hint}
                presets={row.key === "accent" ? ACCENT_PRESETS.map((a) => ({ name: a.name, hex: a[editing] })) : COLOUR_PRESETS[row.key][editing]}
                value={row.key === "accent" ? edited.accent : row.key === "bg" ? edited.bg : row.key === "surface" ? edited.surface : edited.nav}
                chosen={Boolean(colours[row.key])}
                onPick={(hex) => setColour(row.key, hex)}
                onClear={() => setColour(row.key, null)}
              />
            ))}
          </div>
          <Preview p={edited} />
        </div>
        <div className="row-btns ap-actions">
          <button
            type="button"
            className="btn"
            disabled={!hasCustomColours(appearance, editing)}
            onClick={() => {
              onChange({ ...appearance, colours: { ...appearance.colours, [editing]: {} } });
              setMessage(`The ${editing} colours are back to Oasis.`);
            }}
          >
            Reset {editing} colours to Oasis
          </button>
        </div>
        <p className="muted small" role="status">
          Text, borders, hover and focus colours follow your choices so everything stays readable.{" "}
          {minimum >= 4.5 ? <>All text meets WCAG AA (lowest contrast {minimum.toFixed(1)}:1).</> : <b>Some text is below 4.5:1 ({minimum.toFixed(1)}:1).</b>}
        </p>
      </section>

      <section className="card">
        <h3>Text and corners</h3>
        <div className="kv">
          <label htmlFor="ap-font">Font</label>
          <select id="ap-font" className="f ap-select" value={appearance.font} onChange={(e) => set({ font: e.target.value })}>
            {Object.entries(FONTS).map(([k, f]) => (
              <option key={k} value={k}>
                {f.name}
              </option>
            ))}
          </select>
          <label htmlFor="ap-radius">Corners</label>
          <select id="ap-radius" className="f ap-select" value={appearance.radius} onChange={(e) => set({ radius: e.target.value as Radius })}>
            <option value="default">Oasis (round)</option>
            <option value="square">Square</option>
            <option value="rounded">Slightly rounded</option>
            <option value="round">Extra round</option>
          </select>
          <div>Other devices</div>
          <div className="row-btns">
            <button type="button" className="btn" onClick={() => void copy()}>
              Copy appearance
            </button>
            <button type="button" className="btn" onClick={() => setImportOpen((o) => !o)} aria-expanded={importOpen}>
              Import
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                onChange(DEFAULT_APPEARANCE);
                setMessage("Everything is back to the Oasis defaults.");
              }}
            >
              Reset everything
            </button>
          </div>
        </div>
        {importOpen ? (
          <div className="import">
            <label className="l" htmlFor="impText">
              Paste an appearance copied from another device
            </label>
            <textarea id="impText" className="f mono" rows={3} spellCheck={false} value={importText} onChange={(e) => setImportText(e.target.value)} />
            <div className="row-btns">
              <button type="button" className="btn p" onClick={applyImport}>
                Apply
              </button>
              <button type="button" className="btn" onClick={() => setImportOpen(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : null}
        {message ? (
          <p className="muted small apnote" role="status">
            {message}
          </p>
        ) : null}
      </section>
    </>
  );
}
