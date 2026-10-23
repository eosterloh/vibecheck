import { fromHost } from "@/lib/host";
import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

type SetupEvent = { id: number; repo: string; message: string };

export default async function SetupPage() {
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
      <div className="card">
        <p>{inbox.length === 0 ? "Nothing is blocked on you." : `${inbox.length} item${inbox.length === 1 ? "" : "s"} need a reply.`}</p>
        <p className="muted">
          {latest ? `Latest run: ${latest.repo} · ${latest.summary}` : "No runs yet. Install the GitHub App and the agent will open a setup pull request."}
        </p>
      </div>
      <h2>Log</h2>
      {events.length === 0 ? (
        <p className="muted">The host has not reported setup steps. Set EVALHOST_URL to the host if this dashboard is separate from it.</p>
      ) : (
        <ol>
          {events.map((event) => (
            <li key={event.id}>
              <code>{event.repo}</code> — {event.message}
            </li>
          ))}
        </ol>
      )}
      <p>
        <a href="/app/inbox">Blocked on you</a> · <a href="/app/runs">Run history</a>
      </p>
    </>
  );
}
