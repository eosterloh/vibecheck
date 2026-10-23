/** Read the eval host when EVALHOST_URL is set. Otherwise the dashboard uses its local file store. */

export async function fromHost<T>(path: string): Promise<T | null> {
  const base = process.env.EVALHOST_URL;
  if (!base) return null;
  try {
    const response = await fetch(`${base.replace(/\/$/, "")}${path}`, { cache: "no-store" });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}
