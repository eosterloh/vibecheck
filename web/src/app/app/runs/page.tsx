import { fromHost } from "@/lib/host";
import { getStore, parseCaseDetails, type RunRow } from "@/lib/store";

export const dynamic = "force-dynamic";

function withCases(rows: Array<RunRow & { detail?: string }>): RunRow[] {
  return rows.map((row) => ({
    ...row,
    cases: row.cases?.length ? row.cases : parseCaseDetails(row.detail),
  }));
}

export default async function RunsPage() {
  const remote = await fromHost<Array<RunRow & { detail?: string }>>("/api/runs");
  const runs = remote ? withCases(remote) : await getStore().runs();
  return (
    <>
      <h1>Runs</h1>
      {runs.length === 0 ? (
        <div className="card">
          <p className="muted">
            No gated pull requests yet.{" "}
            {!process.env.EVALHOST_URL && !process.env.DATABASE_URL
              ? "Set EVALHOST_URL or DATABASE_URL to connect this dashboard to live runs."
              : "Open a pull request on an installed repo to see scorecards here."}
          </p>
        </div>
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
