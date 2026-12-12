"use server";

import { revalidatePath } from "next/cache";

import { encryptSecret } from "@/lib/crypto";
import { getStore } from "@/lib/store";

function keyBytes(): Buffer | null {
  const raw = process.env.SECRET_BOX_KEY;
  if (!raw) return null;
  const key = Buffer.from(raw, "base64");
  return key.length === 32 ? key : null;
}

export async function saveSecret(formData: FormData): Promise<void> {
  const name = String(formData.get("name") || "").trim();
  const value = String(formData.get("value") || "");
  const key = keyBytes();
  if (!name || !value || !key) {
    throw new Error("Set SECRET_BOX_KEY (base64, 32 bytes) and provide a name and value. See SETUP.md.");
  }
  await getStore().putSecret(name, encryptSecret(value, key));
  revalidatePath("/app/secrets");
}
