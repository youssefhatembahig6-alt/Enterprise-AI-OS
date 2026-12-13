/**
 * The only bridge between the shared React app and the desktop main process. The
 * renderer runs sandboxed with context isolation; it gets these few calls and nothing
 * from Node. The session token passes to the main process in memory only. A saved password
 * goes in and is never returned.
 */

import { contextBridge, ipcRenderer, type IpcRendererEvent } from "electron";
import type { SavedAccount, SavedAccounts, SavedSignIn } from "./accounts"; // types only: a sandboxed preload cannot load files

export interface DesktopFolder {
  folderId: string;
  sourceId: string | null;
  name: string;
  root: string;
  pendingRemoval?: boolean;
  removalError?: string | null;
  status: unknown;
}

const bridge = {
  version: 1,
  setSession: (token: string | null): Promise<void> => ipcRenderer.invoke("eaios:session", token),
  renewSession: (token: string): Promise<void> => ipcRenderer.invoke("eaios:renew-session", token),
  savedAccounts: (): Promise<SavedAccounts> => ipcRenderer.invoke("eaios:saved-accounts"),
  saveAccount: (account: Omit<SavedAccount, "id">, password: string): Promise<void> =>
    ipcRenderer.invoke("eaios:save-account", account, password),
  forgetAccount: (id: string): Promise<SavedAccounts> => ipcRenderer.invoke("eaios:forget-account", id),
  signInSaved: (id: string): Promise<SavedSignIn> => ipcRenderer.invoke("eaios:sign-in-saved", id),
  chooseFolder: (): Promise<string | null> => ipcRenderer.invoke("eaios:choose-folder"),
  addFolder: (root: string): Promise<DesktopFolder> => ipcRenderer.invoke("eaios:add-folder", root),
  removeFolder: (folderId: string, fromServer = false): Promise<DesktopFolder | null> =>
    ipcRenderer.invoke("eaios:remove-folder", folderId, fromServer),
  /** Asks the owner in a native dialog; false if they decline. */
  reapproveFolder: (folderId: string): Promise<boolean> => ipcRenderer.invoke("eaios:reapprove-folder", folderId),
  listFolders: (): Promise<DesktopFolder[]> => ipcRenderer.invoke("eaios:list-folders"),
  syncNow: (folderId: string): Promise<void> => ipcRenderer.invoke("eaios:sync-now", folderId),
  /** Google's consent page in the system browser; the main process checks the address. */
  openGoogleConsent: (url: string): Promise<boolean> => ipcRenderer.invoke("eaios:open-google-consent", url),
  onStatus: (listener: (status: unknown) => void): (() => void) => {
    const handler = (_: IpcRendererEvent, status: unknown) => listener(status);
    ipcRenderer.on("eaios:status", handler);
    return () => ipcRenderer.removeListener("eaios:status", handler);
  },
};

contextBridge.exposeInMainWorld("eaiosDesktop", bridge);
