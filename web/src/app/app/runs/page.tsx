import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function RunsPage() {
  const runs = await getStore().runs();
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
