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

  // Keep activeId valid when turns change (new turn appended or chat switched).
  useEffect(() => {
    if (turns.length === 0) {
      setActiveId(null);
      return;
    }
    const lastId = turns[turns.length - 1]?.id ?? null;
    setActiveId((current) =>
      current && turns.some((t) => t.id === current) ? current : lastId,
    );
  }, [turns]);

  // Scroll-spy: highlight the turn currently closest to the upper reading zone of .feed.
  useEffect(() => {
    if (!scrollContainer || turns.length < 2) return;
    let raf = 0;
    const syncActive = () => {
      raf = 0;
      const box = scrollContainer.getBoundingClientRect();
      // If scrolled near the bottom, highlight the last turn.
      if (scrollContainer.scrollHeight - scrollContainer.scrollTop - scrollContainer.clientHeight < 28) {
        const last = turns[turns.length - 1];
        if (last) setActiveId(last.id);
        return;
      }
      const anchor = box.top + Math.min(140, box.height * 0.28);
      let bestId = turns[0]?.id ?? null;
      if (!bestId) return;
      let bestDist = Number.POSITIVE_INFINITY;
      for (const t of turns) {
        const el = scrollContainer.querySelector<HTMLElement>(`[data-turn-id="${CSS.escape(t.id)}"]`);
        if (!el) continue;
        const top = el.getBoundingClientRect().top;
        const dist = top <= anchor ? anchor - top : (top - anchor) * 2.5;
        if (dist < bestDist) {
          bestDist = dist;
          bestId = t.id;
        }
      }
      setActiveId(bestId);
    };
    const onScroll = () => {
      if (!raf) raf = window.requestAnimationFrame(syncActive);
    };
    syncActive();
    scrollContainer.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    return () => {
      if (raf) window.cancelAnimationFrame(raf);
      scrollContainer.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, [scrollContainer, turns]);

  // Keep the active dot visible inside the scrollable rail on very long conversations.
  useEffect(() => {
    if (!activeId || !railRef.current) return;
    const btn = dotRefs.current.get(activeId);
    if (btn && typeof btn.scrollIntoView === "function") {
      btn.scrollIntoView({ block: "nearest" });
    }
  }, [activeId]);

  const jumpTo = useCallback(
    (turnId: string) => {
      setActiveId(turnId);
      if (!scrollContainer) return;
      const target = scrollContainer.querySelector<HTMLElement>(`[data-turn-id="${CSS.escape(turnId)}"]`);
      if (!target) return;
      target.scrollIntoView({
        behavior: prefersReducedMotion() ? "auto" : "smooth",
        block: "start",
      });
    },
    [scrollContainer],
  );

  const onKeyDown = useCallback(
    (index: number, e: ReactKeyboardEvent<HTMLButtonElement>) => {
      let nextIndex: number | null = null;
      if (e.key === "ArrowDown") nextIndex = Math.min(turns.length - 1, index + 1);
      else if (e.key === "ArrowUp") nextIndex = Math.max(0, index - 1);
      else if (e.key === "Home") nextIndex = 0;
      else if (e.key === "End") nextIndex = turns.length - 1;
      if (nextIndex === null || nextIndex === index) return;
      e.preventDefault();
      const target = turns[nextIndex];
      if (!target) return;
      dotRefs.current.get(target.id)?.focus();
      jumpTo(target.id);
    },
    [turns, jumpTo],
  );

  // Hide when there is insufficient conversation content to navigate.
  if (turns.length < 2) return null;

  const previewTurn = hoveredId ? turns.find((t) => t.id === hoveredId) ?? null : null;
  const previewTime = previewTurn ? formatClockTime(previewTurn.createdAt) : null;

  return (
    <nav className="turn-nav" dir="ltr" aria-label="Conversation turns">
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
          const time = formatClockTime(turn.createdAt);
          const label = `Question ${index + 1}${time ? ` (${time})` : ""}: ${previewText(turn.question)}`;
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
