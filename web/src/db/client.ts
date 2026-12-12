import { neon } from "@neondatabase/serverless";
import { drizzle } from "drizzle-orm/neon-http";

import * as schema from "./schema";

export function databaseConfigured(): boolean {
  return Boolean(process.env.DATABASE_URL);
}

export function postgres() {
  const url = process.env.DATABASE_URL;
  if (!url) {
    throw new Error("DATABASE_URL is not set. See SETUP.md for the Neon connection string.");
  }
  return drizzle(neon(url), { schema });
}
