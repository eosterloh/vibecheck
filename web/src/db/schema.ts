import { boolean, integer, pgTable, text, timestamp } from "drizzle-orm/pg-core";

/** Neon tables. The local dashboard uses a file store until DATABASE_URL is set. */

export const dashboardRuns = pgTable("dashboard_runs", {
  id: integer("id").primaryKey(),
  repo: text("repo").notNull(),
  verdict: text("verdict").notNull(),
  infra: boolean("infra").notNull(),
  summary: text("summary").notNull(),
  scorecard: text("scorecard").notNull(),
  detail: text("detail").notNull(),
  createdAt: timestamp("created_at").defaultNow(),
});

export const blockedItems = pgTable("blocked_items", {
  id: integer("id").primaryKey(),
  repo: text("repo").notNull(),
  reason: text("reason").notNull(),
  ask: text("ask").notNull(),
  resolved: boolean("resolved").notNull().default(false),
});

export const secretBlobs = pgTable("secret_blobs", {
  name: text("name").primaryKey(),
  ciphertext: text("ciphertext").notNull(),
});
