export const PROD_SUPABASE_REF = "xjragvyzlailmtfwjfnm";
export const PROD_SUPABASE_URL = "https://xjragvyzlailmtfwjfnm.supabase.co";
export const PROD_SUPABASE_ANON_KEY = "sb_publishable_ShxAT_hZy_0hMbhdceiw0A_7zB8Xjmq";
export const PROD_SITE_URL = "https://agentguard-beta-ten.vercel.app";

export const PROD_API_HOSTS = [
  "agentguard-backend.onrender.com",
  "agentguard-spfg.onrender.com",
  "api.agentguard.io",
];

export const PROD_FRONTEND_HOSTS = [
  "agentguard-beta-ten.vercel.app",
  "agentguard.vercel.app",
];

function cleanStr(value) {
  return typeof value === "string" ? value.trim() : "";
}

function containsProhibitedHost(urlValue, prohibitedHosts) {
  const lower = cleanStr(urlValue).toLowerCase();
  if (!lower) return false;
  return prohibitedHosts.some((host) => lower.includes(host));
}

export function isStagingEnv(env = {}) {
  const appEnv = cleanStr(env.NEXT_PUBLIC_APP_ENV).toLowerCase();
  const nextEnv = cleanStr(env.NEXT_PUBLIC_ENVIRONMENT).toLowerCase();
  const vercelEnv = cleanStr(env.VERCEL_ENV).toLowerCase();
  const pubVercelEnv = cleanStr(env.NEXT_PUBLIC_VERCEL_ENV).toLowerCase();
  const commitRef = cleanStr(env.VERCEL_GIT_COMMIT_REF).toLowerCase();
  const apiUrl = cleanStr(env.NEXT_PUBLIC_API_URL).toLowerCase();
  const wsUrl = cleanStr(env.NEXT_PUBLIC_WS_URL).toLowerCase();
  const siteUrl = cleanStr(env.NEXT_PUBLIC_SITE_URL).toLowerCase();

  return (
    appEnv === "staging" ||
    nextEnv === "staging" ||
    vercelEnv === "preview" ||
    pubVercelEnv === "preview" ||
    commitRef === "staging" ||
    apiUrl.includes("staging") ||
    wsUrl.includes("staging") ||
    siteUrl.includes("staging")
  );
}

export function validateStagingFrontendEnv(env = {}) {
  if (!isStagingEnv(env)) {
    return { isStaging: false };
  }

  const sbUrl = cleanStr(env.NEXT_PUBLIC_SUPABASE_URL);
  const sbKey = cleanStr(env.NEXT_PUBLIC_SUPABASE_ANON_KEY) || cleanStr(env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY);
  const apiUrl = cleanStr(env.NEXT_PUBLIC_API_URL);
  const wsUrl = cleanStr(env.NEXT_PUBLIC_WS_URL);
  const siteUrl = cleanStr(env.NEXT_PUBLIC_SITE_URL);
  const backendApiUrl = cleanStr(env.BACKEND_API_URL);

  if (!sbUrl || !sbUrl.startsWith("https://") || sbUrl.toLowerCase().includes(PROD_SUPABASE_REF) || sbUrl.toLowerCase().includes("your-")) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_SUPABASE_URL is missing, invalid, or points to production Supabase."
    );
  }

  if (!sbKey || sbKey === PROD_SUPABASE_ANON_KEY || sbKey.toLowerCase().startsWith("your-")) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_SUPABASE_ANON_KEY is missing or uses the production key."
    );
  }

  if (!apiUrl || (!apiUrl.startsWith("https://") && !apiUrl.startsWith("http://"))) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_API_URL is required in staging."
    );
  }
  if (containsProhibitedHost(apiUrl, [...PROD_API_HOSTS, ...PROD_FRONTEND_HOSTS])) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_API_URL cannot point to a production host."
    );
  }

  if (backendApiUrl && containsProhibitedHost(backendApiUrl, [...PROD_API_HOSTS, ...PROD_FRONTEND_HOSTS])) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: BACKEND_API_URL cannot point to a production host."
    );
  }

  if (!wsUrl || (!wsUrl.startsWith("wss://") && !wsUrl.startsWith("ws://"))) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_WS_URL is required in staging."
    );
  }
  if (containsProhibitedHost(wsUrl, [...PROD_API_HOSTS, ...PROD_FRONTEND_HOSTS])) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_WS_URL cannot point to a production host."
    );
  }

  if (!siteUrl || (!siteUrl.startsWith("https://") && !siteUrl.startsWith("http://"))) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_SITE_URL is required in staging and cannot default to production."
    );
  }
  if (containsProhibitedHost(siteUrl, [...PROD_FRONTEND_HOSTS, ...PROD_API_HOSTS])) {
    throw new Error(
      "[AgentGuard Staging Isolation Error] Staging/Preview build aborted: NEXT_PUBLIC_SITE_URL cannot reference the production domain."
    );
  }

  return {
    isStaging: true,
    supabaseUrl: sbUrl,
    supabaseAnonKey: sbKey,
    apiUrl: apiUrl.replace(/\/+$/, ""),
    wsUrl,
    siteUrl: siteUrl.replace(/\/+$/, ""),
  };
}

export function resolveSupabaseConfig(env = {}) {
  const staging = isStagingEnv(env);
  const rawUrl = cleanStr(env.NEXT_PUBLIC_SUPABASE_URL);
  const rawKey = cleanStr(env.NEXT_PUBLIC_SUPABASE_ANON_KEY) || cleanStr(env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY);

  if (staging) {
    if (!rawUrl || !rawUrl.startsWith("https://") || rawUrl.toLowerCase().includes(PROD_SUPABASE_REF) || rawUrl.toLowerCase().includes("your-")) {
      throw new Error(
        "[AgentGuard Staging Isolation Error] NEXT_PUBLIC_SUPABASE_URL is missing or references the production Supabase project in a staging/preview build."
      );
    }
    if (!rawKey || rawKey === PROD_SUPABASE_ANON_KEY || rawKey.toLowerCase().startsWith("your-")) {
      throw new Error(
        "[AgentGuard Staging Isolation Error] NEXT_PUBLIC_SUPABASE_ANON_KEY is missing or matches the production key in a staging/preview build."
      );
    }
    return { url: rawUrl, anonKey: rawKey };
  }

  return {
    url: rawUrl || PROD_SUPABASE_URL,
    anonKey: rawKey || PROD_SUPABASE_ANON_KEY,
  };
}

export function resolveApiBaseUrl(env = {}) {
  const rawApi = cleanStr(env.NEXT_PUBLIC_API_URL);
  if (isStagingEnv(env)) {
    if (!rawApi || containsProhibitedHost(rawApi, [...PROD_API_HOSTS, ...PROD_FRONTEND_HOSTS])) {
      throw new Error(
        "[AgentGuard Staging Isolation Error] Staging runtime requires a non-production NEXT_PUBLIC_API_URL."
      );
    }
    return rawApi.replace(/\/+$/, "");
  }
  return (rawApi || "http://localhost:8000/api").replace(/\/+$/, "");
}

export function resolveWsUrl(env = {}) {
  const rawWs = cleanStr(env.NEXT_PUBLIC_WS_URL);
  if (isStagingEnv(env)) {
    if (!rawWs || containsProhibitedHost(rawWs, [...PROD_API_HOSTS, ...PROD_FRONTEND_HOSTS])) {
      throw new Error(
        "[AgentGuard Staging Isolation Error] Staging runtime requires a non-production NEXT_PUBLIC_WS_URL."
      );
    }
    return rawWs;
  }
  return rawWs || "ws://localhost:8000/ws";
}

export function resolveSiteUrl(env = {}) {
  const rawSite = cleanStr(env.NEXT_PUBLIC_SITE_URL);
  if (isStagingEnv(env)) {
    if (!rawSite || containsProhibitedHost(rawSite, [...PROD_FRONTEND_HOSTS, ...PROD_API_HOSTS])) {
      throw new Error(
        "[AgentGuard Staging Isolation Error] Staging environment requires an explicit non-production NEXT_PUBLIC_SITE_URL."
      );
    }
    return rawSite.replace(/\/+$/, "");
  }
  return (rawSite || PROD_SITE_URL).replace(/\/+$/, "");
}
