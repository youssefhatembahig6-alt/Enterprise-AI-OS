/**
 * Minimal vertical dot navigator on the physical right side of the chat area.
 * Each dot represents a user question / turn, styled strictly with the active
 * theme's --accent colour. Supports click-to-scroll, scroll-spy active tracking,
 * compact hover/focus previews with question text and time, keyboard navigation,
 * and reduced-motion preferences.
 */

import { useCallback, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import type { Turn } from "../chatState";
import { formatClockTime } from "../chatTime";
import { isArabic } from "./text";

function previewText(question: string): string {
  const flat = question.replace(/\s+/g, " ").trim();
  return flat.length > 72 ? `${flat.slice(0, 71)}…` : flat;
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export function TurnNavigator({
  turns,
  scrollContainer,
}: {
  turns: Turn[];
  scrollContainer: HTMLDivElement | null;
}) {
  const [activeId, setActiveId] = useState<string | null>(() => turns[turns.length - 1]?.id ?? null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const dotRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const railRef = useRef<HTMLDivElement | null>(null);

  // The streaming reducer replaces turns on each token. Rebind only for structural changes.
  const structure = JSON.stringify(turns.map(t => t.id));
  const targets = useRef(new Map<string, HTMLElement>());
  const ar = navigator.language.startsWith("ar") || isArabic(turns.at(-1)?.question ?? "");
  useEffect(() => {
    if (!scrollContainer) return;
    const elements = Array.from(scrollContainer.querySelectorAll<HTMLElement>("[data-turn-id]"));
    const nodes = new Map(elements.map(el => [el.dataset.turnId ?? "", el]));
    targets.current = nodes;
    if (nodes.size < 2) return;
    let raf = 0;
    let dirty = true;
    let offsets: number[] = [];
    const sync = () => {
      raf = 0;
      const { scrollTop, clientHeight, scrollHeight } = scrollContainer;
      if (dirty) {
        const origin = scrollContainer.getBoundingClientRect().top - scrollTop;
        offsets = elements.map(el => el.getBoundingClientRect().top - origin);
        dirty = false;
      }
      const anchor = scrollTop + Math.min(140, clientHeight * 0.28);
      // Stay on a long answer until the next question reaches the reading position.
      let lo = 0, hi = offsets.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if ((offsets[mid] ?? Infinity) <= anchor) lo = mid + 1;
        else hi = mid;
      }
      const bottom = scrollHeight - scrollTop - clientHeight < 28;
      const index = bottom ? elements.length - 1 : Math.max(0, lo - 1);
      setActiveId(elements[index]?.dataset.turnId ?? null);
    };
    const schedule = () => {
      if (!raf) raf = window.requestAnimationFrame(sync);
    };
    const observer = new ResizeObserver(() => {
      dirty = true;
      schedule();
    });
    observer.observe(scrollContainer);
    const thread = scrollContainer.querySelector(".feed-in");
    if (thread) {
      observer.observe(thread);
      for (const child of Array.from(thread.children)) observer.observe(child);
    }
    sync();
    scrollContainer.addEventListener("scroll", schedule, { passive: true });
    return () => {
      observer.disconnect();
      if (raf) window.cancelAnimationFrame(raf);
      scrollContainer.removeEventListener("scroll", schedule);
      nodes.clear();
    };
  }, [scrollContainer, structure]);

  useEffect(() => {
    const rail = railRef.current;
    const btn = activeId && dotRefs.current.get(activeId);
    if (!rail || !btn) return;
    const top = btn.getBoundingClientRect().top - rail.getBoundingClientRect().top;
    if (top < 0) rail.scrollTop += top;
    else if (top + btn.offsetHeight > rail.clientHeight) rail.scrollTop += top + btn.offsetHeight - rail.clientHeight;
  }, [activeId]);

  const jumpTo = useCallback((turnId: string) => {
    targets.current.get(turnId)?.scrollIntoView({
      behavior: prefersReducedMotion() ? "instant" : "smooth",
      block: "start",
    });
  }, []);

  const onKeyDown = useCallback(
    (index: number, e: ReactKeyboardEvent<HTMLButtonElement>) => {
      let nextIndex: number | null = null;
      if (e.key === "ArrowDown") nextIndex = Math.min(turns.length - 1, index + 1);
      else if (e.key === "ArrowUp") nextIndex = Math.max(0, index - 1);
      else if (e.key === "Home") nextIndex = 0;
      else if (e.key === "End") nextIndex = turns.length - 1;
      if (nextIndex === null) return;
      e.preventDefault();
      const target = turns[nextIndex];
      if (!target) return;
      dotRefs.current.get(target.id)?.focus({ preventScroll: true });
      jumpTo(target.id);
    },
    [turns, jumpTo],
  );

  // Hide when there is insufficient conversation content to navigate.
  if (turns.length < 2) return null;

  const previewTurn = hoveredId ? turns.find((t) => t.id === hoveredId) ?? null : null;
  const previewTime = previewTurn ? formatClockTime(previewTurn.createdAt, ar ? "ar" : undefined) : null;

  return (
    <nav className="turn-nav" dir="ltr" aria-label={ar ? "رسائل المحادثة" : "Conversation turns"}>
      {previewTurn ? (
        <div className="turn-nav-tip" role="tooltip" dir={isArabic(previewTurn.question) ? "rtl" : "ltr"}>
          <span className="turn-nav-tip-q">{previewText(previewTurn.question)}</span>
          {previewTime ? (
            <span className="turn-nav-tip-t" dir="ltr">
              {previewTime}
            </span>
          ) : null}
        </div>
      ) : null}
      <div className="turn-nav-rail" ref={railRef}>
        {turns.map((turn, index) => {
          const active = turn.id === activeId;
          const time = formatClockTime(turn.createdAt, ar ? "ar" : undefined);
          const label = `${ar ? "السؤال" : "Question"} ${index + 1}${time ? ` (${time})` : ""}: ${previewText(turn.question)}`;
          return (
            <button
              key={turn.id}
              ref={(el) => {
                if (el) dotRefs.current.set(turn.id, el);
                else dotRefs.current.delete(turn.id);
              }}
              type="button"
              className={`turn-dot${active ? " is-active" : ""}`}
              aria-label={label}
              aria-current={active ? "location" : undefined}
              onClick={() => jumpTo(turn.id)}
              onMouseEnter={() => setHoveredId(turn.id)}
              onMouseLeave={() => setHoveredId((c) => (c === turn.id ? null : c))}
              onFocus={() => setHoveredId(turn.id)}
              onBlur={() => setHoveredId((c) => (c === turn.id ? null : c))}
              onKeyDown={(e) => onKeyDown(index, e)}
            >
              <span className="turn-dot-mark" aria-hidden />
            </button>
          );
        })}
      </div>
    </nav>
  );
}
