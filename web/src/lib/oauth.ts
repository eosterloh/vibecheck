export function authorizeUrl(origin: string): string | null {
  const clientId = process.env.GITHUB_CLIENT_ID;
  if (!clientId) return null;
  const url = new URL("https://github.com/login/oauth/authorize");
  url.searchParams.set("client_id", clientId);
  url.searchParams.set("redirect_uri", `${origin.replace(/\/$/, "")}/api/auth/callback`);
  url.searchParams.set("scope", "read:user");
  return url.toString();
}

export function oauthConfigured(): boolean {
  return Boolean(process.env.GITHUB_CLIENT_ID && process.env.GITHUB_CLIENT_SECRET);
}

type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export async function exchangeCode(code: string, fetchImpl: FetchLike = fetch): Promise<{ login: string }> {
  const clientId = process.env.GITHUB_CLIENT_ID;
  const clientSecret = process.env.GITHUB_CLIENT_SECRET;
  if (!clientId || !clientSecret) {
    throw new Error("GitHub OAuth is not configured");
  }
  const tokenResponse = await fetchImpl("https://github.com/login/oauth/access_token", {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({ client_id: clientId, client_secret: clientSecret, code }),
  });
  const token = (await tokenResponse.json()) as { access_token?: string };
  if (!token.access_token) {
    throw new Error("GitHub did not return a token");
  }
  const userResponse = await fetchImpl("https://api.github.com/user", {
    headers: { Authorization: `Bearer ${token.access_token}`, Accept: "application/vnd.github+json" },
  });
  const user = (await userResponse.json()) as { login?: string };
  if (!user.login) {
    throw new Error("GitHub did not return a login");
  }
  return { login: user.login };
}
