import { createCipheriv, createDecipheriv, randomBytes } from "crypto";

/** AES-256-GCM, same layout as the host: base64(nonce || ciphertext || tag). */

export function encryptSecret(plaintext: string, key: Buffer, nonce?: Buffer): string {
  if (key.length !== 32) throw new Error("key must be 32 bytes");
  const iv = nonce ?? randomBytes(12);
  if (iv.length !== 12) throw new Error("nonce must be 12 bytes");
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const body = Buffer.concat([cipher.update(plaintext, "utf8"), cipher.final()]);
  const tag = cipher.getAuthTag();
  return Buffer.concat([iv, body, tag]).toString("base64");
}

export function decryptSecret(token: string, key: Buffer): string {
  const raw = Buffer.from(token, "base64");
  const iv = raw.subarray(0, 12);
  const tag = raw.subarray(raw.length - 16);
  const body = raw.subarray(12, raw.length - 16);
  const decipher = createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(body), decipher.final()]).toString("utf8");
}
