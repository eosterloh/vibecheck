import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function InboxPage() {
  const items = await getStore().inbox();
  return (
    <>
      <h1>Blocked on you</h1>
      {items.length === 0 ? (
        <p className="muted">The agent is not waiting on anyone.</p>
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
