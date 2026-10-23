import { copy } from "@/content/copy";

export default function HomePage() {
  return (
    <>
      <h1>{copy.productName}</h1>
      <p className="muted">{copy.tagline}</p>
      <div className="card">
        <p>Install the GitHub App, and the setup agent opens the suite pull request. You write no eval code.</p>
        <p>{copy.gradeHelp}</p>
        <p>
          <a href="/app">Open the dashboard</a>
        </p>
      </div>
    </>
  );
}
