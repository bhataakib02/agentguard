import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  isStagingEnv,
  validateStagingFrontendEnv,
  resolveSupabaseConfig,
  resolveApiBaseUrl,
  resolveWsUrl,
  resolveSiteUrl,
  PROD_SUPABASE_URL,
  PROD_SUPABASE_ANON_KEY,
  PROD_SITE_URL,
} from "../src/lib/staging-guard.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, "..");

const VALID_STAGING_ENV = {
  NEXT_PUBLIC_APP_ENV: "staging",
  NEXT_PUBLIC_SUPABASE_URL: "https://stagingref001.supabase.co",
  NEXT_PUBLIC_SUPABASE_ANON_KEY: "sb_publishable_staging_isolated_key_001",
  NEXT_PUBLIC_API_URL: "https://agentguard-staging-backend.onrender.com/api",
  NEXT_PUBLIC_WS_URL: "wss://agentguard-staging-backend.onrender.com/ws",
  NEXT_PUBLIC_SITE_URL: "https://agentguard-staging.vercel.app",
};

test("valid staging environment passes validation and returns clean staging config", () => {
  assert.equal(isStagingEnv(VALID_STAGING_ENV), true);
  const res = validateStagingFrontendEnv(VALID_STAGING_ENV);
  assert.equal(res.isStaging, true);
  assert.equal(res.siteUrl, "https://agentguard-staging.vercel.app");
  assert.equal(resolveApiBaseUrl(VALID_STAGING_ENV), "https://agentguard-staging-backend.onrender.com/api");
  assert.equal(resolveWsUrl(VALID_STAGING_ENV), "wss://agentguard-staging-backend.onrender.com/ws");
  assert.equal(resolveSiteUrl(VALID_STAGING_ENV), "https://agentguard-staging.vercel.app");
  assert.deepEqual(resolveSupabaseConfig(VALID_STAGING_ENV), {
    url: "https://stagingref001.supabase.co",
    anonKey: "sb_publishable_staging_isolated_key_001",
  });
});

test("staging rejects missing or production Supabase URL and anon key", () => {
  const missingUrl = { ...VALID_STAGING_ENV };
  delete missingUrl.NEXT_PUBLIC_SUPABASE_URL;
  assert.throws(() => validateStagingFrontendEnv(missingUrl), /Staging Isolation Error/);

  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_SUPABASE_URL: PROD_SUPABASE_URL }),
    /Staging Isolation Error/
  );

  const missingKey = { ...VALID_STAGING_ENV };
  delete missingKey.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  assert.throws(() => validateStagingFrontendEnv(missingKey), /Staging Isolation Error/);

  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_SUPABASE_ANON_KEY: PROD_SUPABASE_ANON_KEY }),
    /Staging Isolation Error/
  );
});

test("staging rejects missing or production API URL and WS URL", () => {
  const missingApi = { ...VALID_STAGING_ENV };
  delete missingApi.NEXT_PUBLIC_API_URL;
  assert.throws(() => validateStagingFrontendEnv(missingApi), /NEXT_PUBLIC_API_URL/);
  assert.throws(() => resolveApiBaseUrl(missingApi), /Staging Isolation Error/);

  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_API_URL: "https://agentguard-backend.onrender.com/api" }),
    /NEXT_PUBLIC_API_URL/
  );
  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_API_URL: "https://agentguard-spfg.onrender.com/api" }),
    /NEXT_PUBLIC_API_URL/
  );

  const missingWs = { ...VALID_STAGING_ENV };
  delete missingWs.NEXT_PUBLIC_WS_URL;
  assert.throws(() => validateStagingFrontendEnv(missingWs), /NEXT_PUBLIC_WS_URL/);
  assert.throws(() => resolveWsUrl(missingWs), /Staging Isolation Error/);

  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_WS_URL: "wss://agentguard-backend.onrender.com/ws" }),
    /NEXT_PUBLIC_WS_URL/
  );
});

test("NEXT_PUBLIC_SITE_URL cannot be omitted or default to production in staging", () => {
  const missingSite = { ...VALID_STAGING_ENV };
  delete missingSite.NEXT_PUBLIC_SITE_URL;
  assert.throws(() => validateStagingFrontendEnv(missingSite), /NEXT_PUBLIC_SITE_URL/);
  assert.throws(() => resolveSiteUrl(missingSite), /Staging Isolation Error/);

  assert.throws(
    () => validateStagingFrontendEnv({ ...VALID_STAGING_ENV, NEXT_PUBLIC_SITE_URL: PROD_SITE_URL }),
    /NEXT_PUBLIC_SITE_URL/
  );
  assert.throws(
    () => resolveSiteUrl({ ...VALID_STAGING_ENV, NEXT_PUBLIC_SITE_URL: "https://agentguard.vercel.app" }),
    /Staging Isolation Error/
  );
});

test("VERCEL_ENV=preview triggers strict staging checks", () => {
  assert.throws(
    () => validateStagingFrontendEnv({ VERCEL_ENV: "preview", NEXT_PUBLIC_SUPABASE_URL: PROD_SUPABASE_URL }),
    /Staging Isolation Error/
  );
});

test("non-staging context preserves default behavior", () => {
  assert.equal(isStagingEnv({}), false);
  assert.equal(resolveSiteUrl({}), PROD_SITE_URL);
  assert.equal(resolveApiBaseUrl({}), "http://localhost:8000/api");
  assert.equal(resolveWsUrl({}), "ws://localhost:8000/ws");
  assert.deepEqual(resolveSupabaseConfig({}), { url: PROD_SUPABASE_URL, anonKey: PROD_SUPABASE_ANON_KEY });
});

test("next.config.mjs succeeds with valid staging env and fails closed on missing site URL", () => {
  const cleanEnv = { ...process.env };
  for (const key of Object.keys(cleanEnv)) {
    if (key.startsWith("NEXT_PUBLIC_") || key.startsWith("VERCEL") || key === "BACKEND_API_URL") {
      delete cleanEnv[key];
    }
  }

  const passRun = spawnSync(
    process.execPath,
    ["--input-type=module", "-e", "import './next.config.mjs';"],
    { cwd: FRONTEND_DIR, env: { ...cleanEnv, ...VALID_STAGING_ENV }, encoding: "utf8" }
  );
  assert.equal(passRun.status, 0, passRun.stderr);

  const missingSiteEnv = { ...cleanEnv, ...VALID_STAGING_ENV };
  delete missingSiteEnv.NEXT_PUBLIC_SITE_URL;
  const failRun = spawnSync(
    process.execPath,
    ["--input-type=module", "-e", "import './next.config.mjs';"],
    { cwd: FRONTEND_DIR, env: missingSiteEnv, encoding: "utf8" }
  );
  assert.notEqual(failRun.status, 0);
  assert.match(failRun.stderr, /Staging Isolation Error/);
});
