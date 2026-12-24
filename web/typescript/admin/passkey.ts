import { getCsrfToken } from "@/core/http/csrf";
import {
  createPasskeyCredential,
  formatWebAuthnError,
  isWebAuthnSupported,
  type RegistrationOptionsJSON,
} from "@/features/auth/webauthn";

interface RegisterOptionsResponse {
  readonly options?: RegistrationOptionsJSON;
  readonly error?: string;
}

interface RegisterVerifyResponse {
  readonly redirect_url?: string;
  readonly error?: string;
}

function readCsrfToken(container: HTMLElement): string | null {
  const input = container.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]');
  return input?.value || getCsrfToken(container.ownerDocument);
}

async function postJson<T>(url: string, body: unknown, container: HTMLElement): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "application/json",
  };
  const csrfToken = readCsrfToken(container);
  if (csrfToken) {
    headers["X-CSRFToken"] = csrfToken;
  }

  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify(body),
  });

  const payload = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) {
    throw new Error(payload.error || "Passkey registration failed. Please try again.");
  }
  return payload;
}

export function mountAdminPasskeyRegister(container: HTMLElement): void {
  const form = container.querySelector<HTMLFormElement>("[data-passkey-form]");
  const nameInput = container.querySelector<HTMLInputElement>('input[name="name"]');
  const submitButton = container.querySelector<HTMLInputElement>("[data-passkey-submit]");
  const errorBox = container.querySelector<HTMLElement>("[data-passkey-error]");
  const optionsUrl = container.dataset.optionsUrl;
  const verifyUrl = container.dataset.verifyUrl;

  if (!form || !submitButton || !optionsUrl || !verifyUrl) {
    return;
  }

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

  if (!isWebAuthnSupported()) {
    submitButton.disabled = true;
    showError("This browser does not support passkeys.");
    return;
  }

  const defaultLabel = submitButton.value || "Register passkey";
  let busy = false;

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) {
      return;
    }

    busy = true;
    let navigating = false;
    clearError();
    submitButton.disabled = true;
    submitButton.value = "Waiting for passkey...";

    try {
      const optionsPayload = await postJson<RegisterOptionsResponse>(optionsUrl, {}, container);
      if (!optionsPayload.options) {
        throw new Error("Invalid passkey registration options.");
      }

      const credential = await createPasskeyCredential(optionsPayload.options);
      const verifyPayload = await postJson<RegisterVerifyResponse>(
        verifyUrl,
        {
          credential,
          name: nameInput?.value.trim() ?? "",
        },
        container,
      );
      if (!verifyPayload.redirect_url) {
        throw new Error("Missing redirect URL after passkey registration.");
      }

      navigating = true;
      window.location.assign(verifyPayload.redirect_url);
    } catch (error) {
      showError(formatWebAuthnError(error, "Passkey registration failed. Please try again."));
    } finally {
      if (!navigating) {
        busy = false;
        submitButton.disabled = false;
        submitButton.value = defaultLabel;
      }
    }
  });
  submitButton.disabled = false;
}
