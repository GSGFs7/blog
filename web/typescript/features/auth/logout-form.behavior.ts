import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";

import { oauthSession } from "./session";

export function createLogoutFormBehavior(): Behavior {
  return {
    mount(root, { signal }) {
      const forms = queryAllIncludingRoot<HTMLFormElement>(root, "form");
      for (const form of forms) {
        if (form.closest("[data-solid-island]")) {
          continue;
        }

        form.addEventListener(
          "submit",
          () => {
            oauthSession.clear();
          },
          { signal },
        );
      }
    },
  };
}

export default createLogoutFormBehavior;
