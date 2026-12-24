import workerPath from "./pow.worker?worker&url";

const SOLVE_TIMEOUT_MS = 24_000;

export interface CommentChallenge {
  token: string;
  difficulty: number;
  expires_at: number;
}

export async function solveCommentChallenge(challenge: CommentChallenge, signal: AbortSignal) {
  signal.throwIfAborted();
  if (
    typeof challenge.token !== "string" ||
    !/^[ -~]{1,512}$/.test(challenge.token) ||
    !Number.isInteger(challenge.difficulty) ||
    challenge.difficulty < 1 ||
    challenge.difficulty > 255
  ) {
    throw new Error("Invalid check");
  }

  const url = new URL(workerPath, import.meta.url);
  const bootstrap =
    url.origin === location.origin
      ? null
      : URL.createObjectURL(
          new Blob([`import ${JSON.stringify(url.href)};`], { type: "text/javascript" }),
        );

  let worker: Worker | undefined;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const result = Promise.withResolvers<number>();
  const abort = () => result.reject(signal.reason);

  try {
    worker = new Worker(bootstrap ?? url, { type: "module" });
    signal.addEventListener("abort", abort, { once: true });
    timer = setTimeout(() => result.reject(new Error("Check timed out")), SOLVE_TIMEOUT_MS);
    worker.onmessage = ({ data }: MessageEvent<number | null>) => {
      if (data === null) {
        result.reject(new Error("Check failed"));
      } else {
        result.resolve(data);
      }
    };
    worker.onerror = () => result.reject(new Error("Reload to retry"));
    worker.postMessage(challenge);

    return await result.promise;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
    worker?.terminate();
    if (bootstrap) {
      URL.revokeObjectURL(bootstrap);
    }
  }
}
