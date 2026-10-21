import { saveSecret } from "./actions";
import { getStore } from "@/lib/store";

export const dynamic = "force-dynamic";

export default async function SecretsPage() {
  const configured = Boolean(process.env.SECRET_BOX_KEY);
  const secrets = await getStore().secrets();
  return (
    <>
      <h1>Secrets</h1>
      <p className="muted">Values are encrypted before they are stored. This page lists names and ciphertext only.</p>
      {!configured ? (
        <div className="card">
          <p>
            <code>SECRET_BOX_KEY</code> is not set. Generate 32 random bytes, base64-encode them, and add the variable.
            See SETUP.md.
          </p>
        </div>
      ) : (
        <form action={saveSecret} className="card">
          <p>
            <input name="name" placeholder="APP_TOKEN" aria-label="Secret name" />
          </p>
          <p>
            <input name="value" type="password" placeholder="value" aria-label="Secret value" />
          </p>
          <button type="submit">Encrypt and store</button>
        </form>
      )}
      <ul>
        {secrets.map((item) => (
          <li key={item.name}>
            <code>{item.name}</code> · <span className="muted">{item.ciphertext.slice(0, 24)}…</span>
          </li>
        ))}
      </ul>
    </>
  );
}
