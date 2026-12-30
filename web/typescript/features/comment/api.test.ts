import { afterEach, expect, test, vi } from "vitest";

vi.mock("./captcha/pow", () => ({
  solveCommentChallenge: vi.fn(),
}));

import {
  fetchComments,
  getCommentCaptchaConfig,
  isValidPostId,
  submitComment,
  verifyComment,
} from "./api";
import { solveCommentChallenge } from "./captcha/pow";
import {
  CommentApiError,
  formatCommentError,
  isCommentApiError,
  toCommentApiError,
  type CommentApiErrorCode,
} from "./errors";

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

test("formatCommentError and toCommentApiError normalize errors", () => {
  const apiError = new CommentApiError("rate_limited", "Try again soon", { status: 429 });
  expect(isCommentApiError(apiError)).toBe(true);
  expect(toCommentApiError(apiError)).toBe(apiError);
  expect(formatCommentError(apiError)).toBe("Try again soon");
  expect(formatCommentError(new Error("Custom error"))).toBe("Custom error");
  expect(formatCommentError(new TypeError("Failed to fetch"))).toBe("Please retry");
  expect(formatCommentError("boom")).toBe("Please retry");
  expect(formatCommentError(null)).toBe("Please retry");

  const networkError = toCommentApiError(new TypeError("Failed to fetch"));
  expect(networkError.code).toBe("network");
  expect(networkError.message).toBe("Network error, retry");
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

test("submitComment requires CSRF token, returns created id, and classifies all backend codes", async () => {
  const signal = new AbortController().signal;
  const fetchMock = vi.spyOn(globalThis, "fetch");

  await expect(submitComment(7, "hello", undefined, signal)).rejects.toMatchObject({
    code: "csrf",
    status: 403,
  });
  expect(fetchMock).not.toHaveBeenCalled();

  document.cookie = "csrftoken=csrf-123; path=/";

  fetchMock.mockResolvedValueOnce(Response.json({ id: 99 }, { status: 201 }));
  await expect(
    submitComment(7, "hello", { token: "tok", nonce: 9, expiresAt: 1000 }, signal, 42),
  ).resolves.toEqual({ id: 99 });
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

  fetchMock.mockResolvedValueOnce(new Response(null, { status: 201 }));
  await expect(submitComment(7, "hello", undefined, signal)).resolves.toEqual({ id: null });

  fetchMock.mockResolvedValueOnce(Response.json(null, { status: 201 }));
  await expect(submitComment(7, "hello", undefined, signal)).resolves.toEqual({ id: null });

  const codeCases: Array<[number, CommentApiErrorCode]> = [
    [401, "not_authenticated"],
    [403, "comments_disabled"],
    [429, "rate_limited"],
    [404, "pow_disabled"],
    [404, "post_not_found"],
    [404, "reply_target_not_found"],
    [400, "captcha_required"],
    [400, "captcha_invalid"],
    [409, "captcha_consumed"],
    [400, "invalid_content"],
    [400, "content_too_complex"],
    [503, "captcha_unavailable"],
    [503, "renderer_unavailable"],
  ];
  for (const [status, code] of codeCases) {
    fetchMock.mockResolvedValueOnce(Response.json({ code, message: "msg" }, { status }));
    await expect(submitComment(7, "hello", undefined, signal)).rejects.toMatchObject({
      code,
      status,
    });
  }

  fetchMock.mockResolvedValueOnce(Response.json({ detail: "CSRF check Failed" }, { status: 403 }));
  await expect(submitComment(7, "hello", undefined, signal)).rejects.toMatchObject({
    code: "csrf",
    status: 403,
  });

  for (const status of [500, 502, 503, 504]) {
    fetchMock.mockResolvedValueOnce(new Response(null, { status }));
    await expect(submitComment(7, "hello", undefined, signal)).rejects.toMatchObject({
      code: "unknown_outcome",
      status,
      message: "Check if posted",
    });
  }

  fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await expect(submitComment(7, "hello", undefined, signal)).rejects.toMatchObject({
    code: "unknown_outcome",
    message: "Check if posted",
  });

  const aborted = new AbortController();
  aborted.abort(new DOMException("Aborted", "AbortError"));
  fetchMock.mockRejectedValueOnce(aborted.signal.reason);
  await expect(submitComment(7, "hello", undefined, aborted.signal)).rejects.toBe(
    aborted.signal.reason,
  );
});

test("getCommentCaptchaConfig returns full config and classifies failures", async () => {
  const signal = new AbortController().signal;
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      }),
    )
    .mockResolvedValueOnce(
      Response.json({
        mode: "turnstile",
        authenticated: false,
        allow_comments: false,
        allow_anonymous: false,
        turnstile_site_key: "site-key",
      }),
    )
    .mockResolvedValueOnce(
      Response.json({
        mode: "unknown",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
        turnstile_site_key: "",
      }),
    )
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: "false",
        allow_comments: true,
        allow_anonymous: false,
      }),
    )
    .mockResolvedValueOnce(
      Response.json({ code: "rate_limited", message: "Too many requests" }, { status: 429 }),
    )
    .mockRejectedValueOnce(new TypeError("Failed to fetch"));

  await expect(getCommentCaptchaConfig(signal)).resolves.toEqual({
    mode: "pow",
    authenticated: true,
    allow_comments: true,
    allow_anonymous: false,
    turnstile_site_key: "",
  });
  expect(fetchMock).toHaveBeenLastCalledWith("/api/comment/browser/captcha", {
    signal,
    cache: "no-store",
  });
  await expect(getCommentCaptchaConfig(signal)).resolves.toEqual({
    mode: "turnstile",
    authenticated: false,
    allow_comments: false,
    allow_anonymous: false,
    turnstile_site_key: "site-key",
  });
  await expect(getCommentCaptchaConfig(signal)).rejects.toMatchObject({
    code: "unsupported_mode",
  });
  await expect(getCommentCaptchaConfig(signal)).rejects.toMatchObject({
    code: "unknown",
  });
  await expect(getCommentCaptchaConfig(signal)).rejects.toMatchObject({
    code: "rate_limited",
    status: 429,
  });
  await expect(getCommentCaptchaConfig(signal)).rejects.toMatchObject({
    code: "network",
  });
});

test("preserves AbortError during response body parsing across browser API helpers", async () => {
  document.cookie = "csrftoken=csrf-123; path=/";
  const fetchMock = vi.spyOn(globalThis, "fetch");

  const abortOnErrorBody = new AbortController();
  const errorAbortReason = new DOMException("Aborted", "AbortError");
  const errorResponse = new Response(null, { status: 400 });
  vi.spyOn(errorResponse, "text").mockImplementation(async () => {
    abortOnErrorBody.abort(errorAbortReason);
    throw errorAbortReason;
  });
  fetchMock.mockResolvedValueOnce(errorResponse);
  await expect(submitComment(7, "hello", undefined, abortOnErrorBody.signal)).rejects.toBe(
    errorAbortReason,
  );

  const abortOnCreatedBody = new AbortController();
  const createdAbortReason = new DOMException("Aborted", "AbortError");
  const createdResponse = new Response(null, { status: 201 });
  vi.spyOn(createdResponse, "json").mockImplementation(async () => {
    abortOnCreatedBody.abort(createdAbortReason);
    throw createdAbortReason;
  });
  fetchMock.mockResolvedValueOnce(createdResponse);
  await expect(submitComment(7, "hello", undefined, abortOnCreatedBody.signal)).rejects.toBe(
    createdAbortReason,
  );

  const abortOnConfigBody = new AbortController();
  const configAbortReason = new DOMException("Aborted", "AbortError");
  const configResponse = new Response(null, { status: 200 });
  vi.spyOn(configResponse, "json").mockImplementation(async () => {
    abortOnConfigBody.abort(configAbortReason);
    throw configAbortReason;
  });
  fetchMock.mockResolvedValueOnce(configResponse);
  await expect(getCommentCaptchaConfig(abortOnConfigBody.signal)).rejects.toBe(configAbortReason);

  const abortOnChallengeBody = new AbortController();
  const challengeAbortReason = new DOMException("Aborted", "AbortError");
  const challengeResponse = new Response(null, { status: 200 });
  vi.spyOn(challengeResponse, "json").mockImplementation(async () => {
    abortOnChallengeBody.abort(challengeAbortReason);
    throw challengeAbortReason;
  });
  fetchMock.mockResolvedValueOnce(challengeResponse);
  await expect(verifyComment(7, abortOnChallengeBody.signal)).rejects.toBe(challengeAbortReason);
});

test("verifyComment adjusts expiry with server Date header and classifies challenge errors", async () => {
  const signal = new AbortController().signal;
  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "csrf",
    status: 403,
  });

  document.cookie = "csrftoken=csrf-123; path=/";
  const solveMock = vi.mocked(solveCommentChallenge);

  vi.spyOn(performance, "now").mockReturnValueOnce(1_000).mockReturnValueOnce(1_500);
  const serverEpochMs = Date.parse("2026-12-24T12:00:00Z");
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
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
  fetchMock.mockResolvedValueOnce(
    Response.json({
      token: "expired-tok",
      difficulty: 16,
      expires_at: serverEpochMs / 1000 + 30,
    }),
  );
  solveMock.mockResolvedValueOnce(123);

  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "captcha_consumed",
  });

  fetchMock
    .mockResolvedValueOnce(
      Response.json({ code: "pow_disabled", message: "PoW disabled" }, { status: 404 }),
    )
    .mockResolvedValueOnce(
      Response.json({ code: "comments_disabled", message: "Closed" }, { status: 403 }),
    )
    .mockResolvedValueOnce(
      Response.json({ code: "not_authenticated", message: "Not auth" }, { status: 401 }),
    )
    .mockResolvedValueOnce(new Response(null, { status: 429 }))
    .mockRejectedValueOnce(new TypeError("offline"));

  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "pow_disabled",
    status: 404,
  });
  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "comments_disabled",
    status: 403,
  });
  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "not_authenticated",
    status: 401,
  });
  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "rate_limited",
    status: 429,
  });
  await expect(verifyComment(7, signal)).rejects.toMatchObject({
    code: "network",
  });
});
