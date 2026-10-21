export default function MigratePage() {
  return (
    <>
      <h1>OpenAI eval migration</h1>
      <div className="card">
        <p>Upload an export from OpenAI Evals. The host opens a pull request with the converted suite and a migration report.</p>
        <p>
          A live API key is not accepted by the dashboard. Run <code>evalbot import-openai</code> on your machine if you
          still need the API. The key stays in that process and is not written to the suite, the report, or this database.
        </p>
        <p className="muted">
          Post the scrubbed export to the host at <code>POST /migrate</code> with <code>{`{"repo", "export"}`}</code>.
        </p>
      </div>
    </>
  );
}
