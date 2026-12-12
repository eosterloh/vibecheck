import { fromHost } from "@/lib/host";
import { getStore, type BlockedRow } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function InboxPage() {
  const remote = await fromHost<BlockedRow[]>("/api/inbox");
  const items = remote ?? (await getStore().inbox());
  return (
    <>
      <h1>Blocked on you</h1>
      {items.length === 0 ? (
        <div className="card">
          <p className="muted">
            The agent is not waiting on anyone.{" "}
            {!process.env.EVALHOST_URL && !process.env.DATABASE_URL
              ? "Connect EVALHOST_URL to view live blocked setup items."
              : ""}
          </p>
        </div>
      ) : (
        items.map((item) => (
          <article className="card" key={item.id}>
            <strong>{item.repo}</strong>
            <p>{item.reason}</p>
            <p>{item.ask}</p>
          </article>
        ))
      )}
    </>
  );
}
