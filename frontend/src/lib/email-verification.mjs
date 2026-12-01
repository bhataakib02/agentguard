import { resolveSiteUrl } from "./staging-guard.mjs";

export const SUPPORTED_EMAIL_VERIFICATION_TYPES = new Set([
  "signup",
  "email",
  "email_change",
  "magiclink",
  "recovery",
  "invite",
]);

function normalizeSearch(searchStr) {
  if (!searchStr || typeof searchStr !== "string") return new URLSearchParams();
  const trimmed = searchStr.startsWith("?") ? searchStr.slice(1) : searchStr;
  return new URLSearchParams(trimmed);
}

function normalizeHash(hashStr) {
  if (!hashStr || typeof hashStr !== "string") return new URLSearchParams();
  const trimmed = hashStr.startsWith("#") ? hashStr.slice(1) : hashStr;
  return new URLSearchParams(trimmed);
}

export function sanitizePostVerifyRedirect(candidatePath, role = "USER") {
  const defaultTarget = role === "SUPER_ADMIN" ? "/platform" : "/dashboard";
  if (!candidatePath || typeof candidatePath !== "string") {
    return defaultTarget;
  }
  const trimmed = candidatePath.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/\\")) {
    return defaultTarget;
  }
  if (/[\r\n\0\\]/.test(trimmed)) {
    return defaultTarget;
  }
  try {
    const parsed = new URL(trimmed, "https://agentguard.local");
    if (parsed.origin !== "https://agentguard.local") {
      return defaultTarget;
    }
    decodeURIComponent(parsed.pathname);
    const cleanPath = `${parsed.pathname}${parsed.search}`;
    if (cleanPath === "/verify-email" || cleanPath.startsWith("/verify-email?")) {
      return defaultTarget;
    }
    return cleanPath || defaultTarget;
  } catch {
    return defaultTarget;
  }
}

export function parseEmailVerificationParams(searchStr = "", hashStr = "") {
  const query = normalizeSearch(searchStr);
  const hash = normalizeHash(hashStr);

  const rawNext = query.get("next") || query.get("redirect") || "";
  const nextPath = sanitizePostVerifyRedirect(rawNext);
  const rawEmail = (query.get("email") || "").trim().toLowerCase();

  const err = query.get("error") || hash.get("error") || "";
  const errCode = query.get("error_code") || hash.get("error_code") || "";
  const errDesc = query.get("error_description") || hash.get("error_description") || "";
  if (err || errCode || errDesc) {
    const lowerCombined = `${err} ${errCode} ${errDesc}`.toLowerCase();
    let userMessage = "The email verification link is invalid or has already been used.";
    if (lowerCombined.includes("expired") || errCode === "otp_expired") {
      userMessage = "Your email verification link has expired. Request a new verification email below.";
    } else if (errDesc) {
      userMessage = errDesc.slice(0, 200);
    }
    return {
      status: "ERROR",
      errorCode: errCode || err || "verification_error",
      message: userMessage,
      email: rawEmail,
      nextPath,
    };
  }

  const code = (query.get("code") || "").trim();
  if (code) {
    return {
      status: "PKCE_CODE",
      code,
      email: rawEmail,
      nextPath,
    };
  }

  const tokenHash = (query.get("token_hash") || hash.get("token_hash") || "").trim();
  const rawType = (query.get("type") || hash.get("type") || "signup").trim().toLowerCase();
  if (tokenHash) {
    if (!SUPPORTED_EMAIL_VERIFICATION_TYPES.has(rawType)) {
      return {
        status: "ERROR",
        errorCode: "unsupported_type",
        message: "Unsupported email verification link type.",
        email: rawEmail,
        nextPath,
      };
    }
    return {
      status: "TOKEN_HASH",
      tokenHash,
      type: rawType,
      email: rawEmail,
      nextPath,
    };
  }

  const accessToken = (hash.get("access_token") || "").trim();
  const refreshToken = (hash.get("refresh_token") || "").trim();
  if (accessToken) {
    return {
      status: "IMPLICIT_SESSION",
      accessToken,
      refreshToken,
      type: SUPPORTED_EMAIL_VERIFICATION_TYPES.has(rawType) ? rawType : "signup",
      email: rawEmail,
      nextPath,
    };
  }

  return {
    status: "MISSING",
    email: rawEmail,
    nextPath,
  };
}

export function buildEmailRedirectTo(env = {}, browserOrigin = "") {
  const configuredSite = resolveSiteUrl(env);
  if (
    env.NEXT_PUBLIC_SITE_URL &&
    typeof env.NEXT_PUBLIC_SITE_URL === "string" &&
    env.NEXT_PUBLIC_SITE_URL.trim()
  ) {
    return `${configuredSite}/verify-email`;
  }
  if (browserOrigin && typeof browserOrigin === "string") {
    return `${browserOrigin.replace(/\/+$/, "")}/verify-email`;
  }
  return `${configuredSite}/verify-email`;
}
