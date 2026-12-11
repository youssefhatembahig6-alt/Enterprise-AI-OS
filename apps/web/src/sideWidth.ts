// Sidebar width: dragged by the handle on the sidebar's right edge (wide screens only; narrow
// ones use the drawer). A visual preference kept on this computer, never a token (ADR 0101).

export const SIDE_DEFAULT = 264;
export const SIDE_MIN = 200;
export const SIDE_MAX = 440;
/** Dragging the edge left of this many pixels hides the sidebar instead of shrinking it. */
export const SIDE_COLLAPSE = 140;
/** The chat canvas keeps at least this much room, so a wide sidebar never squeezes it away. */
export const CANVAS_MIN = 420;
/** The icon rail left of the sidebar. */
export const RAIL = 56;
/** Arrow keys on the focused handle move it by this much (Shift: by a large step). */
export const KEY_STEP = 16;
export const KEY_STEP_LARGE = 64;

const KEY = "eaios-sidebar-width";

/** The widest the sidebar may be in a window this wide (never below the minimum). */
export function maxWidth(windowWidth: number): number {
  return Math.max(SIDE_MIN, Math.min(SIDE_MAX, windowWidth - RAIL - CANVAS_MIN));
}

export function clampWidth(width: number, windowWidth: number): number {
  if (!Number.isFinite(width)) return SIDE_DEFAULT;
  return Math.round(Math.min(maxWidth(windowWidth), Math.max(SIDE_MIN, width)));
}

/** What a drag to this width means: hide the sidebar, or the width to show it at. */
export function dragTarget(width: number, windowWidth: number): { hide: true } | { hide: false; width: number } {
  if (width < SIDE_COLLAPSE) return { hide: true };
  return { hide: false, width: clampWidth(width, windowWidth) };
}

/** The new width after a key press on the focused handle, or null for keys it ignores. */
export function keyWidth(
  width: number,
  key: string,
  shift: boolean,
  windowWidth: number,
): number | null {
  const step = shift ? KEY_STEP_LARGE : KEY_STEP;
  switch (key) {
    case "ArrowLeft":
      return clampWidth(width - step, windowWidth);
    case "ArrowRight":
      return clampWidth(width + step, windowWidth);
    case "Home":
      return SIDE_MIN;
    case "End":
      return maxWidth(windowWidth);
    default:
      return null;
  }
}

/** A stored value, or the default when there is none or it is not a usable number. */
export function parseWidth(stored: string | null): number {
  if (stored === null) return SIDE_DEFAULT;
  const n = Number(stored);
  if (!Number.isFinite(n) || n < SIDE_MIN || n > SIDE_MAX) return SIDE_DEFAULT;
  return Math.round(n);
}

export function readWidth(): number {
  try {
    return parseWidth(window.localStorage.getItem(KEY));
  } catch {
    return SIDE_DEFAULT;
  }
}

export function writeWidth(width: number): void {
  try {
    if (width === SIDE_DEFAULT) window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, String(width));
  } catch {
    /* storage unavailable: the width lasts for this window only */
  }
}
