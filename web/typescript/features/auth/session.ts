// vanilla js OAuth state

import { getCsrfToken } from "@/core/http/csrf";

const OAUTH_ME_ENDPOINT = "/api/auth/oauth/me";
const OAUTH_LOGOUT_ENDPOINT = "/api/auth/oauth/logout";
const PREVIEW_STORAGE_KEY = "preview-strage-key-v1";

export interface OAuthSession {
  identity_id: number;
  guest_id: string;
  provider_key: string;
  user_id: string;
  name: string;
  email: string;
  avatar: string;
}

export interface OAuthSessionPreview {
  name: string;
  avatar: string;
}

export type OAuthSessionListener = (session: OAuthSession | null) => void;

export interface OAuthSessionStore {
  readonly current: OAuthSession | null;
  readonly loaded: boolean;
  readPreview(): OAuthSessionPreview | null;
  subscribe(listener: OAuthSessionListener): () => void;
  load(options?: { force?: boolean }): Promise<OAuthSession | null | undefined>;
  logout(): Promise<boolean>;
  clear(): void;
  reset(): void;
}

const previewStorage = {
  read(): OAuthSessionPreview | null {
    try {
      const raw = window.sessionStorage.getItem(PREVIEW_STORAGE_KEY);
      if (!raw) {
        return null;
      }

      const parsed = JSON.parse(raw) as Partial<OAuthSessionPreview>;
      if (typeof parsed.avatar !== "string" || !parsed.avatar.trim()) {
        return null;
      }

      return {
        name: typeof parsed.name === "string" ? parsed.name.trim() : "",
        avatar: parsed.avatar.trim(),
      };
    } catch {
      return null;
    }
  },
  write(value: OAuthSessionPreview | null): void {
    try {
      if (value && value.avatar) {
        window.sessionStorage.setItem(PREVIEW_STORAGE_KEY, JSON.stringify(value));
      } else {
        window.sessionStorage.removeItem(PREVIEW_STORAGE_KEY);
      }
    } catch {
      // Ignore storage errors (private mode / quota).
    }
  },
};

function normalizeSession(raw: unknown): OAuthSession | null {
  if (!raw || typeof raw !== "object") {
    return null;
  }

  const data = raw as Partial<OAuthSession>;
  return {
    identity_id: typeof data.identity_id === "number" ? data.identity_id : 0,
    guest_id: typeof data.guest_id === "string" ? data.guest_id : "",
    provider_key: typeof data.provider_key === "string" ? data.provider_key : "",
    user_id: typeof data.user_id === "string" ? data.user_id : "",
    name: typeof data.name === "string" ? data.name.trim() : "",
    email: typeof data.email === "string" ? data.email.trim() : "",
    avatar: typeof data.avatar === "string" ? data.avatar.trim() : "",
  };
}

// crate a new OAuth store.
// usually only one is enough (oauthSession).
export function createOAuthSessionStore(): OAuthSessionStore {
  let loaded = false;
  let current: OAuthSession | null = null;
  let inflight: Promise<OAuthSession | null | undefined> | undefined;
  const listeners = new Set<OAuthSessionListener>();

  const notify = (session: OAuthSession | null): void => {
    for (const listener of listeners) {
      try {
        listener(session);
      } catch (error) {
        console.error("[Auth] Session listener failed:", error);
      }
    }
  };

  const refreshVisible = (): void => {
    if (document.visibilityState === "visible") {
      void load({ force: true });
    }
  };

  const refreshRestored = (event: PageTransitionEvent): void => {
    if (event.persisted) {
      refreshVisible();
    }
  };

  const stopWatching = (): void => {
    document.removeEventListener("visibilitychange", refreshVisible);
    window.removeEventListener("pageshow", refreshRestored);
  };

  const subscribe = (listener: OAuthSessionListener): (() => void) => {
    if (listeners.size === 0) {
      // refresh state when tab switched.
      document.addEventListener("visibilitychange", refreshVisible);
      window.addEventListener("pageshow", refreshRestored);
    }

    listeners.add(listener);
    return () => {
      listeners.delete(listener);
      if (listeners.size === 0) {
        stopWatching();
      }
    };
  };

  const clear = (): void => {
    loaded = true;
    current = null;
    inflight = undefined;
    previewStorage.write(null);
    notify(null);
  };

  const load = async (
    options: { force?: boolean } = {},
  ): Promise<OAuthSession | null | undefined> => {
    if (inflight) {
      return inflight;
    }
    if (loaded && !options.force) {
      return current;
    }

    const request = (async (): Promise<OAuthSession | null | undefined> => {
      try {
        const resp = await fetch(OAUTH_ME_ENDPOINT, {
          credentials: "same-origin",
          cache: "no-store",
        });
        if (!resp.ok && resp.status !== 401 && resp.status !== 403) {
          return undefined;
        }

        return resp.ok ? normalizeSession(await resp.json()) : null;
      } catch {
        return undefined;
      }
    })().then((session) => {
      if (session === undefined || inflight !== request) {
        return undefined;
      }

      loaded = true;
      current = session;
      previewStorage.write(
        session && session.avatar ? { name: session.name, avatar: session.avatar } : null,
      );
      notify(session);
      return session;
    });

    inflight = request;
    try {
      return await request;
    } finally {
      if (inflight === request) {
        inflight = undefined;
      }
    }
  };

  const logout = async (): Promise<boolean> => {
    const csrfToken = getCsrfToken();
    const headers: Record<string, string> = {};
    if (csrfToken) {
      headers["X-CSRFToken"] = csrfToken;
    }

    try {
      const resp = await fetch(OAUTH_LOGOUT_ENDPOINT, {
        method: "POST",
        credentials: "same-origin",
        headers,
      });
      if (resp.ok || resp.status === 401 || resp.status === 403) {
        clear();
        return resp.ok || resp.status === 401;
      }
      return false;
    } catch {
      return false;
    }
  };

  const reset = (): void => {
    loaded = false;
    current = null;
    inflight = undefined;
    listeners.clear();
    stopWatching();
  };

  return {
    get current() {
      return current;
    },
    get loaded() {
      return loaded;
    },
    readPreview: previewStorage.read,
    subscribe,
    load,
    logout,
    clear,
    reset,
  };
}

export const oauthSession = createOAuthSessionStore();
