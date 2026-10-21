/** Build a migration upload. A live key never belongs in this payload. */

const SECRET_KEYS = new Set(["api_key", "openai_api_key", "token", "authorization"]);

function scrub(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(scrub);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (SECRET_KEYS.has(key)) continue;
      out[key] = scrub(item);
    }
    return out;
  }
  return value;
}

export function migrationPayload(repo: string, raw: string): { repo: string; export: unknown } {
  const parsed: unknown = JSON.parse(raw);
  const cleaned = scrub(parsed);
  const text = JSON.stringify(cleaned);
  if (text.includes("sk-")) {
    throw new Error("The export still contains a secret value. Remove it before upload.");
  }
  return { repo, export: cleaned };
}
