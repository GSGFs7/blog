import { afterEach, expect, test, vi } from "vitest";

import { solveCommentChallenge, type CommentChallenge } from "./index";

class FakeWorker {
  static instances: FakeWorker[] = [];
  onmessage: ((event: MessageEvent<number | null>) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  posted: CommentChallenge[] = [];
  terminated = false;

  constructor(_url: string | URL, _options?: WorkerOptions) {
    FakeWorker.instances.push(this);
  }

  postMessage(message: CommentChallenge) {
    this.posted.push(message);
  }

  terminate() {
    this.terminated = true;
  }
}

afterEach(() => {
  FakeWorker.instances = [];
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

test("rejects invalid challenges and already-aborted signals without spawning a worker", async () => {
  vi.stubGlobal("Worker", FakeWorker);

  const aborted = new AbortController();
  const reason = new Error("cancelled");
  aborted.abort(reason);
  await expect(
    solveCommentChallenge({ token: "ok", difficulty: 16, expires_at: 0 }, aborted.signal),
  ).rejects.toBe(reason);

  const signal = new AbortController().signal;
  const invalid: CommentChallenge[] = [
    { token: "", difficulty: 16, expires_at: 0 },
    { token: "中文", difficulty: 16, expires_at: 0 },
    { token: "a".repeat(513), difficulty: 16, expires_at: 0 },
    { token: "ok", difficulty: 0, expires_at: 0 },
    { token: "ok", difficulty: 256, expires_at: 0 },
    { token: "ok", difficulty: 16.5, expires_at: 0 },
  ];
  for (const challenge of invalid) {
    await expect(solveCommentChallenge(challenge, signal)).rejects.toThrow("Invalid check");
  }
  expect(FakeWorker.instances).toHaveLength(0);
});

test("resolves worker nonce and terminates worker on success, null result, and error", async () => {
  vi.stubGlobal("Worker", FakeWorker);
  const createUrl = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:pow-worker");
  const revokeUrl = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const challenge: CommentChallenge = { token: "pow-ok", difficulty: 16, expires_at: 0 };

  const okPromise = solveCommentChallenge(challenge, new AbortController().signal);
  const worker1 = FakeWorker.instances[0];
  expect(worker1.posted).toEqual([challenge]);
  worker1.onmessage?.({ data: 12345 } as MessageEvent<number>);
  await expect(okPromise).resolves.toBe(12345);
  expect(worker1.terminated).toBe(true);
  if (createUrl.mock.calls.length > 0) {
    expect(revokeUrl).toHaveBeenCalledWith("blob:pow-worker");
  }

  const nullPromise = solveCommentChallenge(challenge, new AbortController().signal);
  const worker2 = FakeWorker.instances[1];
  worker2.onmessage?.({ data: null } as MessageEvent<null>);
  await expect(nullPromise).rejects.toThrow("Check failed");
  expect(worker2.terminated).toBe(true);

  const errorPromise = solveCommentChallenge(challenge, new AbortController().signal);
  const worker3 = FakeWorker.instances[2];
  worker3.onerror?.(new Event("error"));
  await expect(errorPromise).rejects.toThrow("Reload to retry");
  expect(worker3.terminated).toBe(true);
});

test("terminates worker on timeout and mid-flight abort", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("Worker", FakeWorker);
  vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:pow-worker");
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
  const challenge: CommentChallenge = { token: "pow-slow", difficulty: 16, expires_at: 0 };

  const timedOut = solveCommentChallenge(challenge, new AbortController().signal);
  const worker1 = FakeWorker.instances[0];
  const timeoutCheck = expect(timedOut).rejects.toThrow("Check timed out");
  await vi.advanceTimersByTimeAsync(24_000);
  await timeoutCheck;
  expect(worker1.terminated).toBe(true);

  const controller = new AbortController();
  const aborted = solveCommentChallenge(challenge, controller.signal);
  const worker2 = FakeWorker.instances[1];
  const abortReason = new Error("user cancelled");
  controller.abort(abortReason);
  await expect(aborted).rejects.toBe(abortReason);
  expect(worker2.terminated).toBe(true);
});
