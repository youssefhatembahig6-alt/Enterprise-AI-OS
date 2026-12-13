/** Settings › Look, as on the prototype's Settings page: three skins, then mode, accent and
 * density. The app's earlier options (colour preset, custom colours, font, corners, copy and
 * import) stay under "More appearance options". */

import { useEffect, useState } from "react";
import {
  ACCENTS,
  cleanAppearance,
  contrastRatio,
  currentColors,
  DEFAULT_APPEARANCE,
  FONTS,
  SKIN_KEYS,
  SKINS,
  systemPrefersDark,
  THEMES,
  type Appearance,
  type Density,
  type Mode,
  type Radius,
  type Skin,
} from "./appearance";

/** The prototype's preview tile for a skin (.skin .pv). */
function SkinPreview({ skin }: { skin: Skin }) {
  const { bg, accent } = SKINS[skin].preview;
  return (
    <div className={`pv pv-${skin}`} style={{ background: bg }} aria-hidden>
      {skin === "atlas" ? (
        <>
          <span style={{ background: accent }} />
          <span />
        </>
      ) : skin === "oasis" ? (
        <span className="dock" style={{ background: accent }} />
      ) : (
        <span className="bar" style={{ borderBottomColor: accent }} />
      )}
    </div>
  );
}

export function AppearanceSettings({
  appearance,
  onChange,
}: {
  appearance: Appearance;
  onChange: (next: Appearance) => void;
}) {
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const c = currentColors(appearance, systemPrefersDark());
  const custom = appearance.custom[c.mode];
  const ratio = contrastRatio(c.bg, c.fg);
  const [bgText, setBgText] = useState(c.bg);
  const [fgText, setFgText] = useState(c.fg);
  useEffect(() => {
    setBgText(c.bg);
    setFgText(c.fg);
  }, [c.bg, c.fg]);

  const set = (patch: Partial<Appearance>) => onChange({ ...appearance, ...patch });
  const setColor = (key: "bg" | "fg", value: string): boolean => {
    if (!/^#[0-9a-fA-F]{6}$/.test(value)) return false;
    onChange({
      ...appearance,
      custom: { ...appearance.custom, [c.mode]: { ...appearance.custom[c.mode], [key]: value.toUpperCase() } },
    });
    return true;
  };
  const copy = async () => {
    const text = JSON.stringify(appearance);
    try {
      await navigator.clipboard.writeText(text);
      setMessage("Look copied. Paste it on another device with Import.");
    } catch {
      setImportOpen(true);
      setImportText(text);
      setMessage("Copy the text in the box.");
    }
  };
  const applyImport = () => {
    try {
      const raw: unknown = JSON.parse(importText);
      const skin = raw && typeof raw === "object" ? (raw as { skin?: unknown }).skin : undefined;
      const v = typeof skin === "string" && skin in SKINS ? cleanAppearance(raw) : null;
      if (!v) throw new Error("invalid");
      onChange(v);
      setImportOpen(false);
      setMessage("Look applied.");
    } catch {
      setMessage("That isn't a look copied from this page.");
    }
  };
  const swatches = SKINS[appearance.skin].swatches;
  const selectedSwatch = /^#/.test(appearance.accent) ? appearance.accent : appearance.accent === "theme" ? swatches[0] : null;

  return (
    <>
      <div className="card">
        <h3>Look</h3>
        <div className="skins" role="group" aria-label="Skin">
          {SKIN_KEYS.map((k) => (
            <button
              key={k}
              type="button"
              className="skin"
              aria-pressed={appearance.skin === k}
              // As in the prototype, a new skin starts from its own accent.
              onClick={() => set({ skin: k, accent: "theme" })}
            >
              <SkinPreview skin={k} />
              <b>{SKINS[k].name}</b>
              <small>{SKINS[k].description}</small>
            </button>
          ))}
        </div>
      </div>
      <div className="card">
        <div className="kv">
          <div id="lbl-mode">Mode</div>
          <div className="seg" role="group" aria-labelledby="lbl-mode">
            {(["light", "dark", "system"] as Mode[]).map((m) => (
              <button key={m} type="button" aria-pressed={appearance.mode === m} onClick={() => set({ mode: m })}>
                {m === "system" ? "System" : m === "light" ? "Light" : "Dark"}
              </button>
            ))}
          </div>
          <div id="lbl-accent">Accent</div>
          <div className="sw" role="group" aria-labelledby="lbl-accent">
            {swatches.map((a, i) => (
              <button
                key={a}
                type="button"
                aria-pressed={selectedSwatch === a}
                aria-label={i === 0 ? `Skin accent ${a}` : `Accent ${a}`}
                title={a}
                style={{ background: a }}
                onClick={() => set({ accent: i === 0 ? "theme" : a })}
              />
            ))}
          </div>
          <div id="lbl-density">Density</div>
          <div className="seg" role="group" aria-labelledby="lbl-density">
            {(["comfortable", "compact"] as Density[]).map((d) => (
              <button key={d} type="button" aria-pressed={appearance.density === d} onClick={() => set({ density: d })}>
                {d === "comfortable" ? "Comfortable" : "Compact"}
              </button>
            ))}
          </div>
        </div>
      </div>

      <details className="card more">
        <summary>More appearance options</summary>
        <div className="kv">
          <label htmlFor="ap-theme">Colour preset</label>
          <select
            id="ap-theme"
            className="f"
            value={appearance.theme}
            onChange={(e) => set({ theme: e.target.value, custom: { light: {}, dark: {} } })}
          >
            <option value="skin">The skin's own colours</option>
            {Object.entries(THEMES).map(([k, t]) => (
              <option key={k} value={k}>
                {t.name}
              </option>
            ))}
          </select>
          <label htmlFor="ap-accent">Named accent</label>
          <select id="ap-accent" className="f" value={appearance.accent in ACCENTS ? appearance.accent : ""} onChange={(e) => set({ accent: e.target.value })}>
            {appearance.accent in ACCENTS ? null : <option value="">Swatch {appearance.accent}</option>}
            {Object.entries(ACCENTS).map(([k, a]) => (
              <option key={k} value={k}>
                {a.name}
              </option>
            ))}
          </select>
          {(["bg", "fg"] as const).map((key) => (
            <div key={key} style={{ display: "contents" }}>
              <div>
                {key === "bg" ? "Background" : "Text colour"}
                <small className="muted block-small">{custom[key] ? `Custom for ${c.mode} mode` : `From the look, ${c.mode} mode`}</small>
              </div>
              <div className="colour">
                <span className="swatch" style={{ background: c[key] }}>
                  <input
                    type="color"
                    aria-label={key === "bg" ? "Pick background" : "Pick text colour"}
                    value={c[key].toLowerCase()}
                    onChange={(e) => setColor(key, e.target.value)}
                  />
                </span>
                <input
                  type="text"
                  className="f mono"
                  aria-label={key === "bg" ? "Background hex" : "Text colour hex"}
                  maxLength={7}
                  value={key === "bg" ? bgText : fgText}
                  onChange={(e) => (key === "bg" ? setBgText : setFgText)(e.target.value)}
                  onBlur={(e) => {
                    if (!setColor(key, e.target.value.trim())) {
                      setMessage("Use a hex colour like #0E1418.");
                      (key === "bg" ? setBgText : setFgText)(c[key]);
                    }
                  }}
                />
              </div>
            </div>
          ))}
          <label htmlFor="ap-font">Font</label>
          <select id="ap-font" className="f" value={appearance.font} onChange={(e) => set({ font: e.target.value })}>
            {Object.entries(FONTS).map(([k, f]) => (
              <option key={k} value={k}>
                {f.name}
              </option>
            ))}
          </select>
          <label htmlFor="ap-radius">Corners</label>
          <select id="ap-radius" className="f" value={appearance.radius} onChange={(e) => set({ radius: e.target.value as Radius })}>
            <option value="skin">Skin default</option>
            <option value="square">Square</option>
            <option value="rounded">Rounded</option>
            <option value="round">Extra round</option>
          </select>
          <div>Share a look</div>
          <div className="row-btns">
            <button type="button" className="btn" onClick={() => void copy()}>
              Copy look
            </button>
            <button type="button" className="btn" onClick={() => setImportOpen(true)}>
              Import look
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => {
                onChange(DEFAULT_APPEARANCE);
                setMessage("Appearance reset to Studio, light.");
              }}
            >
              Reset
            </button>
          </div>
        </div>
        {importOpen ? (
          <div className="import">
            <label className="l" htmlFor="impText">
              Paste a look you copied from another device
            </label>
            <textarea id="impText" className="f mono" rows={4} spellCheck={false} value={importText} onChange={(e) => setImportText(e.target.value)} />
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
      </details>
      <p className="muted small apnote" role="status">
        Changes apply instantly and are remembered on this device. Text contrast:{" "}
        <b>
          {ratio.toFixed(1)}:1{ratio < 4.5 ? " (too low to read comfortably)" : ""}
        </b>
        {message ? ` · ${message}` : ""}
      </p>
    </>
  );
}
