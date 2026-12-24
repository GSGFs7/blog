import { afterEach, beforeEach, expect, test, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getPasskeyAssertion: vi.fn(),
  isWebAuthnSupported: vi.fn(() => true),
  clearOauthSession: vi.fn(),
}));

vi.mock("./webauthn", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./webauthn")>()),
  getPasskeyAssertion: mocks.getPasskeyAssertion,
  isWebAuthnSupported: mocks.isWebAuthnSupported,
}));

vi.mock("./session", () => ({
  oauthSession: {
    clear: mocks.clearOauthSession,
  },
}));

import createPasskeyLoginBehavior from "./passkey-login.behavior";

let controller: AbortController;

beforeEach(() => {
  controller = new AbortController();
  mocks.getPasskeyAssertion.mockReset();
  mocks.isWebAuthnSupported.mockReturnValue(true);
  mocks.clearOauthSession.mockReset();
  document.body.innerHTML = "";
  document.cookie = "csrftoken=test-csrf-token";
});

afterEach(() => {
  controller.abort();
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

test("hides passkey container when WebAuthn is unsupported", () => {
  mocks.isWebAuthnSupported.mockReturnValue(false);
  document.body.innerHTML = `
    <div
      data-behavior="passkey-login"
      data-options-url="/login/admin/passkey/options"
      data-verify-url="/login/admin/passkey/verify"
    >
      <button type="button" data-passkey-button>Sign in</button>
    </div>
  `;

  createPasskeyLoginBehavior().mount(document.body, {
    document,
    signal: controller.signal,
  });

  const container = document.querySelector<HTMLElement>('[data-behavior="passkey-login"]')!;
  expect(container.hidden).toBe(true);
});

test("runs passkey login flow and shows server errors", async () => {
  document.body.innerHTML = `
    <div
      data-behavior="passkey-login"
      data-options-url="/login/admin/passkey/options"
      data-verify-url="/login/admin/passkey/verify"
      data-admin-next="/not-admin/"
    >
      <div class="flex flex-wrap items-center gap-2">
        <button type="button" disabled data-passkey-button aria-label="Sign in with passkey"></button>
      </div>
      <p data-passkey-error hidden></p>
    </div>
  `;

  mocks.getPasskeyAssertion.mockResolvedValue({
    id: "cred",
    rawId: "cred",
    type: "public-key",
    response: {
      clientDataJSON: "cd",
      authenticatorData: "ad",
      signature: "sig",
      userHandle: "MQ",
    },
  });

  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ options: { challenge: "abc" } }), { status: 200 }),
    )
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ error: "Passkey verification failed." }), {
        status: 400,
      }),
    );

  createPasskeyLoginBehavior().mount(document.body, {
    document,
    signal: controller.signal,
  });

  const button = document.querySelector<HTMLButtonElement>("[data-passkey-button]")!;
  const errorBox = document.querySelector<HTMLElement>("[data-passkey-error]")!;

  button.click();

  await vi.waitFor(() => {
    expect(errorBox.hidden).toBe(false);
    expect(errorBox.textContent).toContain("Passkey verification failed.");
  });

  expect(fetchMock).toHaveBeenCalledTimes(2);
  expect(mocks.getPasskeyAssertion).toHaveBeenCalledWith({ challenge: "abc" }, controller.signal);
  expect(button.disabled).toBe(false);
});

test("ignores abort errors when behavior unmounts during in-flight login", async () => {
  document.body.innerHTML = `
    <div
      data-behavior="passkey-login"
      data-options-url="/login/admin/passkey/options"
      data-verify-url="/login/admin/passkey/verify"
    >
      <button type="button" data-passkey-button>Sign in</button>
      <p data-passkey-error hidden></p>
    </div>
  `;

  vi.spyOn(globalThis, "fetch").mockImplementation(
    (_input, init) =>
      new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      }),
  );

  createPasskeyLoginBehavior().mount(document.body, {
    document,
    signal: controller.signal,
  });

  const button = document.querySelector<HTMLButtonElement>("[data-passkey-button]")!;
  const errorBox = document.querySelector<HTMLElement>("[data-passkey-error]")!;

  button.click();
  controller.abort();
  await Promise.resolve();
  await Promise.resolve();

  expect(errorBox.hidden).toBe(true);
  expect(errorBox.textContent).toBe("");
});
