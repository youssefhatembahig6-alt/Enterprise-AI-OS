/** Only provider record pages. Public search results must never become an
 * arbitrary shell.openExternal capability for the renderer. */
export function evidenceLink(raw: unknown): string | null {
  if (typeof raw !== "string" || raw.length > 4096) return null;
  let url: URL;
  try { url = new URL(raw); } catch { return null; }
  if (url.protocol !== "https:" || url.username || url.password || url.port || url.hash) return null;
  const { hostname, pathname, search } = url;
  if (hostname === "docs.google.com" && /^\/document\/d\/[\w-]+\/edit$/.test(pathname)
      && (!search || /^\?tab=[\w.-]+$/.test(search))) return url.href;
  if (search) return null;
  if (/^[a-z0-9-]+\.atlassian\.net$/.test(hostname) && /^\/browse\/[A-Z][A-Z0-9]+-\d+$/.test(pathname)) return url.href;
  if (/^[a-z0-9-]+\.slack\.com$/.test(hostname) && /^\/archives\/[A-Z0-9]+\/p\d+$/.test(pathname)) return url.href;
  return null;
}
