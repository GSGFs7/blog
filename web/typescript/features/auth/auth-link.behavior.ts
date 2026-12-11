import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";

import { oauthSession, type OAuthSession } from "./session";
import { buildLoginUrl } from "./url";

export function createAuthLinkBehavior(): Behavior {
  let unsubscribe: (() => void) | undefined;

  return {
    mount(root, { document: doc, signal }) {
      const links = queryAllIncludingRoot<HTMLAnchorElement>(root, "a").filter(
        (link) => !link.closest("[data-solid-island]"),
      );
      if (links.length === 0) {
        return;
      }

      const update = (authenticated: boolean, name = "") => {
        if (signal.aborted) {
          return;
        }
        const location = doc.defaultView?.location;
        const loginHref = location ? buildLoginUrl(location) : "/login";

        for (const link of links) {
          if (!link.isConnected) {
            continue;
          }

          if (authenticated) {
            link.setAttribute("href", "/user");
            link.textContent = name || link.dataset.authLabel || "Account";
          } else {
            link.setAttribute("href", loginHref);
            link.textContent = link.dataset.loginLabel || "Login";
          }
        }
      };

      const applySession = (session: OAuthSession | null) => {
        update(session !== null, session?.name ?? "");
      };

      const cached = oauthSession.readPreview();
      if (cached) {
        update(true, cached.name);
      } else {
        update(false);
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

export default createAuthLinkBehavior;
