import { afterEach, expect, test, vi } from "vitest";

vi.mock("./captcha/pow", () => ({
  solveCommentChallenge: vi.fn(),
}));

import {
  fetchComments,
  formatCommentError,
  getCommentCaptchaMode,
  isValidPostId,
  submitComment,
  verifyComment,
} from "./api";
import { solveCommentChallenge } from "./captcha/pow";

afterEach(() => {
  vi.restoreAllMocks();
  document.cookie = "csrftoken=; Max-Age=0; path=/";
});

test("isValidPostId accepts only positive safe integers", () => {
  expect(isValidPostId(1)).toBe(true);
  expect(isValidPostId(Number.MAX_SAFE_INTEGER)).toBe(true);
  expect(isValidPostId(0)).toBe(false);
  expect(isValidPostId(-3)).toBe(false);
  expect(isValidPostId(1.5)).toBe(false);
  expect(isValidPostId(Number.NaN)).toBe(false);
  expect(isValidPostId(Number.POSITIVE_INFINITY)).toBe(false);
  expect(isValidPostId(Number.MAX_SAFE_INTEGER + 1)).toBe(false);
});

test("formatCommentError returns Error message and falls back for TypeError or non-Error", () => {
  expect(formatCommentError(new Error("Check expired"))).toBe("Check expired");
  expect(formatCommentError(new TypeError("Failed to fetch"))).toBe("Please retry");
  expect(formatCommentError("boom")).toBe("Please retry");
  expect(formatCommentError(null)).toBe("Please retry");
});

test("fetchComments returns comments and handles HTTP, network, and abort errors", async () => {
  const errorLog = vi.spyOn(console, "error").mockImplementation(() => {});
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ comments: [{ id: 1 }] }))
    .mockResolvedValueOnce(new Response(null, { status: 500 }))
    .mockRejectedValueOnce(new Error("network down"));

  const controller = new AbortController();
  await expect(fetchComments(7, controller.signal)).resolves.toEqual([{ id: 1 }]);
  await expect(fetchComments(7, controller.signal)).resolves.toEqual([]);
  expect(errorLog).toHaveBeenLastCalledWith("[Comment]: fetch error", 500);

  await expect(fetchComments(7, controller.signal)).resolves.toEqual([]);
  expect(errorLog).toHaveBeenLastCalledWith("[Comment]: fetch error", expect.any(Error));

  errorLog.mockClear();
  const aborted = new AbortController();
  aborted.abort(new DOMException("Aborted", "AbortError"));
  fetchMock.mockRejectedValueOnce(aborted.signal.reason);
  await expect(fetchComments(7, aborted.signal)).resolves.toEqual([]);
  expect(errorLog).not.toHaveBeenCalled();
});

test("submitComment requires CSRF token and maps network and HTTP error statuses", async () => {
  const signal = new AbortController().signal;
  const fetchMock = vi.spyOn(globalThis, "fetch");

  await expect(submitComment(7, "hello", undefined, signal)).rejects.toThrow("Reload to retry");
  expect(fetchMock).not.toHaveBeenCalled();

  document.cookie = "csrftoken=csrf-123; path=/";

  fetchMock.mockResolvedValueOnce(new Response(null, { status: 201 }));
  await expect(
    submitComment(7, "hello", { token: "tok", nonce: 9, expiresAt: 1000 }, signal, 42),
  ).resolves.toBeUndefined();
  expect(fetchMock).toHaveBeenLastCalledWith(
    "/api/comment/browser/new",
    expect.objectContaining({
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": "csrf-123" },
      body: JSON.stringify({
        post_id: 7,
        content: "hello",
        reply_to_id: 42,
        token: "tok",
        nonce: 9,
      }),
    }),
  );

  const statusCases: Array<[number, string]> = [
    [401, "Reload to retry"],
    [403, "Reload to retry"],
    [404, "Reload to retry"],
    [409, "Check expired"],
    [429, "Try again soon"],
    [400, "Please retry"],
    [500, "Check if posted"],
    [503, "Check if posted"],
  ];
  for (const [status, message] of statusCases) {
    fetchMock.mockResolvedValueOnce(new Response(null, { status }));
    await expect(submitComment(7, "hello", undefined, signal)).rejects.toThrow(message);
  }

  fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await expect(submitComment(7, "hello", undefined, signal)).rejects.toThrow("Check if posted");
});

test("getCommentCaptchaMode validates supported modes and maps HTTP failures", async () => {
  const signal = new AbortController().signal;
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ mode: "pow" }))
    .mockResolvedValueOnce(Response.json({ mode: "none" }))
    .mockResolvedValueOnce(Response.json({ mode: "turnstile" }))
    .mockResolvedValueOnce(new Response(null, { status: 429 }));

  await expect(getCommentCaptchaMode(signal)).resolves.toBe("pow");
  expect(fetchMock).toHaveBeenLastCalledWith("/api/comment/browser/captcha", {
    signal,
    cache: "no-store",
  });
  await expect(getCommentCaptchaMode(signal)).resolves.toBe("none");
  await expect(getCommentCaptchaMode(signal)).rejects.toThrow("Can't verify");
  await expect(getCommentCaptchaMode(signal)).rejects.toThrow("Try again soon");
});

test("verifyComment adjusts expiry with server Date header and rejects expired challenges", async () => {
  document.cookie = "csrftoken=csrf-123; path=/";
  const signal = new AbortController().signal;
  const solveMock = vi.mocked(solveCommentChallenge);

  vi.spyOn(performance, "now").mockReturnValueOnce(1_000).mockReturnValueOnce(1_500);
  const serverEpochMs = Date.parse("2026-12-24T12:00:00Z");
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    new Response(
      JSON.stringify({
        token: "pow-tok",
        difficulty: 16,
        expires_at: serverEpochMs / 1000 + 60,
      }),
      {
        status: 200,
        headers: {
          "Content-Type": "application/json",
          Date: "Thu, 24 Dec 2026 12:00:00 GMT",
        },
      },
    ),
  );
  solveMock.mockResolvedValueOnce(777);

  await expect(verifyComment(7, signal)).resolves.toEqual({
    token: "pow-tok",
    nonce: 777,
    expiresAt: 61_000,
  });

  vi.spyOn(performance, "now").mockReturnValueOnce(2_000).mockReturnValueOnce(70_000);
  vi.spyOn(Date, "now").mockReturnValue(serverEpochMs);
  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({
      token: "expired-tok",
      difficulty: 16,
      expires_at: serverEpochMs / 1000 + 30,
    }),
  );
  solveMock.mockResolvedValueOnce(123);

  await expect(verifyComment(7, signal)).rejects.toThrow("Check expired");

  vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(new Response(null, { status: 429 }));
  await expect(verifyComment(7, signal)).rejects.toThrow("Try again soon");
});
