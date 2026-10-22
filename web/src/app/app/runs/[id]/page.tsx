import { notFound } from "next/navigation";

import { fromHost } from "@/lib/host";
import { getStore, type RunRow } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const remote = await fromHost<RunRow & { detail?: string }>(`/api/runs/${id}`);
  const run = remote
    ? {
        ...remote,
        cases: remote.cases?.length ? remote.cases : remote.detail ? (JSON.parse(remote.detail) as RunRow["cases"]) : [],
      }
    : await getStore().run(Number(id));
  if (!run) notFound();
  return (
    <>
      <h1>{run.summary}</h1>
      <p className="muted">{run.repo}</p>
      <pre>{run.scorecard}</pre>
      <h2>Cases</h2>
      {run.cases.length === 0 ? <p className="muted">No case detail stored for this run.</p> : null}
      {run.cases.map((item) => (
        <article className="card" key={item.id}>
          <strong>{item.id}</strong>
          <p>Delta {item.delta}</p>
          <p>Answer: {item.answer}</p>
          <p>Contexts: {item.contexts.join(" · ") || "(none)"}</p>
          <p className="muted">{item.reasoning}</p>
        </article>
      ))}
    </>
  );
}
