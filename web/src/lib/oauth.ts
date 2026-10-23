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
