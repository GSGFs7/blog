import { afterEach, describe, expect, test, vi } from "vitest";

import {
  base64UrlToBytes,
  bytesToBase64Url,
  createPasskeyCredential,
  formatWebAuthnError,
  getPasskeyAssertion,
} from "./webauthn";

class FakePublicKeyCredential {
  id: string;
  rawId: ArrayBuffer;
  type = "public-key";
  response: unknown;

  constructor(id: string, rawId: Uint8Array<ArrayBuffer>, response: unknown) {
    this.id = id;
    this.rawId = rawId.buffer.slice(rawId.byteOffset, rawId.byteOffset + rawId.byteLength);
    this.response = response;
  }
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("webauthn helpers", () => {
  test("round-trips base64url bytes without padding", () => {
    const input = new Uint8Array([0, 1, 250, 251, 252, 253, 254, 255]);
    const encoded = bytesToBase64Url(input);
    expect(encoded).not.toContain("+");
    expect(encoded).not.toContain("/");
    expect(encoded).not.toContain("=");
    expect(Array.from(base64UrlToBytes(encoded))).toEqual(Array.from(input));
  });

  test("createPasskeyCredential encodes attestation payload", async () => {
    const rawId = new Uint8Array([1, 2, 3, 4]);
    const clientData = new Uint8Array([10, 11]);
    const attestation = new Uint8Array([20, 21, 22]);

    vi.stubGlobal("PublicKeyCredential", FakePublicKeyCredential);
    const createMock = vi.fn().mockResolvedValue(
      new FakePublicKeyCredential(bytesToBase64Url(rawId), rawId, {
        clientDataJSON: clientData.buffer,
        attestationObject: attestation.buffer,
        getTransports: () => ["internal"],
      }),
    );
    Object.defineProperty(navigator, "credentials", {
      configurable: true,
      value: { create: createMock, get: vi.fn() },
    });

    const result = await createPasskeyCredential({
      rp: { id: "example.com", name: "Blog" },
      user: { id: bytesToBase64Url(new Uint8Array([42])), name: "admin", displayName: "Admin" },
      challenge: bytesToBase64Url(new Uint8Array([9, 8, 7])),
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
    });

    expect(createMock).toHaveBeenCalledOnce();
    expect(result.rawId).toBe(bytesToBase64Url(rawId));
    expect(result.response.clientDataJSON).toBe(bytesToBase64Url(clientData));
    expect(result.response.attestationObject).toBe(bytesToBase64Url(attestation));
    expect(result.response.transports).toEqual(["internal"]);
  });

  test("getPasskeyAssertion encodes assertion payload", async () => {
    const rawId = new Uint8Array([5, 6, 7]);
    const clientData = new Uint8Array([30, 31]);
    const authData = new Uint8Array([40, 41]);
    const signature = new Uint8Array([50, 51]);
    const userHandle = new Uint8Array([49]);

    vi.stubGlobal("PublicKeyCredential", FakePublicKeyCredential);
    const getMock = vi.fn().mockResolvedValue(
      new FakePublicKeyCredential(bytesToBase64Url(rawId), rawId, {
        clientDataJSON: clientData.buffer,
        authenticatorData: authData.buffer,
        signature: signature.buffer,
        userHandle: userHandle.buffer,
      }),
    );
    Object.defineProperty(navigator, "credentials", {
      configurable: true,
      value: { create: vi.fn(), get: getMock },
    });

    const result = await getPasskeyAssertion({
      challenge: bytesToBase64Url(new Uint8Array([1, 2, 3])),
      rpId: "example.com",
      userVerification: "required",
    });

    expect(getMock).toHaveBeenCalledOnce();
    expect(result.rawId).toBe(bytesToBase64Url(rawId));
    expect(result.response.authenticatorData).toBe(bytesToBase64Url(authData));
    expect(result.response.signature).toBe(bytesToBase64Url(signature));
    expect(result.response.userHandle).toBe(bytesToBase64Url(userHandle));
  });

  test("formats WebAuthn DOMException names", () => {
    expect(
      formatWebAuthnError(new DOMException("canceled", "NotAllowedError"), "fallback"),
    ).toContain("canceled");
    expect(formatWebAuthnError(new DOMException("dup", "InvalidStateError"), "fallback")).toContain(
      "already registered",
    );
  });
});
