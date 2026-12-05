/**
 * HTTP client for the backend's local-folder routes. The session token is supplied
 * by the signed-in renderer and kept in memory only (ADR 0101).
 */

import { canonicalPath, validRelative } from "./rules";
import { isCount, isObject, isSha256 } from "./state";

export interface WireEvent {
  event_id: string;
  seq: number;
  op: "upsert" | "delete";
  path: string;
  sha256?: string;
  size?: number;
  content_base64?: string;
}

export interface EventResult {
  event_id: string;
  path: string;
  result: string;
  reason?: string;
  document_id?: string;
  /** For ``duplicate``: what happened when this event id was first processed. */
  first_result?: string;
}

/** One path the server has seen for a folder, including tombstones (``removed``). */
export interface InventoryItem {
  path: string; // NFC-normalised by the server
  state: string;
  sha256: string | null;
  last_seq: number | null;
}

export type SendOutcome =
  | { kind: "ok"; results: EventResult[] }
  | { kind: "retry"; reason: string } // offline, timeout, 5xx, 429
  | { kind: "auth" } // no or expired session
  | { kind: "gone" } // folder deleted or not ours
  | { kind: "invalid"; code: string }; // the batch itself was refused

export type InventoryOutcome =
  | { kind: "ok"; items: InventoryItem[] }
  | Exclude<SendOutcome, { kind: "ok" }>;

export interface FolderInfo {
  source_id: string;
  folder_id: string;
  name: string;
  shared_groups: string[];
}

export interface Owner {
  tenantId: string;
  userId: string;
}

export type DeleteOutcome = "deleted" | "retry" | "auth";

export interface Transport {
  send(sourceId: string, events: WireEvent[]): Promise<SendOutcome>;
  /** Every path the server holds for this folder (owner only). */
  inventory(sourceId: string): Promise<InventoryOutcome>;
  register(folderId: string, name: string, device: string): Promise<FolderInfo>;
  /** The signed-in account (tenant and user) this transport's session belongs to. */
  identity(): Promise<Owner>;
  /** Source ids of the folders the server says this account owns. */
  ownedSources(): Promise<string[]>;
  /** Remove the folder source on the server; 404 (already gone) counts as deleted. */
  deleteFolder(sourceId: string): Promise<DeleteOutcome>;
}

const ITEM_STATES = new Set(["active", "removed", "unsupported", "excluded", "too_large", "symlink"]);

/** The inventory, or null unless every entry is well formed: a partly valid list must not
 * decide what the server holds. */
export function parseInventory(body: unknown): InventoryItem[] | null {
  if (!Array.isArray(body)) return null;
  const items: InventoryItem[] = [];
  const seen = new Set<string>();
  for (const raw of body as unknown[]) {
    if (!isObject(raw)) return null;
    const { path, state, sha256, last_seq } = raw;
    if (typeof path !== "string" || !validRelative(path) || seen.has(canonicalPath(path))) return null;
    if (typeof state !== "string" || !ITEM_STATES.has(state)) return null;
    if (sha256 !== null && !isSha256(sha256)) return null;
    if (state === "active" && sha256 === null) return null;
    if (last_seq !== null && (!isCount(last_seq) || last_seq === Number.MAX_SAFE_INTEGER)) return null;
    seen.add(canonicalPath(path));
    items.push({ path, state, sha256, last_seq });
  }
  return items;
}

export class HttpTransport implements Transport {
  constructor(
    private readonly apiBase: string,
    private readonly token: () => string | null,
    private readonly timeoutMs = 30_000,
  ) {}

  private async call(path: string, init: RequestInit): Promise<Response> {
    const token = this.token();
    if (!token) throw new AuthMissing();
    return fetch(`${this.apiBase.replace(/\/+$/, "")}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(this.timeoutMs), // covers the body too, not only the headers
    });
  }

  private async refused(response: Response): Promise<Exclude<SendOutcome, { kind: "ok" }>> {
    if (response.status === 401) return { kind: "auth" };
    if (response.status === 404) return { kind: "gone" };
    if (response.status === 429 || response.status >= 500) {
      return { kind: "retry", reason: String(response.status) };
    }
    const body = (await response.json().catch(() => null)) as { error?: { code?: string } } | null;
    return { kind: "invalid", code: body?.error?.code ?? String(response.status) };
  }

  async send(sourceId: string, events: WireEvent[]): Promise<SendOutcome> {
    try {
      const response = await this.call(`/api/v1/local-folders/${sourceId}/events`, {
        method: "POST",
        body: JSON.stringify({ events }),
      });
      if (response.status !== 200) return await this.refused(response);
      // A reply lost or cut off here is retried with the same event ids.
      const body = (await response.json()) as { results: EventResult[] };
      return { kind: "ok", results: body.results };
    } catch (err) {
      if (err instanceof AuthMissing) return { kind: "auth" };
      return { kind: "retry", reason: err instanceof Error ? err.name : "network" };
    }
  }

  async inventory(sourceId: string): Promise<InventoryOutcome> {
    try {
      const response = await this.call(`/api/v1/local-folders/${sourceId}/items`, { method: "GET" });
      if (response.status !== 200) return await this.refused(response);
      const items = parseInventory(await response.json());
      return items ? { kind: "ok", items } : { kind: "invalid", code: "inventory_invalid" };
    } catch (err) {
      if (err instanceof AuthMissing) return { kind: "auth" };
      if (err instanceof SyntaxError) return { kind: "invalid", code: "inventory_invalid" };
      return { kind: "retry", reason: err instanceof Error ? err.name : "network" };
    }
  }

  async register(folderId: string, name: string, device: string): Promise<FolderInfo> {
    const response = await this.call("/api/v1/local-folders", {
      method: "POST",
      body: JSON.stringify({ folder_id: folderId, name, device }),
    });
    if (response.status !== 201) {
      const body = (await response.json().catch(() => null)) as { error?: { code?: string } } | null;
      throw new Error(body?.error?.code ?? `register failed (${response.status})`);
    }
    return (await response.json()) as FolderInfo;
  }

  async identity(): Promise<Owner> {
    const response = await this.call("/api/v1/me", { method: "GET" });
    if (response.status !== 200) throw new RequestFailed(`identity ${response.status}`);
    const body = (await response.json()) as { user_id: string; tenant: { id: string } };
    return { tenantId: body.tenant.id, userId: body.user_id };
  }

  async ownedSources(): Promise<string[]> {
    const response = await this.call("/api/v1/local-folders", { method: "GET" });
    if (response.status !== 200) throw new RequestFailed(`folders ${response.status}`);
    return ((await response.json()) as { source_id: string }[]).map((f) => f.source_id);
  }

  async deleteFolder(sourceId: string): Promise<DeleteOutcome> {
    let response: Response;
    try {
      response = await this.call(`/api/v1/local-folders/${sourceId}`, { method: "DELETE" });
    } catch (err) {
      return err instanceof AuthMissing ? "auth" : "retry";
    }
    if (response.status === 204 || response.status === 404) return "deleted";
    if (response.status === 401) return "auth";
    return "retry";
  }
}

export class AuthMissing extends Error {}

export class RequestFailed extends Error {}
