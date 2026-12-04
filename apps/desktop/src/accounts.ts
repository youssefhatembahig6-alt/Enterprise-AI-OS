/**
 * Accounts the user chose to remember on this computer (ADR 0503).
 *
 * Passwords are encrypted with a key held by the operating system's password storage
 * (Electron ``safeStorage``) and are decrypted only here, to sign in. The renderer can save
 * a password and ask for a sign-in; it never gets a saved password back. Without protected
 * storage nothing is saved. An entry is used only with the API address it was saved for.
 */

import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";

export interface Vault {
  available(): boolean;
  encrypt(text: string): Buffer;
  decrypt(data: Buffer): string;
}

export interface SavedAccount {
  id: string;
  tenant: string;
  email: string;
  name: string;
}

export interface SavedAccounts {
  available: boolean;
  accounts: SavedAccount[];
}

export type SavedSignIn =
  | { ok: true; token: string }
  | { ok: false; code: "invalid_credentials" | "rate_limited" | "unreadable" | "unreachable" };

interface Entry extends SavedAccount {
  api: string;
  secret: string; // base64 of the encrypted password
}

const MAX_ACCOUNTS = 50;
const FIELDS = ["id", "tenant", "email", "name", "api", "secret"] as const;

function isEntry(value: unknown): value is Entry {
  if (typeof value !== "object" || value === null) return false;
  return FIELDS.every((field) => typeof (value as Record<string, unknown>)[field] === "string");
}

function field(value: unknown, max: number): string {
  if (typeof value !== "string" || !value || value.length > max) throw new Error("invalid_account");
  return value;
}

export class AccountStore {
  private operations: Promise<unknown> = Promise.resolve();

  constructor(
    private readonly opts: { file: string; apiBase: string; vault: Vault; fetch?: typeof fetch },
  ) {}

  private serial<T>(operation: () => Promise<T>): Promise<T> {
    const next = this.operations.then(operation);
    this.operations = next.catch(() => undefined);
    return next;
  }

  private async read(): Promise<Entry[]> {
    let text: string;
    try {
      text = await readFile(this.opts.file, "utf8");
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") return [];
      throw error; // unreadable is not empty: a later save must not drop the other accounts
    }
    try {
      const parsed: unknown = JSON.parse(text);
      return Array.isArray(parsed) ? parsed.filter(isEntry) : [];
    } catch {
      return [];
    }
  }

  private async write(entries: Entry[]): Promise<void> {
    await mkdir(path.dirname(this.opts.file), { recursive: true });
    const tmp = `${this.opts.file}.${randomUUID()}.tmp`;
    await writeFile(tmp, JSON.stringify(entries), { mode: 0o600 });
    await rename(tmp, this.opts.file);
  }

  private view(entries: Entry[]): SavedAccounts {
    const available = this.opts.vault.available();
    const accounts = available
      ? entries
          .filter((e) => e.api === this.opts.apiBase)
          .map(({ id, tenant, email, name }) => ({ id, tenant, email, name }))
      : [];
    return { available, accounts };
  }

  list(): Promise<SavedAccounts> {
    return this.serial(async () => this.view(await this.read()));
  }

  save(account: unknown, password: unknown): Promise<void> {
    return this.serial(async () => {
      const raw = (account ?? {}) as Record<string, unknown>;
      const tenant = field(raw.tenant, 63).toLowerCase();
      const email = field(raw.email, 320).toLowerCase();
      const name = field(raw.name, 320);
      const secret = field(password, 1024);
      if (!this.opts.vault.available()) throw new Error("storage_unavailable");
      const api = this.opts.apiBase;
      const entries = await this.read();
      const entry: Entry = {
        id: randomUUID(), tenant, email, name, api,
        secret: this.opts.vault.encrypt(secret).toString("base64"),
      };
      const at = entries.findIndex((e) => e.api === api && e.tenant === tenant && e.email === email);
      if (at >= 0) entries[at] = entry;
      else if (entries.length >= MAX_ACCOUNTS) throw new Error("too_many_accounts");
      else entries.push(entry);
      await this.write(entries);
    });
  }

  forget(id: unknown): Promise<SavedAccounts> {
    return this.serial(async () => {
      const entries = (await this.read()).filter((e) => e.id !== id);
      await this.write(entries);
      return this.view(entries);
    });
  }

  async signIn(id: unknown): Promise<SavedSignIn> {
    const entries = await this.serial(() => this.read());
    const entry = entries.find((e) => e.id === id && e.api === this.opts.apiBase);
    let password: string;
    try {
      if (!entry || !this.opts.vault.available()) return { ok: false, code: "unreadable" };
      password = this.opts.vault.decrypt(Buffer.from(entry.secret, "base64"));
    } catch {
      return { ok: false, code: "unreadable" }; // for example, the system's key was replaced
    }
    try {
      const response = await (this.opts.fetch ?? fetch)(`${this.opts.apiBase}/api/v1/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tenant: entry.tenant, email: entry.email, password }),
        redirect: "error", // never send the password on to another address
        signal: AbortSignal.timeout(30_000),
      });
      if (response.status === 401) return { ok: false, code: "invalid_credentials" };
      if (response.status === 429) return { ok: false, code: "rate_limited" };
      const body = response.ok ? ((await response.json()) as { access_token?: unknown }) : null;
      if (typeof body?.access_token === "string") return { ok: true, token: body.access_token };
    } catch {
      // reported below
    }
    return { ok: false, code: "unreachable" };
  }
}
