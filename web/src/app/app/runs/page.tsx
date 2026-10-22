import { fromHost } from "@/lib/host";
import { getStore, type RunRow } from "@/lib/store";

export const dynamic = "force-dynamic";

function withCases(rows: Array<RunRow & { detail?: string }>): RunRow[] {
  return rows.map((row) => ({
    ...row,
    cases: row.cases?.length ? row.cases : row.detail ? (JSON.parse(row.detail) as RunRow["cases"]) : [],
  }));
}

export default async function RunsPage() {
  const remote = await fromHost<Array<RunRow & { detail?: string }>>("/api/runs");
  const runs = remote ? withCases(remote) : await getStore().runs();
  return (
    <>
      <h1>Runs</h1>
      {runs.length === 0 ? (
        <p className="muted">No gated pull requests yet.</p>
      ) : (
        runs.map((run) => (
          <article className="card" key={run.id}>
            <a href={`/app/runs/${run.id}`}>
              {run.repo} · {run.summary}
            </a>
            {run.infra ? <p className="warn">Infra error. This is not a pass.</p> : null}
          </article>
        ))
      )}
    </>
  );
}
