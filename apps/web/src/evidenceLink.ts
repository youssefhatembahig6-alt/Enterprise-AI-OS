import { desktop } from "./desktop.js";
import { integrations } from "./integrations.js";

export type LinkResult = "opened" | "valid" | "changed" | "blocked" | "error" | "copied";

export async function checkLink(token: string, id: string, provider: string): Promise<LinkResult> {
  const bridge = desktop();
  const win = bridge || provider === "odoo" ? null : window.open("about:blank", "_blank");
  if (win) win.opener = null;
  let opened = false;
  try {
    const { state, url } = await integrations.recheck(token, id);
    if (state !== "valid") return "changed";
    if (!url) return "valid";
    if (!url.startsWith("https://")) return "blocked";
    if (provider === "google_docs" && !url.startsWith("https://docs.google.com/document/d/")) return "blocked";
    if (provider === "slack" && !/^https:\/\/[a-z0-9-]+\.slack\.com\/archives\//.test(url)) return "blocked";
    if (bridge) {
      if (provider === "web_search") {
        await navigator.clipboard.writeText(url);
        return "copied";
      }
      return await bridge.openEvidence?.(url) ? "opened" : "blocked";
    }
    if (!win || win.closed) return "blocked";
    win.location.replace(url);
    opened = true;
    return "opened";
  } catch {
    return "error";
  } finally {
    if (!opened) win?.close();
  }
}

export function linkMessage(result: LinkResult, ar = false): string {
  switch (result) {
    case "opened": return "";
    case "valid": return ar ? "السجل صالح وليس له رابط." : "Record verified. No link is available.";
    case "changed": return ar ? "تغير السجل أو صلاحية الوصول إليه." : "Access or content changed. Refresh the evidence.";
    case "copied": return ar ? "تم نسخ الرابط العام." : "Public link copied. Paste it in your browser.";
    case "blocked": return ar ? "تعذر فتح الرابط في المتصفح." : "Could not open this link. Check your browser settings.";
    case "error": return ar ? "تعذر التحقق من السجل. حاول مجددًا." : "Could not check the record. Try again.";
  }
}
