import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";
import { APP_PAGE_EVENT } from "@/core/navigation/contracts";

import { oauthSession, type OAuthSession } from "./session";
import { buildLoginUrl } from "./url";

const selector = ".site-navbar__avatar-link";

const fallbackNodesMap = new WeakMap<HTMLElement, ChildNode[]>();
const appliedAvatarMap = new WeakMap<HTMLElement, string>();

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

function updateLinkDestination(
  link: HTMLAnchorElement,
  authenticated: boolean,
  doc: Document,
): void {
  if (authenticated) {
    link.setAttribute("href", "/user");
    return;
  }

  const location = doc.defaultView?.location;
  link.setAttribute("href", location ? buildLoginUrl(location) : "/login");
}

export function createNavbarAvatarBehavior(): Behavior {
  let unsubscribe: (() => void) | undefined;

  return {
    mount(root, { document: doc, signal }) {
      const links = queryAllIncludingRoot<HTMLAnchorElement>(root, selector).filter(
        (link) => !link.closest("[data-solid-island]"),
      );
      if (links.length === 0) {
        return;
      }

      let isAuthenticated = false;

      const applySession = (session: OAuthSession | null) => {
        if (signal.aborted) {
          return;
        }

        isAuthenticated = session !== null;
        for (const link of links) {
          if (!link.isConnected) {
            continue;
          }
          updateLinkDestination(link, isAuthenticated, doc);
          if (session?.avatar) {
            applyUserAvatar(link, session.avatar, session.name, doc, signal);
          } else {
            restoreDefaultAvatar(link);
          }
        }
      };

      const cached = oauthSession.readPreview();
      if (cached) {
        isAuthenticated = true;
        for (const link of links) {
          updateLinkDestination(link, true, doc);
          applyUserAvatar(link, cached.avatar, cached.name, doc, signal);
        }
      } else {
        for (const link of links) {
          updateLinkDestination(link, false, doc);
        }
      }

      unsubscribe?.();
      unsubscribe = oauthSession.subscribe(applySession);
      signal.addEventListener(
        "abort",
        () => {
          unsubscribe?.();
          unsubscribe = undefined;
        },
        { once: true },
      );

      doc.addEventListener(
        APP_PAGE_EVENT.afterSwap,
        () => {
          if (isAuthenticated) {
            return;
          }
          for (const link of links) {
            if (link.isConnected) {
              updateLinkDestination(link, false, doc);
            }
          }
        },
        { signal },
      );

      void oauthSession.load().then((session) => {
        if (signal.aborted || session === undefined) {
          return;
        }
        applySession(session);
      });
    },
    destroy() {
      unsubscribe?.();
      unsubscribe = undefined;
    },
  };
}

export default createNavbarAvatarBehavior;
