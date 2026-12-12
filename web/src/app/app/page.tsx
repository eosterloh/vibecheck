import { GITHUB_APP_INSTALL_URL, runtimeConfigStatus } from "@/lib/config";
import { fromHost } from "@/lib/host";
import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

type SetupEvent = { id: number; repo: string; message: string };

export default async function SetupPage() {
  const status = runtimeConfigStatus();
  const store = getStore();
  const [runs, inbox, remote] = await Promise.all([
    store.runs(),
    store.inbox(),
    fromHost<SetupEvent[]>("/api/setup"),
  ]);
  const events = remote ?? [];
  const latest = runs[0];
  return (
    <>
      <h1>Setup</h1>
      {!status.database && !status.host ? (
        <div className="card">
          <strong>Dashboard backend not configured yet</strong>
          <p className="muted">
            <code>DATABASE_URL</code> and <code>EVALHOST_URL</code> are not set on this deployment, so the dashboard is
            running in ephemeral fallback mode. Set <code>EVALHOST_URL</code> to connect to your deployed{" "}
            <code>evalhost</code> service, and set <code>DATABASE_URL</code> (Neon) for persistent run history. See{" "}
            <code>SETUP.md</code>.
          </p>
        </div>
      ) : null}
      <div className="card">
        <p>
          {inbox.length === 0
            ? "Nothing is blocked on you."
            : `${inbox.length} item${inbox.length === 1 ? "" : "s"} need a reply.`}
        </p>
        <p className="muted">
          {latest
            ? `Latest run: ${latest.repo} · ${latest.summary}`
            : "No runs yet. Install the GitHub App and the setup agent will open a suite pull request."}
        </p>
        <p>
          <a href={GITHUB_APP_INSTALL_URL}>Install the GitHub App</a>
        </p>
      </div>
      <h2>Setup log</h2>
      {events.length === 0 ? (
        <p className="muted">
          The host has not reported setup steps yet. Set <code>EVALHOST_URL</code> if this dashboard runs separately
          from the webhook host.
        </p>
      ) : (
        <ol>
          {events.map((event) => (
            <li key={event.id}>
              <code>{event.repo}</code>: {event.message}
            </li>
          ))}
        </ol>
      )}
      <p>
        <a href="/app/inbox">Blocked on you</a> · <a href="/app/runs">Run history</a> ·{" "}
        <a href="/app/secrets">Secrets</a>
      </p>
    </>
  );
}
