import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  buildEmailRedirectTo,
  parseEmailVerificationParams,
  sanitizePostVerifyRedirect,
} from "../src/lib/email-verification.mjs";
import nextConfig from "../next.config.mjs";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const verifyEmailPagePath = path.resolve(__dirname, "../src/app/(auth)/verify-email/page.tsx");
const middlewarePath = path.resolve(__dirname, "../src/middleware.ts");

test("RSK-17 adversarial: Next.js config security headers & CSP parity", async () => {
  const headerSets = await nextConfig.headers();
  const rootRule = headerSets.find((entry) => entry.source === "/:path*");
  assert.ok(rootRule, "Global /:path* header rule must exist");
  const headerMap = new Map(rootRule.headers.map((h) => [h.key.toLowerCase(), h.value]));

  assert.equal(headerMap.get("x-frame-options"), "DENY");
  assert.equal(headerMap.get("x-content-type-options"), "nosniff");
  assert.equal(headerMap.get("referrer-policy"), "strict-origin-when-cross-origin");
  assert.ok((headerMap.get("permissions-policy") || "").includes("camera=()"));

  const csp = headerMap.get("content-security-policy") || "";
  assert.ok(csp.includes("object-src 'none'"));
  assert.ok(csp.includes("frame-ancestors 'none'"));
  assert.ok(csp.includes("base-uri 'self'"));
  assert.ok(csp.includes("form-action 'self'"));
  assert.ok(!csp.includes("'*'") && !csp.includes(" * "));
});

test("RSK-19 adversarial: verification parser handles email_change, recovery, and rejects open redirects", () => {
  const emailChange = parseEmailVerificationParams(
    "?token_hash=tok_change_123&type=email_change&next=/settings",
    ""
  );
  assert.equal(emailChange.status, "TOKEN_HASH");
  assert.equal(emailChange.type, "email_change");
  assert.equal(emailChange.nextPath, "/settings");

  const unsafeRedirects = [
    "//evil.com",
    "/\\evil.com",
    "https://evil.com/phish",
    "javascript:alert(1)",
    "data:text/html,hi",
    "/%E0%A4%A",
    "\r\n//evil.com",
  ];
  for (const badPath of unsafeRedirects) {
    assert.equal(sanitizePostVerifyRedirect(badPath, "USER"), "/dashboard");
    assert.equal(sanitizePostVerifyRedirect(badPath, "SUPER_ADMIN"), "/platform");
  }

  assert.equal(sanitizePostVerifyRedirect("/verify-email?token_hash=leak", "USER"), "/dashboard");
  assert.equal(sanitizePostVerifyRedirect("/verify-email", "SUPER_ADMIN"), "/platform");
  assert.equal(sanitizePostVerifyRedirect("/dashboard/agents?tab=1", "USER"), "/dashboard/agents?tab=1");

  assert.equal(
    buildEmailRedirectTo({ NEXT_PUBLIC_SITE_URL: "https://agentguard-staging.vercel.app/" }),
    "https://agentguard-staging.vercel.app/verify-email"
  );
});

test("ADV-1.9-03/04: verify-email page enforces StrictMode guard, Secure HTTPS cookie, safe fallback, and non-swallowed 429", () => {
  const pageSrc = fs.readFileSync(verifyEmailPagePath, "utf8");
  const middlewareSrc = fs.readFileSync(middlewarePath, "utf8");

  // 1. Verify route remains explicitly public in Edge middleware
  assert.ok(middlewareSrc.includes('"/verify-email"'));

  // 2. React StrictMode double-effect guard (reactStrictMode: true in next.config.mjs)
  assert.ok(nextConfig.reactStrictMode === true);
  assert.ok(pageSrc.includes("verificationStartedRef"));
  assert.ok(pageSrc.includes("isMountedRef"));

  // 3. HTTPS Secure cookie hardening
  assert.ok(pageSrc.includes('window.location.protocol === "https:" ? "; Secure" : ""'));

  // 4. Safe fallback to /login?verified=true when backend session sync does not produce access_token
  assert.ok(pageSrc.includes("hasSyncedSession"));
  assert.ok(pageSrc.includes('"/login?verified=true"'));

  // 5. Resend must NOT swallow HTTP 429/503 errors with .catch(() => null)
  assert.ok(pageSrc.includes('fetchApi("/auth/resend-verification"'));
  assert.ok(!pageSrc.includes('.catch(() => null)'));
});
