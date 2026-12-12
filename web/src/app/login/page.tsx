import { GITHUB_APP_INSTALL_URL } from "@/lib/config";
import { authorizeUrl, oauthConfigured } from "@/lib/oauth";

export const dynamic = "force-dynamic";

export default function LoginPage() {
  const url = authorizeUrl(process.env.APP_ORIGIN ?? "http://localhost:3000");
  return (
    <>
      <h1>Sign in with GitHub</h1>
      {oauthConfigured() && url ? (
        <div className="card">
          <p>Sign in with your GitHub account to view private repository runs and manage secrets.</p>
          <p>
            <a className="button" href={url}>
              Continue to GitHub
            </a>
          </p>
        </div>
      ) : (
        <div className="card">
          <p>GitHub OAuth is not configured on this server yet.</p>
          <p className="muted">
            Set <code>GITHUB_CLIENT_ID</code>, <code>GITHUB_CLIENT_SECRET</code>, and <code>APP_ORIGIN</code> in your
            Vercel project settings (see <code>SETUP.md</code>). Nothing here stores a token until those variables are
            configured.
          </p>
          <p className="muted">
            You can still <a href={GITHUB_APP_INSTALL_URL}>install the GitHub App</a> or run <code>evalbot</code>{" "}
            locally without signing in.
          </p>
        </div>
      )}
    </>
  );
}
