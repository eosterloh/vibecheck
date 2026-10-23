import { authorizeUrl, oauthConfigured } from "@/lib/oauth";

export const dynamic = "force-dynamic";

export default function LoginPage() {
  const url = authorizeUrl(process.env.APP_ORIGIN ?? "http://localhost:3000");
  return (
    <>
      <h1>Sign in with GitHub</h1>
      {oauthConfigured() && url ? (
        <p>
          <a href={url}>Continue to GitHub</a>
        </p>
      ) : (
        <div className="card">
          <p>GitHub OAuth is not configured on this server.</p>
          <p className="muted">
            Set <code>GITHUB_CLIENT_ID</code> and <code>GITHUB_CLIENT_SECRET</code>. The steps are in SETUP.md.
            Nothing here stores a token until those are set.
          </p>
        </div>
      )}
    </>
  );
}
