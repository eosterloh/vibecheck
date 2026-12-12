import { copy } from "@/content/copy";
import { prices } from "@/lib/pricing";

export default function HomePage() {
  return (
    <>
      <section className="hero">
        <h1>{copy.tagline}</h1>
        <p className="lead">{copy.heroBody}</p>
        <ul className="pills">
          {copy.statsPills.map((pill) => (
            <li key={pill}>{pill}</li>
          ))}
        </ul>
        <div className="cta-row">
          <a className="button" href={copy.installUrl}>
            {copy.ctas.installApp}
          </a>
          <a className="button button-secondary" href="#quickstart">
            {copy.ctas.runLocally}
          </a>
          <a className="button button-secondary" href="#github-action">
            {copy.ctas.useAction}
          </a>
        </div>
      </section>

      <section aria-labelledby="how-heading">
        <h2 id="how-heading">How the gate works</h2>
        <div className="grid-3">
          <article className="card">
            <h3>1. Generate from docs</h3>
            <p className="muted">
              <code>evalbot init</code> probes your endpoint once and writes <code>.evals/suite.yaml</code> (30 to 60
              cases: factual, multi-hop, seed paraphrases, and out-of-scope refusals). No SDK required.
            </p>
          </article>
          <article className="card">
            <h3>2. Measure the noise floor</h3>
            <p className="muted">
              <code>evalbot baseline</code> runs the suite 3 times against <code>main</code> and records run-to-run SD
              plus judge self-disagreement per metric.
            </p>
          </article>
          <article className="card">
            <h3>3. Gate every PR</h3>
            <p className="muted">
              <code>evalbot check</code> pairs cases, bootstraps 2,000 resamples with Bonferroni correction, and fails
              only when a drop beats both <code>0.03</code> and <code>2 sigma</code> with a 95% CI below zero.
            </p>
          </article>
        </div>
      </section>

      <section id="demo-prs" aria-labelledby="demo-heading">
        <h2 id="demo-heading">Three PR shapes from real runs</h2>
        <p className="muted">
          Every number below comes directly from running <code>demos/acceptance.py</code> on the 40-case Parcelpath RAG
          suite (offline heuristic judge, 3 baseline runs). {copy.gradeHelp}
        </p>
        {copy.demoPrs.map((demo) => (
          <article className="card" key={demo.id}>
            <div className="pr-head">
              <div>
                <strong>{demo.label}</strong>
                <div className="muted">{demo.trigger}</div>
              </div>
              <span className={`badge badge-${demo.status}`}>
                Grade {demo.grade} · {demo.status.toUpperCase()}
              </span>
            </div>
            <p>
              <code>{demo.headline}</code>
            </p>
            <p className="muted">{demo.summaryLine}</p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th className="num">Baseline</th>
                    <th className="num">PR</th>
                    <th className="num">Delta</th>
                    <th>95% CI</th>
                    <th className="num">Noise floor</th>
                    <th>Verdict</th>
                  </tr>
                </thead>
                <tbody>
                  {demo.rows.map((row) => (
                    <tr key={row.metric}>
                      <td>{row.metric}</td>
                      <td className="num">{row.baseline}</td>
                      <td className="num">{row.pr}</td>
                      <td className="num">{row.delta}</td>
                      <td>{row.ci}</td>
                      <td className="num">{row.floor}</td>
                      <td className={row.tone}>{row.verdict}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {demo.citedCase ? (
              <p className="muted" style={{ marginTop: "10px", marginBottom: 0 }}>
                Top cited case: <code>{demo.citedCase}</code>
              </p>
            ) : null}
          </article>
        ))}
      </section>

      <section id="quickstart" aria-labelledby="quickstart-heading">
        <h2 id="quickstart-heading">Run it locally in 2 minutes</h2>
        <p className="muted">
          Requires Python 3.12 and <a href="https://docs.astral.sh/uv/">uv</a>. Zero API keys required for the offline
          demo; set <code>OPENAI_API_KEY</code>, <code>GEMINI_API_KEY</code>, <code>ANTHROPIC_API_KEY</code>, or{" "}
          <code>OPENROUTER_API_KEY</code> when you want LLM judges.
        </p>
        <pre>{copy.quickstartCommands}</pre>
        <p className="muted">
          Already on OpenAI Evals? Run <code>evalbot import-openai --from-file demos/openai_export_sample.json</code>{" "}
          to generate <code>.evals/suite.yaml</code> and <code>MIGRATION_REPORT.md</code>.
        </p>
      </section>

      <section id="github-action" aria-labelledby="action-heading">
        <h2 id="action-heading">Use the GitHub Action (no App install)</h2>
        <p className="muted">
          Gate pull requests directly in GitHub Actions with no hosted server or GitHub App install. The action runs{" "}
          <code>evalbot check</code>, posts a sticky scorecard comment, writes the job summary, and exits non-zero on
          real regressions.
        </p>
        <pre>{copy.actionSnippet}</pre>
        <p className="muted">
          Prefer zero-config PR automation on public preview URLs?{" "}
          <a href={copy.installUrl}>{copy.ctas.installApp}</a>. Have a private endpoint and your own{" "}
          <code>evalhost</code>? Use <code>eosterloh/vibecheck/host/action@v0.1.0</code>.
        </p>
      </section>

      <section id="pricing" aria-labelledby="pricing-heading">
        <h2 id="pricing-heading">Pricing</h2>
        <p className="muted">
          Self-hosted CLI and GitHub Action are Apache-2.0. Hosted GitHub App plans enforce monthly pull request run
          caps and judge budgets cleanly.
        </p>
        <div className="grid-3">
          {prices.map((item) => (
            <article className="card" key={item.name}>
              <h3>{item.name}</h3>
              <p>
                <strong>{`$${item.priceUsd}/month`}</strong>
              </p>
              <p className="muted">
                {`${item.prRuns} PR runs/month · $${item.budgetUsd} judge budget. Over the limit, the check fails cleanly instead of passing silently.`}
              </p>
            </article>
          ))}
        </div>
      </section>
    </>
  );
}
