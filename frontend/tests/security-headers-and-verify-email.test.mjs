import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";

import {
  buildEmailRedirectTo,
  parseEmailVerificationParams,
  sanitizePostVerifyRedirect,
} from "../src/lib/email-verification.mjs";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendDir = path.resolve(__dirname, "..");

test("RSK-17: next.config.mjs attaches security headers & tight staging CSP without unsafe-eval", () => {
  const script = `
    import("./next.config.mjs").then(async ({ default: cfg }) => {
      const entries = await cfg.headers();
      console.log(JSON.stringify(entries));
    }).catch((err) => {
      console.error(err.message);
      process.exit(2);
    });
  `;
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", script], {
    cwd: frontendDir,
    env: {
      PATH: process.env.PATH || "",
      NODE_ENV: "production",
      NEXT_PUBLIC_APP_ENV: "staging",
      NEXT_PUBLIC_SUPABASE_URL: "https://stagingprojref.supabase.co",
      NEXT_PUBLIC_SUPABASE_ANON_KEY: "sb_publishable_staging_key_abc",
      NEXT_PUBLIC_API_URL: "https://agentguard-staging-backend.onrender.com/api",
      NEXT_PUBLIC_WS_URL: "wss://agentguard-staging-backend.onrender.com/ws",
      NEXT_PUBLIC_SITE_URL: "https://agentguard-staging.vercel.app",
    },
    encoding: "utf8",
  });

  assert.equal(result.status, 0, result.stderr);
  const headerSets = JSON.parse(result.stdout.trim());
  assert.equal(headerSets.length, 1);
  assert.equal(headerSets[0].source, "/:path*");

  const map = Object.fromEntries(headerSets[0].headers.map((h) => [h.key, h.value]));
  assert.equal(map["X-Content-Type-Options"], "nosniff");
  assert.equal(map["X-Frame-Options"], "DENY");
  assert.equal(map["Referrer-Policy"], "strict-origin-when-cross-origin");
  assert.equal(map["Strict-Transport-Security"], "max-age=31536000; includeSubDomains");

  const csp = map["Content-Security-Policy"];
  assert.ok(csp.includes("https://agentguard-staging-backend.onrender.com"));
  assert.ok(csp.includes("wss://agentguard-staging-backend.onrender.com"));
  assert.ok(csp.includes("https://stagingprojref.supabase.co"));
  assert.ok(!csp.includes("unsafe-eval"), "production/staging CSP must omit unsafe-eval");
  assert.ok(!csp.includes("xjragvyzlailmtfwjfnm"), "staging CSP must never embed prod Supabase ref");
  assert.ok(!csp.includes("agentguard-backend.onrender.com"), "staging CSP must omit prod API host");
});

test("RSK-17: local HTTP development next.config.mjs omits HSTS", () => {
  const script = `
    import("./next.config.mjs").then(async ({ default: cfg }) => {
      const entries = await cfg.headers();
      console.log(JSON.stringify(entries));
    });
  `;
  const result = spawnSync(process.execPath, ["--input-type=module", "-e", script], {
    cwd: frontendDir,
    env: {
      PATH: process.env.PATH || "",
      NODE_ENV: "development",
      NEXT_PUBLIC_SITE_URL: "http://localhost:3000",
    },
    encoding: "utf8",
  });

  assert.equal(result.status, 0, result.stderr);
  const headerSets = JSON.parse(result.stdout.trim());
  const map = Object.fromEntries(headerSets[0].headers.map((h) => [h.key, h.value]));
  assert.equal(map["Strict-Transport-Security"], undefined);
});

test("RSK-19: parseEmailVerificationParams handles PKCE code, token_hash, implicit hash, errors, and missing", () => {
  const pkce = parseEmailVerificationParams("?code=pkce-auth-code-123&next=/profile", "");
  assert.equal(pkce.status, "PKCE_CODE");
  assert.equal(pkce.code, "pkce-auth-code-123");
  assert.equal(pkce.nextPath, "/profile");

  const tokenHash = parseEmailVerificationParams("?token_hash=th_abc&type=signup&email=User@Example.COM", "");
  assert.equal(tokenHash.status, "TOKEN_HASH");
  assert.equal(tokenHash.tokenHash, "th_abc");
  assert.equal(tokenHash.type, "signup");
  assert.equal(tokenHash.email, "user@example.com");

  const implicit = parseEmailVerificationParams("", "#access_token=jwt.part.sig&refresh_token=ref_123&type=signup");
  assert.equal(implicit.status, "IMPLICIT_SESSION");
  assert.equal(implicit.accessToken, "jwt.part.sig");
  assert.equal(implicit.refreshToken, "ref_123");

  const expired = parseEmailVerificationParams("?error=access_denied&error_code=otp_expired", "");
  assert.equal(expired.status, "ERROR");
  assert.match(expired.message, /expired/i);

  const unsupported = parseEmailVerificationParams("?token_hash=th_abc&type=arbitrary_bad", "");
  assert.equal(unsupported.status, "ERROR");

  const missing = parseEmailVerificationParams("", "");
  assert.equal(missing.status, "MISSING");
});

test("RSK-19: sanitizePostVerifyRedirect prevents open redirects and verify-email loops", () => {
  assert.equal(sanitizePostVerifyRedirect("https://evil.com/phish"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("//evil.com/phish"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("/\\evil.com"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("javascript:alert(1)"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("/verify-email"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("/profile?tab=security"), "/profile?tab=security");
  assert.equal(sanitizePostVerifyRedirect(null, "SUPER_ADMIN"), "/platform");
});

test("RSK-19: buildEmailRedirectTo strictly separates staging and production redirects", () => {
  const stgRedirect = buildEmailRedirectTo({
    NEXT_PUBLIC_APP_ENV: "staging",
    NEXT_PUBLIC_SUPABASE_URL: "https://stagingref.supabase.co",
    NEXT_PUBLIC_SUPABASE_ANON_KEY: "sb_publishable_stg",
    NEXT_PUBLIC_API_URL: "https://agentguard-staging-backend.onrender.com/api",
    NEXT_PUBLIC_WS_URL: "wss://agentguard-staging-backend.onrender.com/ws",
    NEXT_PUBLIC_SITE_URL: "https://agentguard-staging.vercel.app",
  });
  assert.equal(stgRedirect, "https://agentguard-staging.vercel.app/verify-email");

  const prodRedirect = buildEmailRedirectTo({
    NEXT_PUBLIC_SITE_URL: "https://agentguard-beta-ten.vercel.app",
  });
  assert.equal(prodRedirect, "https://agentguard-beta-ten.vercel.app/verify-email");
});

test("RSK-19: /verify-email page exists, middleware does not bounce authenticated visitors, and no tokens are logged", () => {
  const verifyPagePath = path.join(frontendDir, "src", "app", "(auth)", "verify-email", "page.tsx");
  assert.ok(fs.existsSync(verifyPagePath), "/verify-email page.tsx must exist");
  const pageSrc = fs.readFileSync(verifyPagePath, "utf8");
  assert.equal(/console\.(log|info|warn|error|debug)/.test(pageSrc), false, "verify-email page must not log tokens");

  const mwSrc = fs.readFileSync(path.join(frontendDir, "src", "middleware.ts"), "utf8");
  const guestBlockMatch = mwSrc.match(/const isGuestOnlyRoute = \[([\s\S]*?)\]/);
  assert.ok(guestBlockMatch, "isGuestOnlyRoute must exist in middleware.ts");
  assert.ok(!guestBlockMatch[1].includes("/verify-email"), "middleware must keep /verify-email accessible to signed-in users");
});
