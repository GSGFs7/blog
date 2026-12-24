export interface CredentialDescriptorJSON {
  readonly type: PublicKeyCredentialType;
  readonly id: string;
  readonly transports?: AuthenticatorTransport[];
}

export interface RegistrationOptionsJSON {
  readonly rp: PublicKeyCredentialRpEntity;
  readonly user: {
    readonly id: string;
    readonly name: string;
    readonly displayName: string;
  };
  readonly challenge: string;
  readonly pubKeyCredParams: PublicKeyCredentialParameters[];
  readonly timeout?: number;
  readonly excludeCredentials?: CredentialDescriptorJSON[];
  readonly authenticatorSelection?: AuthenticatorSelectionCriteria;
  readonly attestation?: AttestationConveyancePreference;
}

export interface RegistrationCredentialJSON {
  readonly id: string;
  readonly rawId: string;
  readonly type: "public-key";
  readonly response: {
    readonly clientDataJSON: string;
    readonly attestationObject: string;
    readonly transports: string[];
  };
}

export interface AuthenticationOptionsJSON {
  readonly challenge: string;
  readonly rpId?: string;
  readonly timeout?: number;
  readonly allowCredentials?: CredentialDescriptorJSON[];
  readonly userVerification?: UserVerificationRequirement;
}

export interface AuthenticationCredentialJSON {
  readonly id: string;
  readonly rawId: string;
  readonly type: "public-key";
  readonly response: {
    readonly clientDataJSON: string;
    readonly authenticatorData: string;
    readonly signature: string;
    readonly userHandle: string | null;
  };
}

export function isWebAuthnSupported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.PublicKeyCredential !== "undefined" &&
    typeof navigator !== "undefined" &&
    typeof navigator.credentials?.create === "function" &&
    typeof navigator.credentials?.get === "function"
  );
}

export function bytesToBase64Url(input: ArrayBuffer | Uint8Array): string {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]!);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function base64UrlToBytes(value: string): Uint8Array<ArrayBuffer> {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/");
  const remainder = padded.length % 4;
  const normalized = remainder === 0 ? padded : padded + "=".repeat(4 - remainder);
  const binary = atob(normalized);
  const buffer = new ArrayBuffer(binary.length);
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export async function createPasskeyCredential(
  options: RegistrationOptionsJSON,
  signal?: AbortSignal,
): Promise<RegistrationCredentialJSON> {
  if (!isWebAuthnSupported()) {
    throw new Error("This browser does not support passkeys.");
  }

  const publicKey: PublicKeyCredentialCreationOptions = {
    rp: options.rp,
    user: {
      id: base64UrlToBytes(options.user.id),
      name: options.user.name,
      displayName: options.user.displayName,
    },
    challenge: base64UrlToBytes(options.challenge),
    pubKeyCredParams: options.pubKeyCredParams,
    timeout: options.timeout,
    excludeCredentials: options.excludeCredentials?.map((item) => ({
      type: item.type,
      id: base64UrlToBytes(item.id),
      transports: item.transports,
    })),
    authenticatorSelection: options.authenticatorSelection,
    attestation: options.attestation,
  };

  const credential = await navigator.credentials.create(
    signal ? { publicKey, signal } : { publicKey },
  );
  if (!(credential instanceof PublicKeyCredential)) {
    throw new Error("Passkey creation did not return a credential.");
  }

  const response = credential.response as AuthenticatorAttestationResponse;
  const transports = typeof response.getTransports === "function" ? response.getTransports() : [];

  return {
    id: credential.id,
    rawId: bytesToBase64Url(credential.rawId),
    type: "public-key",
    response: {
      clientDataJSON: bytesToBase64Url(response.clientDataJSON),
      attestationObject: bytesToBase64Url(response.attestationObject),
      transports,
    },
  };
}

export async function getPasskeyAssertion(
  options: AuthenticationOptionsJSON,
  signal?: AbortSignal,
): Promise<AuthenticationCredentialJSON> {
  if (!isWebAuthnSupported()) {
    throw new Error("This browser does not support passkeys.");
  }

  const publicKey: PublicKeyCredentialRequestOptions = {
    challenge: base64UrlToBytes(options.challenge),
    rpId: options.rpId,
    timeout: options.timeout,
    userVerification: options.userVerification,
    allowCredentials: options.allowCredentials?.map((item) => ({
      type: item.type,
      id: base64UrlToBytes(item.id),
      transports: item.transports,
    })),
  };

  const credential = await navigator.credentials.get(
    signal ? { publicKey, signal } : { publicKey },
  );
  if (!(credential instanceof PublicKeyCredential)) {
    throw new Error("Passkey authentication did not return a credential.");
  }

  const response = credential.response as AuthenticatorAssertionResponse;
  return {
    id: credential.id,
    rawId: bytesToBase64Url(credential.rawId),
    type: "public-key",
    response: {
      clientDataJSON: bytesToBase64Url(response.clientDataJSON),
      authenticatorData: bytesToBase64Url(response.authenticatorData),
      signature: bytesToBase64Url(response.signature),
      userHandle:
        response.userHandle && response.userHandle.byteLength > 0
          ? bytesToBase64Url(response.userHandle)
          : null,
    },
  };
}

export function formatWebAuthnError(error: unknown, fallback: string): string {
  if (error instanceof DOMException) {
    switch (error.name) {
      case "NotAllowedError":
        return "Passkey prompt was canceled or timed out.";
      case "InvalidStateError":
        return "This passkey is already registered on this device.";
      case "SecurityError":
        return "Passkeys require a secure context (HTTPS or localhost).";
      case "NotSupportedError":
        return "This browser or device does not support passkeys.";
      default:
        return error.message || fallback;
    }
  }
  if (error instanceof Error && error.message) {
    return error.message;
  }
  return fallback;
}
