import { queryAllIncludingRoot, type Behavior } from "@/core/behaviors";
import { getCsrfToken } from "@/core/http/csrf";

import { oauthSession } from "./session";
import {
  formatWebAuthnError,
  getPasskeyAssertion,
  isWebAuthnSupported,
  type AuthenticationOptionsJSON,
} from "./webauthn";

interface OptionsResponse {
  readonly options?: AuthenticationOptionsJSON;
  readonly redirect_url?: string;
  readonly error?: string;
}

interface VerifyResponse {
  readonly redirect_url?: string;
  readonly error?: string;
}

function readCsrfToken(doc: Document): string | null {
  const fromCookie = getCsrfToken(doc);
  if (fromCookie) {
    return fromCookie;
  }
  const input = doc.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]');
  return input?.value || null;
}

async function postJson<T>(
  url: string,
  body: unknown,
  doc: Document,
  signal: AbortSignal,
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const csrfToken = readCsrfToken(doc);
  if (csrfToken) {
    headers["X-CSRFToken"] = csrfToken;
  }

  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  const payload = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) {
    throw new Error(payload.error || "Passkey login failed. Please try again.");
  }
  return payload;
}

export function createPasskeyLoginBehavior(): Behavior {
  return {
    mount(root, { document: doc, signal }) {
      const containers = queryAllIncludingRoot<HTMLElement>(
        root,
        '[data-behavior~="passkey-login"]',
      );

      for (const container of containers) {
        if (container.closest("[data-solid-island]")) {
          continue;
        }

        if (!isWebAuthnSupported()) {
          container.hidden = true;
          continue;
        }

        const button = container.querySelector<HTMLButtonElement>("[data-passkey-button]");
        const label = container.querySelector<HTMLElement>("[data-passkey-label]");
        const errorBox = container.querySelector<HTMLElement>("[data-passkey-error]");
        const optionsUrl = container.dataset.optionsUrl;
        const verifyUrl = container.dataset.verifyUrl;
        const adminNext = container.dataset.adminNext ?? "";

        if (!button || !optionsUrl || !verifyUrl) {
          continue;
        }

        button.disabled = false;
        const defaultLabel = label?.textContent?.trim() || "Sign in with passkey";
        let busy = false;

        const showError = (message: string) => {
          if (!errorBox) {
            return;
          }
          errorBox.textContent = message;
          errorBox.hidden = false;
        };

        const clearError = () => {
          if (!errorBox) {
            return;
          }
          errorBox.textContent = "";
          errorBox.hidden = true;
        };

        button.addEventListener(
          "click",
          async () => {
            if (busy) {
              return;
            }

            busy = true;
            let navigating = false;
            clearError();
            button.disabled = true;
            button.setAttribute("aria-busy", "true");
            if (label) {
              label.textContent = "Waiting for passkey...";
            }

            try {
              const optionsPayload = await postJson<OptionsResponse>(
                optionsUrl,
                { admin_next: adminNext },
                doc,
                signal,
              );
              if (signal.aborted) {
                return;
              }
              if (optionsPayload.redirect_url) {
                navigating = true;
                oauthSession.clear();
                window.location.assign(optionsPayload.redirect_url);
                return;
              }
              if (!optionsPayload.options) {
                throw new Error("Invalid passkey login options.");
              }

              const credential = await getPasskeyAssertion(optionsPayload.options, signal);
              if (signal.aborted) {
                return;
              }
              const verifyPayload = await postJson<VerifyResponse>(
                verifyUrl,
                { credential },
                doc,
                signal,
              );
              if (signal.aborted) {
                return;
              }
              if (!verifyPayload.redirect_url) {
                throw new Error("Missing login redirect URL.");
              }

              navigating = true;
              oauthSession.clear();
              window.location.assign(verifyPayload.redirect_url);
            } catch (error) {
              if (signal.aborted) {
                return;
              }
              showError(
                formatWebAuthnError(error, "Passkey verification failed. Please try again."),
              );
            } finally {
              if (!navigating && !signal.aborted) {
                busy = false;
                button.disabled = false;
                button.removeAttribute("aria-busy");
                if (label) {
                  label.textContent = defaultLabel;
                }
              }
            }
          },
          { signal },
        );
      }
    },
  };
}

export default createPasskeyLoginBehavior;
