/**
 * An anchored popover: a button and the panel it opens. It stays inside the window (flips
 * and shifts), closes on Escape, on a press outside and on the button itself, and gives the
 * focus back to the button. The panel scrolls inside when there is little room. It is drawn at
 * the end of the app shell, so no scrolling or containing parent can cut or move it.
 */
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { place, type Placed } from "../popoverPlace";

export function Popover({
  label,
  trigger,
  className,
  panelClass = "",
  prefer = "below",
  title,
  disabled,
  panelLabel,
  children,
}: {
  /** The accessible name of the button. */
  label: string;
  trigger: ReactNode;
  className?: string;
  panelClass?: string;
  prefer?: "above" | "below";
  title?: string;
  disabled?: boolean;
  panelLabel: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState<Placed | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();

  const close = useCallback(() => {
    setOpen(false);
    button.current?.focus();
  }, []);

  const put = useCallback(() => {
    const a = button.current?.getBoundingClientRect();
    const box = panel.current;
    if (!a || !box) return;
    const rtl = getComputedStyle(box).direction === "rtl";
    const next = place(
      a,
      { width: box.offsetWidth, height: box.scrollHeight + 2 },
      { width: document.documentElement.clientWidth, height: window.innerHeight },
      prefer,
      rtl ? "right" : "left",
    );
    setAt((now) => (now && JSON.stringify(now) === JSON.stringify(next) ? now : next));
  }, [prefer]);

  // After every change while it is open: a line added to the page may have moved the button.
  useLayoutEffect(() => {
    if (open) put();
  });
  useLayoutEffect(() => {
    if (!open) setAt(null);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const scrolled = (e: Event) => {
      if (!(e.target instanceof Node && panel.current?.contains(e.target))) put();
    };
    window.addEventListener("resize", put);
    window.addEventListener("scroll", scrolled, true);
    return () => {
      window.removeEventListener("resize", put);
      window.removeEventListener("scroll", scrolled, true);
    };
  }, [open, put]);

  useEffect(() => {
    if (!open) return;
    const outside = (e: Event) => {
      const to = e.target as Node;
      if (!panel.current?.contains(to) && !button.current?.contains(to)) setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  // Focus goes into the panel once it has its place (a hidden element cannot take it).
  const placed = at !== null;
  useEffect(() => {
    if (!placed) return;
    const box = panel.current;
    (box?.querySelector<HTMLElement>("[data-autofocus]") ?? box)?.focus({ preventScroll: true });
  }, [placed]);

  const style: CSSProperties = at
    ? { left: at.left, top: at.top, bottom: at.bottom, maxHeight: at.maxHeight }
    : { visibility: "hidden", left: 0, top: 0 };

  return (
    <>
      <button
        ref={button}
        type="button"
        className={className}
        aria-label={label}
        title={title}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        disabled={disabled}
        onClick={() => (open ? close() : setOpen(true))}
      >
        {trigger}
      </button>
      {open ? createPortal(
        <div
          ref={panel}
          id={id}
          className={`pop ${panelClass}`}
          role="dialog"
          aria-label={panelLabel}
          tabIndex={-1}
          style={style}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              close();
            }
          }}
        >
          {children(close)}
        </div>,
        button.current?.closest(".eaios-shell") ?? document.body,
      ) : null}
    </>
  );
}
