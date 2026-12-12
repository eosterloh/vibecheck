import type { ReactNode } from "react";

import { copy } from "@/content/copy";

import "./globals.css";

export const metadata = {
  title: `${copy.productName} - Eval CI that gates real regressions`,
  description: copy.tagline,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header>
          <a className="brand" href="/">
            {copy.productName}
          </a>
          <nav>
            <a href="/#demo-prs">Examples</a>
            <a href="/#quickstart">Quickstart</a>
            <a href="/#pricing">Pricing</a>
            <a href="/app">Dashboard</a>
            <a href="/login">Sign in</a>
          </nav>
        </header>
        <main>{children}</main>
        <footer>
          <span>
            {copy.productName} (CLI: <code>evalbot</code>, engine: <code>evalcore</code>)
          </span>
          <span>
            <a href={copy.repoUrl}>GitHub</a> · <a href={copy.installUrl}>Install App</a> ·{" "}
            <a href="/app">Dashboard</a>
          </span>
        </footer>
      </body>
    </html>
  );
}
