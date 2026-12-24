import { createRoot, createSignal, flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    getCommentCaptchaMode: vi.fn(),
    verifyComment: vi.fn(),
  };
});

import { getCommentCaptchaMode, verifyComment } from "../api";
import { useCommentCaptcha } from "./use-captcha";

const getModeMock = vi.mocked(getCommentCaptchaMode);
const verifyMock = vi.mocked(verifyComment);

let dispose: (() => void) | undefined;

afterEach(() => {
  dispose?.();
  dispose = undefined;
  vi.clearAllMocks();
  vi.useRealTimers();
});

function mountCaptcha(initialPostId: number | null) {
  let setPostId!: (value: number | null) => void;
  let captcha!: ReturnType<typeof useCommentCaptcha>;
  createRoot((cleanup) => {
    dispose = cleanup;
    const [postId, setter] = createSignal<number | null>(initialPostId);
    setPostId = setter;
    captcha = useCommentCaptcha(postId);
  });
  flush();
  return { captcha, setPostId };
}

test("allows immediate submission when captcha mode is none", async () => {
  getModeMock.mockResolvedValueOnce("none");
  const { captcha } = mountCaptcha(7);

  await vi.waitFor(() => expect(captcha.mode()).toBe("none"));
  expect(captcha.canSubmit()).toBe(true);
  expect(captcha.consumeProof()).toEqual({ ok: true, proof: undefined });
});

test("clears proof on expiry timer and rejects expired proof on consumeProof", async () => {
  vi.useFakeTimers();
  getModeMock.mockResolvedValue("pow");
  const now = performance.now();
  verifyMock.mockResolvedValueOnce({ token: "tok-1", nonce: 1, expiresAt: now + 5_000 });

  const { captcha } = mountCaptcha(7);
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));
  expect(captcha.canSubmit()).toBe(false);

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  await vi.waitFor(() => expect(captcha.verified()).toBe(true));
  expect(captcha.canSubmit()).toBe(true);

  await vi.advanceTimersByTimeAsync(5_000);
  flush();
  expect(captcha.verified()).toBe(false);
  expect(captcha.canSubmit()).toBe(false);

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

test("aborts in-flight requests and resets state when postId changes or becomes null", async () => {
  let modeSignal!: AbortSignal;
  getModeMock
    .mockImplementationOnce((signal) => {
      modeSignal = signal;
      return new Promise<never>(() => {});
    })
    .mockResolvedValueOnce("pow");

  let verifySignal!: AbortSignal;
  verifyMock.mockImplementationOnce((_postId, signal) => {
    verifySignal = signal;
    return new Promise(() => {});
  });

  const { captcha, setPostId } = mountCaptcha(1);
  expect(modeSignal.aborted).toBe(false);

  setPostId(2);
  flush();
  expect(modeSignal.aborted).toBe(true);
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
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

test("handles captcha mode load errors and invalid or disabled toggles", async () => {
  getModeMock.mockRejectedValueOnce(new Error("Try again soon"));
  const { captcha, setPostId } = mountCaptcha(0);

  await vi.waitFor(() => expect(captcha.error()).toBe("Try again soon"));
  expect(captcha.canSubmit()).toBe(false);

  const checkbox = document.createElement("input");
  checkbox.type = "checkbox";
  checkbox.checked = true;
  captcha.toggle(checkbox, true);
  expect(checkbox.checked).toBe(false);
  expect(verifyMock).not.toHaveBeenCalled();

  checkbox.checked = true;
  captcha.toggle(checkbox, false);
  flush();
  expect(checkbox.checked).toBe(false);
  expect(captcha.error()).toBe("Reload to retry");
  expect(verifyMock).not.toHaveBeenCalled();

  getModeMock.mockResolvedValueOnce("pow");
  const pending = Promise.withResolvers<Awaited<ReturnType<typeof verifyComment>>>();
  verifyMock.mockReturnValueOnce(pending.promise);
  setPostId(5);
  flush();
  await vi.waitFor(() => expect(captcha.mode()).toBe("pow"));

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
