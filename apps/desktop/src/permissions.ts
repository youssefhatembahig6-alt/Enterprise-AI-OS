/**
 * Web permissions for the app's window. Everything is refused except the microphone for
 * voice questions, and only for the app's own page asking for audio alone (no camera,
 * no screen). The recording goes to this organization's server, never elsewhere.
 */

export interface PermissionAsk {
  mediaTypes?: readonly string[];
  requestingUrl?: string;
}

export function allowPermission(permission: string, details: PermissionAsk, appPrefix: string): boolean {
  if (permission !== "media") return false;
  const types = details.mediaTypes ?? [];
  return types.length > 0 && types.every((t) => t === "audio") && (details.requestingUrl ?? "").startsWith(appPrefix);
}
