import { afterEach, expect, test, vi } from "vitest";

import { solveCommentChallenge } from "./index";

afterEach(() => {
  vi.unstubAllGlobals();
});

test("finds the Python-compatible nonce when WebAssembly is unavailable inside the worker", async () => {
  const NativeWorker = Worker;
  vi.stubGlobal(
    "Worker",
    class extends NativeWorker {
      private readonly bootstrap: string;

      constructor(url: string | URL, options?: WorkerOptions) {
        const workerUrl = new URL(url, location.href).href;
        const bootstrap = URL.createObjectURL(
          new Blob([`import ${JSON.stringify(workerUrl)}; globalThis.WebAssembly = undefined;`], {
            type: "text/javascript",
          }),
        );
        super(bootstrap, options);
        this.bootstrap = bootstrap;
      }

      terminate() {
        super.terminate();
        URL.revokeObjectURL(this.bootstrap);
      }
    },
  );

  await expect(
    solveCommentChallenge(
      { token: "pow-test".repeat(35), difficulty: 20, expires_at: Date.now() / 1000 + 120 },
      new AbortController().signal,
    ),
  ).resolves.toBe(140533);
});
