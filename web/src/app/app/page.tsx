import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function SetupPage() {
  const store = getStore();
  const [runs, inbox] = await Promise.all([store.runs(), store.inbox()]);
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
      <p>
        <a href="/app/inbox">Blocked on you</a> · <a href="/app/runs">Run history</a>
      </p>
    </>
  );
}
