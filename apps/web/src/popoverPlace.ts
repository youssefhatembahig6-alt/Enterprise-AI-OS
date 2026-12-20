/** Where an anchored popover goes: the preferred side when it fits (otherwise the roomier
 * one), kept inside the window. Pure, so node:test covers it. */

export interface Anchor {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface Placed {
  left: number;
  /** Anchored from the top (below the button) or from the bottom (above it), so a list that
   * gets shorter while searching stays next to its button. */
  top?: number;
  bottom?: number;
  maxHeight: number;
  side: "above" | "below";
}

const GAP = 8;
const EDGE = 8;

export function place(
  anchor: Anchor,
  size: { width: number; height: number },
  screen: { width: number; height: number },
  prefer: "above" | "below",
  align: "left" | "right" = "left",
): Placed {
  const above = anchor.top - GAP - EDGE;
  const below = screen.height - anchor.bottom - GAP - EDGE;
  const first = prefer === "above" ? above : below;
  const other = prefer === "above" ? below : above;
  const flip = size.height > first && other > first;
  const side = flip === (prefer === "above") ? "below" : "above";
  const wanted = align === "left" ? anchor.left : anchor.right - size.width;
  const left = Math.max(EDGE, Math.min(wanted, screen.width - size.width - EDGE));
  const room = Math.max(120, side === "above" ? above : below);
  return side === "above"
    ? { left, bottom: screen.height - anchor.top + GAP, maxHeight: room, side }
    : { left, top: anchor.bottom + GAP, maxHeight: room, side };
}
