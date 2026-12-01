import type { TokenStore } from "../auth/tokenStore";
import type { ErrorBody, TokenResponse } from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, details: unknown = null, requestId: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }

  get isNetwork(): boolean {
    return this.status === 0;
  }
}

export interface RequestOptions {
  query?: Record<string, string | number | boolean | undefined>;
  body?: unknown;
  formData?: FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** Send without credentials (login, refresh). */
  anonymous?: boolean;
  /** Sent as `Idempotency-Key`; reuse the same value when retrying the same action. */
  idempotencyKey?: string;
}

export interface ClientOptions {
  store: TokenStore;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  /** Called once when the session can no longer be refreshed. */
  onSessionExpired?: () => void;
}

export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

function buildUrl(base: string, path: string, query?: RequestOptions["query"]): string {
  const url = `${base}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined) params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `${url}?${text}` : url;
}

async function toError(response: Response): Promise<ApiError> {
  const requestId = response.headers.get("X-Request-ID");
  try {
    const parsed = (await response.json()) as { error?: Partial<ErrorBody> };
    const error = parsed.error;
    if (error && typeof error.code === "string") {
      return new ApiError(response.status, error.code, error.message ?? "Request failed.", error.details ?? null, error.request_id ?? requestId);
    }
  } catch {
    /* not JSON (for example a proxy error page) */
  }
  return new ApiError(response.status, `http_${response.status}`, `The server answered ${response.status}.`, null, requestId);
}

export class ApiClient {
  private readonly store: TokenStore;
  private readonly base: string;
  private readonly fetchImpl: typeof fetch;
  private readonly expiredListeners = new Set<() => void>();
  private refreshing: Promise<boolean> | null = null;

  constructor(options: ClientOptions) {
    this.store = options.store;
    this.base = options.baseUrl ?? "/api/v1";
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init));
    if (options.onSessionExpired) this.expiredListeners.add(options.onSessionExpired);
  }

  /** Subscribe to "the session can no longer be refreshed". Returns an unsubscribe function. */
  onExpired(listener: () => void): () => void {
    this.expiredListeners.add(listener);
    return () => {
      this.expiredListeners.delete(listener);
    };
  }

  get tokens(): TokenStore {
    return this.store;
  }

  async get<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("GET", path, options);
  }
  async post<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("POST", path, options);
  }
  async put<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("PUT", path, options);
  }
  async patch<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("PATCH", path, options);
  }
  async delete<T>(path: string, options: RequestOptions = {}): Promise<T> {
    return this.request<T>("DELETE", path, options);
  }

  async request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
    const response = await this.send(method, path, options);
    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  /** The raw response, for streams. Same authentication and refresh as `request`. */
  async open(method: string, path: string, options: RequestOptions = {}): Promise<Response> {
    return this.send(method, path, options);
  }

  private async send(method: string, path: string, options: RequestOptions): Promise<Response> {
    if (!options.anonymous && this.store.hasSession && this.store.accessIsStale()) {
      await this.refreshSession();
    }
    let response = await this.attempt(method, path, options);
    if (response.status === 401 && !options.anonymous && this.store.hasSession) {
      const error = await toError(response.clone());
      if (error.code === "unauthenticated" || error.code === "http_401") {
        if (await this.refreshSession()) {
          response = await this.attempt(method, path, options);
        }
      }
    }
    if (!response.ok) throw await toError(response);
    return response;
  }

  private async attempt(method: string, path: string, options: RequestOptions): Promise<Response> {
    const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
    let body: BodyInit | undefined;
    if (options.formData) {
      body = options.formData; // the browser sets the multipart boundary
    } else if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }
    if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
    if (!options.anonymous && this.store.access) headers.Authorization = `Bearer ${this.store.access}`;
    try {
      return await this.fetchImpl(buildUrl(this.base, path, options.query), {
        method,
        headers,
        body,
        signal: options.signal,
        credentials: "omit",
        cache: "no-store",
        referrerPolicy: "no-referrer",
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      throw new ApiError(0, "network_error", "Could not reach the server. Check your connection.");
    }
  }

  /**
   * Exchange the refresh token. The backend rotates it and revokes the whole session if an old
   * one is replayed, so concurrent callers must share a single request.
   */
  refreshSession(): Promise<boolean> {
    if (!this.refreshing) {
      this.refreshing = this.doRefresh().finally(() => {
        this.refreshing = null;
      });
    }
    return this.refreshing;
  }

  private async doRefresh(): Promise<boolean> {
    const token = this.store.refresh;
    if (!token) return false;
    let response: Response;
    try {
      response = await this.attempt("POST", "/auth/refresh", {
        anonymous: true,
        body: { refresh_token: token },
      });
    } catch {
      return false; // offline or similar: keep the session and let the caller fail on its own
    }
    if (response.ok) {
      this.store.set((await response.json()) as TokenResponse);
      return true;
    }
    if (response.status === 401 || response.status === 400) {
      this.store.clear();
      for (const listener of this.expiredListeners) listener();
    }
    return false;
  }
}
