/**
 * Copy text from the chat's selection menu. The desktop app refuses every web permission
 * (apps/desktop/src/main.ts), so ``navigator.clipboard`` fails there; the menu keeps the
 * selection alive (its mousedown is prevented), so the page's own copy command copies it
 * first. The async clipboard API is the fallback when that command is refused.
 */

export interface CopyEnv {
  /** ``document.execCommand("copy")``: copies the live selection; false when refused. */
  execCopy?: () => boolean;
  /** The selection's text right now (empty when it was lost). */
  selectedText?: () => string;
  writeText?: (text: string) => Promise<void>;
}

function browserEnv(): CopyEnv {
  return {
    execCopy: () => {
      try {
        return document.execCommand("copy");
      } catch {
        return false;
      }
    },
    selectedText: () => window.getSelection()?.toString() ?? "",
    writeText: navigator.clipboard ? (text) => navigator.clipboard.writeText(text) : undefined,
  };
}

/** True once ``text`` is on the clipboard. */
export async function copyText(text: string, env: CopyEnv = browserEnv()): Promise<boolean> {
  if (env.selectedText?.() === text && env.execCopy?.()) return true;
  if (!env.writeText) return false;
  try {
    await env.writeText(text);
    return true;
  } catch {
    return false;
  }
}

/** Copy a whole answer (no selection to reuse): a hidden text box is selected and copied,
 * which also works in the desktop app; the async clipboard API is the fallback. */
export async function copyWhole(text: string): Promise<boolean> {
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.select();
  try {
    if (document.execCommand("copy")) return true;
  } catch {
    /* refused: try the clipboard API */
  } finally {
    area.remove();
  }
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
