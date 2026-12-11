import htmx from "htmx.org";
import "htmx-ext-head-support";
import "htmx-ext-preload";

import { getCsrfToken } from "@/core/http/csrf";

import { readPageProtocol, readSessionStorage, syncHtmxHistoryGeneration } from "../../contracts";
import { setupPageTransition } from "../../runtime";
import { setupHtmxPageLifecycle } from "./adapter";

// settings
htmx.config.includeIndicatorStyles = false;

declare global {
  interface Window {
    htmx: typeof htmx;
  }
}

// must match navigation protocol
const currentProtocol = readPageProtocol(document);
const sessionStorage = readSessionStorage(window);
if (sessionStorage) {
  syncHtmxHistoryGeneration(sessionStorage, currentProtocol);
}

// add plugin
setupHtmxPageLifecycle(document, { currentProtocol });
setupPageTransition(document);

document.body.addEventListener("htmx:configRequest", (event) => {
  const csrfToken = getCsrfToken(document);
  if (!csrfToken) {
    return;
  }

  const detail = (event as CustomEvent).detail;
  detail.headers["X-CSRFToken"] = csrfToken;
});

window.htmx = htmx;

// add a check
// avoid missing DOMContentLoaded event during dynamic loading
if (document.readyState !== "loading") {
  document.dispatchEvent(new Event("DOMContentLoaded"));
}
