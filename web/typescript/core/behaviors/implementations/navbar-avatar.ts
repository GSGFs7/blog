import { queryAllIncludingRoot } from "../dom";
import type { Behavior } from "../types";

const selector = ".site-navbar__avatar-link";
const oauthMeEndpoint = "/api/auth/oauth/me";
const cacheStorageKey = "site-navbar-avatar-v1";

interface OAuthMeResponse {
  name?: string;
  avatar?: string;
}

interface CachedAvatar {
  name: string;
  avatar: string;
}

const fallbackNodesMap = new WeakMap<HTMLElement, ChildNode[]>();
const appliedAvatarMap = new WeakMap<HTMLElement, string>();

function readCachedAvatar(): CachedAvatar | null {
  try {
    const raw = window.sessionStorage.getItem(cacheStorageKey);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<CachedAvatar>;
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
}

function writeCachedAvatar(value: CachedAvatar | null): void {
  try {
    if (value && value.avatar) {
      window.sessionStorage.setItem(cacheStorageKey, JSON.stringify(value));
    } else {
      window.sessionStorage.removeItem(cacheStorageKey);
    }
  } catch {
    // Ignore storage errors (private mode / quota).
  }
}

async function fetchOAuthMe(signal: AbortSignal): Promise<OAuthMeResponse | null | undefined> {
  try {
    const resp = await fetch(oauthMeEndpoint, {
      credentials: "same-origin",
      signal,
    });
    if (resp.status === 401 || resp.status === 403) {
      return null;
    }
    if (!resp.ok) {
      return undefined;
    }
    return (await resp.json()) as OAuthMeResponse;
  } catch {
    return undefined;
  }
}

function restoreDefaultAvatar(link: HTMLElement): void {
  const fallbackNodes = fallbackNodesMap.get(link);
  if (!fallbackNodes || !appliedAvatarMap.has(link)) {
    return;
  }
  appliedAvatarMap.delete(link);
  link.replaceChildren(...fallbackNodes);
}

function applyUserAvatar(
  link: HTMLElement,
  avatarUrl: string,
  name: string,
  doc: Document,
  signal: AbortSignal,
): void {
  if (appliedAvatarMap.get(link) === avatarUrl) {
    const existingImg = link.querySelector<HTMLImageElement>("img.site-navbar__avatar");
    if (existingImg) {
      existingImg.alt = name ? `${name}'s avatar` : "user's avatar";
      return;
    }
  }

  if (!fallbackNodesMap.has(link)) {
    fallbackNodesMap.set(link, Array.from(link.childNodes));
  }

  const img = doc.createElement("img");
  img.className = "site-navbar__avatar";
  img.src = avatarUrl;
  img.alt = name ? `${name}'s avatar` : "user's avatar";
  img.width = 40;
  img.height = 40;
  img.decoding = "async";

  img.addEventListener(
    "error",
    () => {
      if (img.parentNode === link) {
        restoreDefaultAvatar(link);
      }
    },
    { once: true, signal },
  );

  appliedAvatarMap.set(link, avatarUrl);
  link.replaceChildren(img);
}

export function createNavbarAvatarBehavior(): Behavior {
  return {
    mount(root, { document: doc, signal }) {
      const links = queryAllIncludingRoot<HTMLElement>(root, selector).filter(
        (link) => !link.closest("[data-solid-island]"),
      );
      if (links.length === 0) {
        return;
      }

      const cached = readCachedAvatar();
      if (cached) {
        for (const link of links) {
          applyUserAvatar(link, cached.avatar, cached.name, doc, signal);
        }
      }

      void fetchOAuthMe(signal).then((me) => {
        if (signal.aborted || me === undefined) {
          return;
        }
        const avatarUrl = typeof me?.avatar === "string" ? me.avatar.trim() : "";
        const name = typeof me?.name === "string" ? me.name.trim() : "";

        if (!avatarUrl) {
          writeCachedAvatar(null);
          for (const link of links) {
            if (link.isConnected) {
              restoreDefaultAvatar(link);
            }
          }
          return;
        }

        writeCachedAvatar({ name, avatar: avatarUrl });
        for (const link of links) {
          if (link.isConnected) {
            applyUserAvatar(link, avatarUrl, name, doc, signal);
          }
        }
      });
    },
  };
}
