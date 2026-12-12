import { mkdtemp, readFile } from "fs/promises";
import { tmpdir } from "os";
import path from "path";
import { describe, expect, it } from "vitest";

import { blockedItems, dashboardRuns, secretBlobs } from "../db/schema";
import { copy } from "../content/copy";
import { GITHUB_APP_INSTALL_URL, GITHUB_APP_SLUG, PRODUCT_NAME, runtimeConfigStatus } from "./config";
import { decryptSecret, encryptSecret } from "./crypto";
import { migrationPayload } from "./migrate";
import { authorizeUrl, exchangeCode } from "./oauth";
import { prices } from "./pricing";
import { applyReview } from "./review";
import { SsrfError, checkOutbound } from "./ssrf";
import { FileStore, parseCaseDetails, storePath } from "./store";

const KEY = Buffer.from("0123456789abcdef0123456789abcdef");
const NONCE = Buffer.from("abcdefghijkl");
const VECTOR = "YWJjZGVmZ2hpamtsGqfky66WGf4QeZFjb+2oBEJHjsgx4LsTdAZVo5x9";

describe("schema", () => {
  it("defines the neon tables the dashboard reads", () => {
    expect(dashboardRuns).toBeTruthy();
    expect(blockedItems).toBeTruthy();
    expect(secretBlobs).toBeTruthy();
  });
});

describe("pricing", () => {
  it("matches the plans the host enforces", () => {
    expect(prices.map((item) => [item.priceUsd, item.prRuns])).toEqual([
      [0, 50],
      [49, 500],
      [199, 5000],
    ]);
  });
});

describe("secrets", () => {
  it("matches the host ciphertext layout", () => {
    expect(encryptSecret("sk-test-secret", KEY, NONCE)).toBe(VECTOR);
    expect(decryptSecret(VECTOR, KEY)).toBe("sk-test-secret");
  });
});

describe("ssrf", () => {
  it("blocks metadata even when private hosts are allowed", async () => {
    await expect(checkOutbound("http://169.254.169.254/latest", true)).rejects.toBeInstanceOf(SsrfError);
    await expect(checkOutbound("http://127.0.0.1:9/", false)).rejects.toBeInstanceOf(SsrfError);
    await expect(checkOutbound("http://127.0.0.1:9/", true)).resolves.toBeUndefined();
    await expect(checkOutbound("file:///etc/passwd", true)).rejects.toBeInstanceOf(SsrfError);
  });
});

describe("oauth", () => {
  it("stays unset until the GitHub OAuth client exists", () => {
    delete process.env.GITHUB_CLIENT_ID;
    expect(authorizeUrl("http://localhost:3000")).toBeNull();
    process.env.GITHUB_CLIENT_ID = "abc";
    expect(authorizeUrl("http://localhost:3000")).toContain("client_id=abc");
    delete process.env.GITHUB_CLIENT_ID;
  });

  it("exchanges a code and does not echo it", async () => {
    process.env.GITHUB_CLIENT_ID = "id";
    process.env.GITHUB_CLIENT_SECRET = "secret";
    const seen: string[] = [];
    const fake = async (url: string) => {
      seen.push(url);
      if (url.includes("access_token")) {
        return new Response(JSON.stringify({ access_token: "gho_test" }));
      }
      return new Response(JSON.stringify({ login: "erick" }));
    };
    await expect(exchangeCode("one-time-code", fake)).resolves.toEqual({ login: "erick" });
    expect(seen.join(" ")).not.toContain("one-time-code");
    delete process.env.GITHUB_CLIENT_ID;
    delete process.env.GITHUB_CLIENT_SECRET;
  });
});

describe("migration", () => {
  it("drops an api key and refuses a leftover token", () => {
    const payload = migrationPayload("acme/bot", JSON.stringify({ name: "eval", api_key: "present" }));
    expect(JSON.stringify(payload)).not.toContain("api_key");
    expect(() => migrationPayload("acme/bot", JSON.stringify({ note: "sk-live-value" }))).toThrow(/secret/);
  });
});

describe("review", () => {
  it("drops and edits without emptying the suite", () => {
    const cases = [
      { id: "a", input: "one" },
      { id: "b", input: "two" },
    ];
    const next = applyReview(cases, [
      { op: "drop", id: "b" },
      { op: "edit", id: "a", input: "one?" },
    ]);
    expect(next).toEqual([{ id: "a", input: "one?", reference: undefined }]);
    expect(() => applyReview(next, [{ op: "drop", id: "a" }])).toThrow(/every case/);
  });
});

describe("store", () => {
  it("keeps ciphertext and not the secret value", async () => {
    const dir = await mkdtemp(path.join(tmpdir(), "dash-"));
    const store = new FileStore(path.join(dir, "store.json"));
    const ciphertext = encryptSecret("sk-test-secret", KEY, NONCE);
    await store.putSecret("APP_TOKEN", ciphertext);
    await store.addBlocked({ id: 1, repo: "acme/bot", reason: "no url", ask: "Reply with the URL", resolved: false });
    await store.addRun({
      id: 7,
      repo: "acme/bot",
      verdict: "fail",
      infra: false,
      summary: "FAIL",
      scorecard: "grade F",
      cases: [{ id: "refund", answer: "90 days", contexts: ["30 days"], reasoning: "wrong number", delta: "-0.4" }],
    });
    expect((await store.secrets())[0].ciphertext).toBe(ciphertext);
    expect((await store.inbox())[0].ask).toContain("URL");
    expect((await store.run(7))?.cases[0].reasoning).toBe("wrong number");
    const raw = await readFile(path.join(dir, "store.json"), "utf8");
    expect(raw).not.toContain("sk-test-secret");
  });

  it("uses tmpdir on Vercel when DASHBOARD_DATA is unset", () => {
    const prevData = process.env.DASHBOARD_DATA;
    const prevVercel = process.env.VERCEL;
    delete process.env.DASHBOARD_DATA;
    process.env.VERCEL = "1";
    try {
      expect(storePath()).toBe(path.join(tmpdir(), "vibecheck-dashboard", "store.json"));
    } finally {
      if (prevData === undefined) delete process.env.DASHBOARD_DATA;
      else process.env.DASHBOARD_DATA = prevData;
      if (prevVercel === undefined) delete process.env.VERCEL;
      else process.env.VERCEL = prevVercel;
    }
  });

  it("parses case details safely on malformed input", () => {
    expect(parseCaseDetails(undefined)).toEqual([]);
    expect(parseCaseDetails("{bad json")).toEqual([]);
    expect(parseCaseDetails('{"not":"array"}')).toEqual([]);
    expect(parseCaseDetails('[{"id":"c1","answer":"a","contexts":[],"reasoning":"r","delta":"0"}]')).toHaveLength(1);
  });
});

describe("config", () => {
  it("builds the GitHub App install URL from one slug constant", () => {
    expect(PRODUCT_NAME).toBe("vibecheck");
    expect(copy.productName).toBe("vibecheck");
    expect(copy.installUrl).toBe(GITHUB_APP_INSTALL_URL);
    expect(GITHUB_APP_INSTALL_URL).toBe(`https://github.com/apps/${GITHUB_APP_SLUG}/installations/new`);
    expect(copy.demoPrs.map((item) => item.status)).toEqual(["pass", "fail", "warn"]);
    const status = runtimeConfigStatus();
    expect(typeof status.database).toBe("boolean");
    expect(typeof status.host).toBe("boolean");
    expect(typeof status.oauth).toBe("boolean");
    expect(typeof status.secrets).toBe("boolean");
  });
});
