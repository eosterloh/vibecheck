/** Public product identity and runtime configuration status. Never expose secret values here. */

export const PRODUCT_NAME = "vibecheck";
export const GITHUB_APP_SLUG = "evalbot-eosterloh";
export const GITHUB_APP_INSTALL_URL = `https://github.com/apps/${GITHUB_APP_SLUG}/installations/new`;
export const GITHUB_REPO_URL = "https://github.com/eosterloh/vibecheck";

export type RuntimeConfigStatus = {
  database: boolean;
  host: boolean;
  oauth: boolean;
  secrets: boolean;
};

export function runtimeConfigStatus(): RuntimeConfigStatus {
  return {
    database: Boolean(process.env.DATABASE_URL),
    host: Boolean(process.env.EVALHOST_URL),
    oauth: Boolean(process.env.GITHUB_CLIENT_ID && process.env.GITHUB_CLIENT_SECRET),
    secrets: Boolean(process.env.SECRET_BOX_KEY),
  };
}
