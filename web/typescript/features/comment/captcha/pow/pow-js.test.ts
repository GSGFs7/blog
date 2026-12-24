import { expect, test } from "vitest";

import { createJsSearch } from "./pow-js";

async function digestBitsMatch(token: string, nonce: number, difficulty: number) {
  const prefix = new TextEncoder().encode(`blog-comment-pow-v1\0${token}`);
  const payload = new Uint8Array(prefix.length + 4);
  payload.set(prefix, 0);
  new DataView(payload.buffer).setUint32(prefix.length, nonce, false);

  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", payload));
  const fullBytes = Math.floor(difficulty / 8);
  const remBits = difficulty % 8;
  for (let i = 0; i < fullBytes; i++) {
    if (digest[i] !== 0) return false;
  }
  return remBits === 0 || digest[fullBytes] >>> (8 - remBits) === 0;
}

test("matches Web Crypto SHA-256 across single-block, boundary, and multi-block tokens", async () => {
  const tokenLengths = [1, 31, 32, 35, 40, 43, 44, 45, 95, 96, 120];
  const difficulty = 8;

  for (const length of tokenLengths) {
    const token = "a".repeat(length);
    const search = createJsSearch({ token, difficulty, expires_at: 0 });
    const nonce = search(0, 100_000);

    expect(nonce).toBeTypeOf("number");
    expect(await digestBitsMatch(token, nonce!, difficulty)).toBe(true);
    for (let prior = 0; prior < nonce!; prior++) {
      expect(await digestBitsMatch(token, prior, difficulty)).toBe(false);
    }
  }
});

test("matches Python-compatible vector with 20-bit difficulty", () => {
  const token = "pow-test".repeat(35);
  const search = createJsSearch({ token, difficulty: 20, expires_at: 0 });
  expect(search(140_000, 1_000)).toBe(140533);
});
