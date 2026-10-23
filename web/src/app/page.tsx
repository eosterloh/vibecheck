import { copy } from "@/content/copy";
import { prices } from "@/lib/pricing";

export default function HomePage() {
  return (
    <>
      <h1>{copy.productName}</h1>
      <p className="muted">{copy.tagline}</p>
      <div className="card">
        <p>Install the GitHub App. The setup agent reads the repo, finds the endpoint, and opens the suite pull request. You write no eval code.</p>
        <p>{copy.gradeHelp}</p>
        <p>
          <a href="/app">Open the dashboard</a>
        </p>
      </div>
      <h2>Pricing</h2>
      {prices.map((item) => (
        <article className="card" key={item.name}>
          <strong>
            {item.name} · ${item.priceUsd}/month
          </strong>
          <p className="muted">
            {item.prRuns} pull request runs · ${item.budgetUsd} judge budget. Over the limit, the check does not pass.
          </p>
        </article>
      ))}
    </>
  );
}
