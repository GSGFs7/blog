import { createRoot, createSignal, flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    getCommentCaptchaConfig: vi.fn(),
    verifyComment: vi.fn(),
  };
});

import { getCommentCaptchaConfig, verifyComment, type CommentCaptchaConfig } from "../api";
import { CommentApiError } from "../errors";
import { useCommentCaptcha } from "./use-captcha";

const getConfigMock = vi.mocked(getCommentCaptchaConfig);
const verifyMock = vi.mocked(verifyComment);

let dispose: (() => void) | undefined;

afterEach(() => {
  dispose?.();
  dispose = undefined;
  vi.clearAllMocks();
  vi.useRealTimers();
});

function makeConfig(overrides: Partial<CommentCaptchaConfig> = {}): CommentCaptchaConfig {
  return {
    mode: "pow",
    authenticated: true,
    allow_comments: true,
    allow_anonymous: false,
    turnstile_site_key: "",
    ...overrides,
  };
}

function mountCaptcha(initial: {
  postId?: number | null;
  identityId?: number | null;
  active?: boolean;
  onUnauthenticated?: () => void;
}) {
  let setPostId!: (value: number | null) => void;
  let setIdentityId!: (value: number | null) => void;
  let setActive!: (value: boolean) => void;
  let captcha!: ReturnType<typeof useCommentCaptcha>;
  createRoot((cleanup) => {
    dispose = cleanup;
    const [postId, postSetter] = createSignal<number | null>(initial.postId ?? 7);
    const [identityId, identitySetter] = createSignal<number | null>(
      initial.identityId === undefined ? 1 : initial.identityId,
    );
    const [active, activeSetter] = createSignal(initial.active ?? true);
    setPostId = postSetter;
    setIdentityId = identitySetter;
    setActive = activeSetter;
    captcha = useCommentCaptcha({
      postId,
      identityId,
      active,
      onUnauthenticated: initial.onUnauthenticated,
    });
  });
  flush();
  return { captcha, setPostId, setIdentityId, setActive };
}

test("defers prefetch until active and supports anonymous prefetch", async () => {
  getConfigMock.mockResolvedValueOnce(
    makeConfig({ mode: "turnstile", authenticated: false, allow_comments: true }),
  );
  const { captcha, setActive } = mountCaptcha({
    postId: 7,
    identityId: null,
    active: false,
  });

  expect(getConfigMock).not.toHaveBeenCalled();
  expect(captcha.mode()).toBeUndefined();
  expect(captcha.allowComments()).toBeUndefined();

  setActive(true);
  flush();
  await vi.waitFor(() => expect(captcha.allowComments()).toBe(true));
  expect(getConfigMock).toHaveBeenCalledTimes(1);
  expect(captcha.error()).toBe("");
  expect(captcha.mode()).toBeUndefined();
});

test("allows immediate submission when captcha mode is none and authenticated", async () => {
  getConfigMock.mockResolvedValueOnce(makeConfig({ mode: "none" }));
  const { captcha } = mountCaptcha({ postId: 7, identityId: 1 });

  await vi.waitFor(() => expect(captcha.mode()).toBe("none"));
  expect(captcha.consumeProof()).toEqual({ ok: true, proof: undefined });
});

test("clears proof on expiry timer and rejects expired proof on consumeProof", async () => {
  vi.useFakeTimers();
  getConfigMock.mockResolvedValue(makeConfig({ mode: "pow" }));
  const now = performance.now();
  verifyMock.mockResolvedValueOnce({ token: "tok-1", nonce: 1, expiresAt: now + 5_000 });

  const { captcha } = mountCaptcha({ postId: 7, identityId: 1 });
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));
  expect(captcha.verified()).toBe(false);

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.verified()).toBe(true));

  await vi.advanceTimersByTimeAsync(5_000);
  flush();
  expect(captcha.verified()).toBe(false);

  verifyMock.mockResolvedValueOnce({
    token: "tok-expired",
    nonce: 2,
    expiresAt: performance.now() - 10,
  });
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.verified()).toBe(true));
  expect(captcha.consumeProof()).toEqual({ ok: false });
  flush();
  expect(captcha.verified()).toBe(false);
});

test("invalidates proof and reloads when postId or identityId changes", async () => {
  let firstConfigSignal!: AbortSignal;
  getConfigMock
    .mockImplementationOnce((signal) => {
      firstConfigSignal = signal;
      return new Promise<never>(() => {});
    })
    .mockResolvedValueOnce(makeConfig({ mode: "pow" }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow" }));

  let verifySignal!: AbortSignal;
  verifyMock
    .mockResolvedValueOnce({
      token: "tok-account-1",
      nonce: 1,
      expiresAt: performance.now() + 60_000,
    })
    .mockImplementationOnce((_postId, signal) => {
      verifySignal = signal;
      return new Promise(() => {});
    });

  const { captcha, setPostId, setIdentityId } = mountCaptcha({ postId: 1, identityId: 10 });
  expect(firstConfigSignal.aborted).toBe(false);

  setPostId(2);
  flush();
  expect(firstConfigSignal.aborted).toBe(true);
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.verified()).toBe(true));

  setIdentityId(20);
  flush();
  expect(captcha.verified()).toBe(false);
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));
  expect(getConfigMock).toHaveBeenCalledTimes(3);

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  flush();
  expect(captcha.verifying()).toBe(true);
  expect(verifySignal.aborted).toBe(false);

  setPostId(null);
  flush();
  expect(verifySignal.aborted).toBe(true);
  expect(captcha.verifying()).toBe(false);
  expect(captcha.mode()).toBeUndefined();
});

test("triggers onUnauthenticated when config reports authenticated=false or challenge returns 401", async () => {
  const onUnauthenticated = vi.fn();
  getConfigMock
    .mockResolvedValueOnce(makeConfig({ authenticated: false }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow", authenticated: true }));
  verifyMock.mockRejectedValueOnce(
    new CommentApiError("not_authenticated", "Sign in again", { status: 401 }),
  );

  const { captcha } = mountCaptcha({ postId: 7, identityId: 1, onUnauthenticated });
  await vi.waitFor(() => expect(onUnauthenticated).toHaveBeenCalledTimes(1));
  expect(captcha.authenticated()).toBe(false);

  await captcha.reload();
  flush();
  expect(captcha.mode()).toBe("pow");

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(onUnauthenticated).toHaveBeenCalledTimes(2));
  expect(captcha.verified()).toBe(false);
  expect(captcha.authenticated()).toBe(false);
  expect(captcha.errorCode()).toBe("not_authenticated");

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  expect(checkbox.checked).toBe(false);
  expect(verifyMock).toHaveBeenCalledTimes(1);
});

test("supports reloading after config error and auto-recovers on CSRF 403 or pow_disabled", async () => {
  const csrfReload = Promise.withResolvers<CommentCaptchaConfig>();
  getConfigMock
    .mockRejectedValueOnce(new CommentApiError("rate_limited", "Try again soon", { status: 429 }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow" }))
    .mockReturnValueOnce(csrfReload.promise)
    .mockResolvedValueOnce(makeConfig({ mode: "turnstile" }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow" }))
    .mockResolvedValueOnce(makeConfig({ mode: "none" }));

  verifyMock
    .mockRejectedValueOnce(new CommentApiError("csrf", "Security check expired", { status: 403 }))
    .mockRejectedValueOnce(
      new CommentApiError("pow_disabled", "Verification updated, retry", { status: 404 }),
    )
    .mockRejectedValueOnce(
      new CommentApiError("pow_disabled", "Verification updated, retry", { status: 404 }),
    );

  const { captcha } = mountCaptcha({ postId: 7, identityId: 1 });
  await vi.waitFor(() => expect(captcha.configFailed()).toBe(true));
  expect(captcha.error()).toBe("Try again soon");

  await captcha.reload();
  flush();
  expect(captcha.configFailed()).toBe(false);
  expect(captcha.error()).toBe("");
  expect(captcha.mode()).toBe("pow");

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.loading()).toBe(true));
  expect(captcha.error()).toBe("");

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  expect(checkbox.checked).toBe(false);
  expect(verifyMock).toHaveBeenCalledTimes(1);

  csrfReload.resolve(makeConfig({ mode: "pow" }));
  await vi.waitFor(() => expect(captcha.loading()).toBe(false));
  expect(captcha.error()).toBe("Security check refreshed, retry");

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.errorCode()).toBe("unsupported_mode"));

  await captcha.reload();
  flush();
  expect(captcha.mode()).toBe("pow");

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.mode()).toBe("none"));
  expect(captcha.error()).toBe("Verification updated, retry");
  expect(captcha.consumeProof()).toEqual({ ok: true, proof: undefined });
});

test("invalidates existing proof and rejects late verification during reload", async () => {
  const nextReload = Promise.withResolvers<CommentCaptchaConfig>();
  getConfigMock
    .mockResolvedValueOnce(makeConfig({ mode: "none" }))
    .mockReturnValueOnce(nextReload.promise);

  const { captcha } = mountCaptcha({ postId: 7, identityId: 1 });
  await vi.waitFor(() => expect(captcha.mode()).toBe("none"));

  const reloadPromise = captcha.reload();
  flush();
  expect(captcha.loading()).toBe(true);
  expect(captcha.consumeProof()).toEqual({ ok: false });

  nextReload.resolve(makeConfig({ mode: "pow" }));
  await reloadPromise;
  flush();
  expect(captcha.mode()).toBe("pow");
  expect(captcha.verified()).toBe(false);

  const staleVerify = Promise.withResolvers<Awaited<ReturnType<typeof verifyComment>>>();
  verifyMock.mockReturnValueOnce(staleVerify.promise);
  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  flush();
  expect(captcha.verifying()).toBe(true);

  getConfigMock.mockResolvedValueOnce(makeConfig({ mode: "pow" }));
  await captcha.reload();
  staleVerify.resolve({
    token: "stale-tok",
    nonce: 42,
    expiresAt: performance.now() + 60_000,
  });
  await Promise.resolve();
  flush();
  expect(captcha.verified()).toBe(false);
});

test("blocks verification when comments are disabled and handles invalid toggles", async () => {
  getConfigMock
    .mockResolvedValueOnce(makeConfig({ allow_comments: false }))
    .mockResolvedValueOnce(makeConfig({ mode: "turnstile", allow_comments: true }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow", allow_comments: true }));

  const { captcha, setPostId } = mountCaptcha({ postId: 0, identityId: 1 });
  await vi.waitFor(() => expect(captcha.allowComments()).toBe(false));

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  expect(checkbox.checked).toBe(false);
  expect(verifyMock).not.toHaveBeenCalled();

  await captcha.reload();
  flush();
  expect(captcha.errorCode()).toBe("unsupported_mode");

  setPostId(5);
  flush();
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));

  const pending = Promise.withResolvers<Awaited<ReturnType<typeof verifyComment>>>();
  verifyMock.mockReturnValueOnce(pending.promise);

  checkbox.checked = true;
  captcha.toggle(checkbox, true);
  expect(checkbox.checked).toBe(false);

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  flush();
  expect(captcha.verifying()).toBe(true);

  const duplicate = document.createElement("input");
  duplicate.type = "checkbox";
  duplicate.checked = true;
  captcha.toggle(duplicate, false);
  expect(duplicate.checked).toBe(false);
  expect(verifyMock).toHaveBeenCalledTimes(1);

  checkbox.checked = false;
  captcha.toggle(checkbox, false);
  flush();
  expect(captcha.verifying()).toBe(false);
});

test("reloads captcha config when captcha_required is reported during submission", async () => {
  getConfigMock
    .mockResolvedValueOnce(makeConfig({ mode: "none" }))
    .mockResolvedValueOnce(makeConfig({ mode: "pow" }));

  const { captcha } = mountCaptcha({ postId: 7, identityId: 1 });
  await vi.waitFor(() => expect(captcha.mode()).toBe("none"));

  expect(
    captcha.syncError(new CommentApiError("captcha_required", "Verify first", { status: 400 })),
  ).toBe(true);
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));
  expect(captcha.error()).toBe("Verify first");
});

test("clears proof and marks unauthenticated on logout without refetching config or clearing error", async () => {
  getConfigMock.mockResolvedValueOnce(makeConfig({ mode: "pow", authenticated: true }));
  verifyMock.mockResolvedValueOnce({
    token: "tok-logout",
    nonce: 42,
    expiresAt: performance.now() + 60_000,
  });

  const { captcha, setIdentityId } = mountCaptcha({ postId: 7, identityId: 1 });
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.verified()).toBe(true));

  captcha.syncError(new CommentApiError("not_authenticated", "Sign in again", { status: 401 }));
  setIdentityId(null);
  flush();

  expect(captcha.verified()).toBe(false);
  expect(captcha.authenticated()).toBe(false);
  expect(captcha.allowComments()).toBe(true);
  expect(captcha.errorCode()).toBe("not_authenticated");
  expect(getConfigMock).toHaveBeenCalledTimes(1);
});
