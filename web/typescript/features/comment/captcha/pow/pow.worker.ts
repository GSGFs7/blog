import wasmUrl from "virtual:comment-pow";

import type { CommentChallenge } from "./index";

const BATCH_SIZE = 4096;
const NONCE_SPACE = 2 ** 32;

interface PowWasmExports {
  memory: WebAssembly.Memory;
  token_ptr(): number;
  init(tokenLen: number, difficulty: number): number;
  search(start: number, count: number): number;
}

async function loadWasmBytes(url: string) {
  if (url.startsWith("data:")) {
    const base64 = url.slice(url.indexOf(",") + 1);
    return Uint8Array.from(atob(base64), (ch) => ch.charCodeAt(0));
  }
  const response = await fetch(new URL(url, import.meta.url));
  if (!response.ok) {
    throw new Error("Failed to load PoW wasm");
  }
  return response.arrayBuffer();
}

async function createWasmSearch({ token, difficulty }: CommentChallenge) {
  const { instance } = await WebAssembly.instantiate(await loadWasmBytes(wasmUrl));
  const exports = instance.exports as unknown as PowWasmExports;
  const bytes = new TextEncoder().encode(token);
  new Uint8Array(exports.memory.buffer, exports.token_ptr(), bytes.length).set(bytes);
  if (exports.init(bytes.length, difficulty) !== 1) {
    throw new Error("Invalid comment challenge");
  }
  return (start: number, count: number) => {
    const nonce = exports.search(start, count);
    return nonce >= 0 ? nonce : undefined;
  };
}

self.addEventListener("message", async ({ data }: MessageEvent<CommentChallenge>) => {
  try {
    let search: (start: number, count: number) => number | undefined;
    try {
      search = await createWasmSearch(data);
    } catch {
      const { createJsSearch } = await import("./pow-js");
      search = createJsSearch(data);
    }

    for (let start = 0; start < NONCE_SPACE; start += BATCH_SIZE) {
      const nonce = search(start, BATCH_SIZE);
      if (nonce !== undefined) {
        self.postMessage(nonce);
        return;
      }
    }
    self.postMessage(null);
  } catch {
    self.postMessage(null);
  }
});
