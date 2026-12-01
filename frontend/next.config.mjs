/** @type {import('next').NextConfig} */
import {
  isStagingEnv,
  resolveApiBaseUrl,
  resolveSiteUrl,
  resolveSupabaseConfig,
  resolveWsUrl,
  validateStagingFrontendEnv,
} from "./src/lib/staging-guard.mjs";

validateStagingFrontendEnv(process.env);

function extractOrigin(rawUrl) {
  if (!rawUrl || typeof rawUrl !== "string") return null;
  try {
    return new URL(rawUrl.trim()).origin;
  } catch {
    return null;
  }
}

function buildSecurityHeaders() {
  const isDev = process.env.NODE_ENV === "development";
  const isStaging = isStagingEnv(process.env);
  const apiUrl = resolveApiBaseUrl(process.env);
  const wsUrl = resolveWsUrl(process.env);
  const sbConfig = resolveSupabaseConfig(process.env);
  const siteUrl = resolveSiteUrl(process.env);

  const connectSources = new Set(["'self'"]);
  for (const candidate of [apiUrl, wsUrl, sbConfig?.url]) {
    const origin = extractOrigin(candidate);
    if (origin) {
      connectSources.add(origin);
      if (candidate === sbConfig?.url && origin.startsWith("https://")) {
        connectSources.add(origin.replace("https://", "wss://"));
      }
    }
  }
  if (!isStaging && isDev) {
    connectSources.add("http://localhost:8000");
    connectSources.add("ws://localhost:8000");
  }

  // Next.js App Router relies on inline hydration scripts and component inline styles (e.g. Recharts)
  // unless full per-request nonce SSR is wired across every route; avoid 'unsafe-eval' outside dev.
  const scriptSrc = isDev
    ? "script-src 'self' 'unsafe-inline' 'unsafe-eval'"
    : "script-src 'self' 'unsafe-inline'";

  const cspDirectives = [
    "default-src 'self'",
    scriptSrc,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob: https:",
    "font-src 'self' data:",
    `connect-src ${Array.from(connectSources).join(" ")}`,
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ];

  const headers = [
    { key: "X-Content-Type-Options", value: "nosniff" },
    { key: "X-Frame-Options", value: "DENY" },
    { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
    { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
    { key: "Content-Security-Policy", value: cspDirectives.join("; ") },
  ];

  const httpsDeployment =
    siteUrl.startsWith("https://") &&
    (!isDev || Boolean(process.env.VERCEL_ENV) || isStaging);
  if (httpsDeployment) {
    headers.push({
      key: "Strict-Transport-Security",
      value: "max-age=31536000; includeSubDomains",
    });
  }

  return headers;
}

const nextConfig = {
  reactStrictMode: true,
  async headers() {
    const securityHeaders = buildSecurityHeaders();
    return [
      {
        source: "/:path*",
        headers: securityHeaders,
      },
    ];
  },
  async rewrites() {
    const rawApiUrl = process.env.BACKEND_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
    const backendUrl = rawApiUrl.replace(/\/api\/?$/, "").replace(/\/+$/, "");
    return [
      {
        source: "/api/:path*",
        destination: `${backendUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
