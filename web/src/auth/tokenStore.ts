/**
 * Where the session lives.
 *
 * - The access token is short-lived and only ever held in memory.
 * - The refresh token is kept in sessionStorage so a page reload does not sign the person out;
 *   it disappears when the tab closes. It is never put in localStorage.
 * - The device id (not a secret) is kept in localStorage so this browser keeps one device row.
 *
 * Browser storage can be blocked or throw; every access is guarded and the app still works
 * (the person simply signs in again after a reload).
 */

import type { TokenResponse } from "../api/types";

const REFRESH_KEY = "jarvis.refresh";
const DEVICE_KEY = "jarvis.device";

export interface Session {
  accessToken: string;
  accessExpiresAt: number; // epoch ms
  refreshToken: string;
}

function read(storage: () => Storage, key: string): string | null {
  try {
    return storage().getItem(key);
  } catch {
    return null;
  }
}

function write(storage: () => Storage, key: string, value: string | null): void {
  try {
    if (value === null) storage().removeItem(key);
    else storage().setItem(key, value);
  } catch {
    /* storage unavailable: keep going without persistence */
  }
}

export class TokenStore {
  private accessToken: string | null = null;
  private accessExpiresAt = 0;
  private refreshToken: string | null;

  constructor() {
    this.refreshToken = read(() => sessionStorage, REFRESH_KEY);
  }

  get access(): string | null {
    return this.accessToken;
  }

  /** True when the access token is missing or expires within `marginMs`. */
  accessIsStale(marginMs = 30_000, now = Date.now()): boolean {
    return this.accessToken === null || this.accessExpiresAt - now <= marginMs;
  }

  get refresh(): string | null {
    return this.refreshToken;
  }

  get hasSession(): boolean {
    return this.refreshToken !== null;
  }

  set(response: Pick<TokenResponse, "access_token" | "access_expires_at" | "refresh_token">): void {
    this.accessToken = response.access_token;
    this.accessExpiresAt = new Date(response.access_expires_at).getTime();
    this.refreshToken = response.refresh_token;
    write(() => sessionStorage, REFRESH_KEY, response.refresh_token);
  }

  clear(): void {
    this.accessToken = null;
    this.accessExpiresAt = 0;
    this.refreshToken = null;
    write(() => sessionStorage, REFRESH_KEY, null);
  }
}

/** A stable id for this browser, sent at login so the backend reuses one device row. */
export function browserDeviceId(): string {
  const existing = read(() => localStorage, DEVICE_KEY);
  if (existing && /^[0-9a-f-]{36}$/i.test(existing)) return existing;
  const fresh = crypto.randomUUID();
  write(() => localStorage, DEVICE_KEY, fresh);
  return fresh;
}
