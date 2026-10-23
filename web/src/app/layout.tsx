import type { ReactNode } from "react";

import { copy } from "@/content/copy";

import "./globals.css";

export const metadata = {
  title: copy.productName,
  description: copy.tagline,
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header>
          <strong>{copy.productName}</strong>
          <nav>
            <a href="/app">Setup</a>
            <a href="/app/inbox">Blocked</a>
            <a href="/app/runs">Runs</a>
            <a href="/app/suite">Suite</a>
            <a href="/app/secrets">Secrets</a>
            <a href="/app/migrate">Migrate</a>
            <a href="/login">Sign in</a>
          </nav>
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
