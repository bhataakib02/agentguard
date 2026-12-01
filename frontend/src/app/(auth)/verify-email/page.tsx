"use client";

import React, { useState, useEffect, useRef, Suspense } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { supabase } from "@/lib/supabase";
import { fetchApi, getSiteUrl } from "@/lib/api";
import {
  parseEmailVerificationParams,
  sanitizePostVerifyRedirect,
} from "@/lib/email-verification.mjs";
import {
  Mail,
  CheckCircle2,
  AlertTriangle,
  RefreshCw,
  ArrowRight,
  ShieldCheck,
} from "lucide-react";

type VerifyUiState = "VERIFYING" | "SUCCESS" | "ERROR" | "MISSING";

function VerifyEmailContent() {
  const router = useRouter();
  const [uiState, setUiState] = useState<VerifyUiState>("VERIFYING");
  const [statusMessage, setStatusMessage] = useState<string>(
    "Verifying your email confirmation link..."
  );
  const [redirectTarget, setRedirectTarget] = useState<string>("/dashboard");
  const [email, setEmail] = useState<string>("");
  const [resendLoading, setResendLoading] = useState<boolean>(false);
  const [resendNotice, setResendNotice] = useState<string | null>(null);
  const [resendError, setResendError] = useState<string | null>(null);
  const [cooldown, setCooldown] = useState<number>(0);
  const verificationStartedRef = useRef<boolean>(false);
  const isMountedRef = useRef<boolean>(false);

  useEffect(() => {
    let timer: NodeJS.Timeout;
    if (cooldown > 0) {
      timer = setTimeout(() => setCooldown((prev) => prev - 1), 1000);
    }
    return () => clearTimeout(timer);
  }, [cooldown]);

  useEffect(() => {
    isMountedRef.current = true;
    // React 18 StrictMode double-invokes mount effects; guard against re-parsing after URL scrub
    // or double-consuming single-use verification tokens/PKCE codes.
    if (verificationStartedRef.current) {
      return () => {
        isMountedRef.current = false;
      };
    }
    verificationStartedRef.current = true;

    const completeVerification = async () => {
      const parsed = parseEmailVerificationParams(
        window.location.search,
        window.location.hash
      );

      // Immediately remove callback tokens/codes from URL history and Referer exposure
      if (window.location.search || window.location.hash) {
        window.history.replaceState(null, "", window.location.pathname);
      }

      if (parsed.email && isMountedRef.current) {
        setEmail(parsed.email);
      }

      if (parsed.status === "ERROR") {
        if (isMountedRef.current) {
          setUiState("ERROR");
          setStatusMessage(
            parsed.message || "The email verification link is invalid or expired."
          );
        }
        return;
      }

      if (parsed.status === "MISSING") {
        if (isMountedRef.current) {
          setUiState("MISSING");
          setStatusMessage(
            "No verification token was found in this link. Open the verification email from your inbox or request a fresh link below."
          );
        }
        return;
      }

      try {
        let verifiedSessionToken: string | null = null;
        let verifiedUserId: string | undefined;
        let verifiedEmail: string | undefined;

        if (parsed.status === "PKCE_CODE" && parsed.code) {
          const { data, error } = await supabase.auth.exchangeCodeForSession(parsed.code);
          if (error) throw new Error(error.message);
          verifiedSessionToken = data?.session?.access_token ?? null;
          verifiedUserId = data?.user?.id ?? data?.session?.user?.id;
          verifiedEmail = data?.user?.email ?? data?.session?.user?.email;
        } else if (parsed.status === "TOKEN_HASH" && parsed.tokenHash) {
          const otpType = (parsed.type || "signup") as
            | "signup"
            | "email"
            | "email_change"
            | "magiclink"
            | "recovery"
            | "invite";
          const { data, error } = await supabase.auth.verifyOtp({
            token_hash: parsed.tokenHash,
            type: otpType,
          });
          if (error) throw new Error(error.message);
          verifiedSessionToken = data?.session?.access_token ?? null;
          verifiedUserId = data?.user?.id ?? data?.session?.user?.id;
          verifiedEmail = data?.user?.email ?? data?.session?.user?.email;
        } else if (parsed.status === "IMPLICIT_SESSION" && parsed.accessToken) {
          if (parsed.refreshToken) {
            const { data, error } = await supabase.auth.setSession({
              access_token: parsed.accessToken,
              refresh_token: parsed.refreshToken,
            });
            if (error) throw new Error(error.message);
            verifiedSessionToken = data?.session?.access_token ?? parsed.accessToken;
            verifiedUserId = data?.user?.id ?? data?.session?.user?.id;
            verifiedEmail = data?.user?.email ?? data?.session?.user?.email;
          } else {
            const { data, error } = await supabase.auth.getUser(parsed.accessToken);
            if (error || !data?.user) {
              throw new Error(error?.message || "Invalid or expired verification session.");
            }
            verifiedSessionToken = parsed.accessToken;
            verifiedUserId = data.user.id;
            verifiedEmail = data.user.email;
          }
        }

        let resolvedRole = "USER";
        let hasSyncedSession = false;
        if (verifiedSessionToken && verifiedEmail) {
          try {
            const backendProfile = await fetchApi("/auth/login", {
              method: "POST",
              headers: {
                Authorization: `Bearer ${verifiedSessionToken}`,
              },
              body: JSON.stringify({
                email: verifiedEmail,
                auth_user_id: verifiedUserId,
              }),
            });
            const finalToken = backendProfile?.access_token;
            if (finalToken) {
              const secureAttr =
                window.location.protocol === "https:" ? "; Secure" : "";
              document.cookie = `agentguard_token=${finalToken}; path=/; max-age=86400; SameSite=Lax${secureAttr}`;
              localStorage.setItem("agentguard_token", finalToken);
              resolvedRole = backendProfile?.role || "USER";
              hasSyncedSession = true;
            }
          } catch {
            hasSyncedSession = false;
          }
        }

        if (isMountedRef.current) {
          if (verifiedEmail) setEmail(verifiedEmail);
          const safeDest = hasSyncedSession
            ? sanitizePostVerifyRedirect(parsed.nextPath, resolvedRole)
            : "/login?verified=true";
          setRedirectTarget(safeDest);
          setUiState("SUCCESS");
          setStatusMessage(
            hasSyncedSession
              ? "Your email address has been verified cleanly."
              : "Your email address has been verified. Please sign in to continue."
          );
        }
      } catch (err: any) {
        if (isMountedRef.current) {
          setUiState("ERROR");
          setStatusMessage(
            err?.message || "Verification failed: link may be invalid or expired."
          );
        }
      }
    };

    completeVerification();

    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const handleResend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (cooldown > 0 || resendLoading) return;

    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail) {
      setResendError("Please enter your account email address.");
      return;
    }

    setResendLoading(true);
    setResendNotice(null);
    setResendError(null);

    try {
      await fetchApi("/auth/resend-verification", {
        method: "POST",
        body: JSON.stringify({ email: cleanEmail }),
      });

      const siteOrigin = getSiteUrl().replace(/\/+$/, "");
      const { error: resendErr } = await supabase.auth.resend({
        type: "signup",
        email: cleanEmail,
        options: {
          emailRedirectTo: `${siteOrigin}/verify-email`,
        },
      });
      if (resendErr) {
        throw new Error(resendErr.message);
      }

      setResendNotice("A fresh verification email has been dispatched to your inbox.");
      setCooldown(120);
    } catch (err: any) {
      setResendError(err?.message || "Unable to resend verification email.");
    } finally {
      setResendLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[20px] sm:text-[24px] font-bold text-[#1F1F1F] tracking-tight">
          {uiState === "SUCCESS"
            ? "Email Verified"
            : uiState === "VERIFYING"
            ? "Verifying Email"
            : "Email Verification"}
        </h1>
        <p className="text-[12px] sm:text-[13px] text-[#666666] mt-0.5">
          Confirming your identity with AGENTGUARD Runtime Control Plane
        </p>
      </div>

      {uiState === "VERIFYING" && (
        <div className="p-5 bg-[#FCFCFA] border border-[#E8E8E4] rounded-[12px] flex items-center gap-3 text-[13px] text-[#4B5563]">
          <RefreshCw className="w-5 h-5 animate-spin text-[#2E9D50] flex-shrink-0" />
          <span>{statusMessage}</span>
        </div>
      )}

      {uiState === "SUCCESS" && (
        <div className="space-y-4">
          <div className="p-4 bg-[#EBF7ED] border border-[#2E9D50]/30 rounded-[12px] flex items-start gap-3">
            <CheckCircle2 className="w-5 h-5 text-[#2E9D50] mt-0.5 flex-shrink-0" />
            <div className="space-y-1">
              <p className="text-[13px] font-bold text-[#1F1F1F]">{statusMessage}</p>
              {email && (
                <p className="text-[12px] text-[#4B5563]">Verified account: {email}</p>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={() => router.push(redirectTarget)}
            className="w-full py-2.5 px-4 bg-[#2E9D50] hover:bg-[#237A3C] text-white font-bold text-[13px] rounded-[8px] transition-colors flex items-center justify-center gap-2 shadow-sm"
          >
            <ShieldCheck className="w-4 h-4" />
            <span>Continue to Workspace</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </div>
      )}

      {(uiState === "ERROR" || uiState === "MISSING") && (
        <div className="space-y-5">
          <div
            className={`p-4 rounded-[12px] border flex items-start gap-3 ${
              uiState === "ERROR"
                ? "bg-[#FEF2F2] border-[#DC2626]/30 text-[#991B1B]"
                : "bg-[#FFFBEB] border-[#D97706]/30 text-[#92400E]"
            }`}
          >
            <AlertTriangle className="w-5 h-5 mt-0.5 flex-shrink-0" />
            <p className="text-[12px] sm:text-[13px] font-semibold leading-relaxed">
              {statusMessage}
            </p>
          </div>

          {resendNotice && (
            <div className="p-3 bg-[#EBF7ED] border border-[#2E9D50]/30 rounded-[8px] text-[12px] text-[#237A3C] font-semibold">
              {resendNotice}
            </div>
          )}

          {resendError && (
            <div className="p-3 bg-[#FEF2F2] border border-[#DC2626]/30 rounded-[8px] text-[12px] text-[#DC2626] font-semibold">
              {resendError}
            </div>
          )}

          <form onSubmit={handleResend} className="space-y-4">
            <div className="space-y-1.5">
              <label className="text-[12px] font-bold text-[#1F1F1F]">
                Account Email Address
              </label>
              <div className="relative">
                <Mail className="w-4 h-4 text-[#888888] absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="user@enterprise.ai"
                  className="w-full pl-9 pr-3 py-2 text-[13px] border border-[#D4D4CE] rounded-[8px] bg-white focus:outline-none focus:ring-2 focus:ring-[#2E9D50]/30 focus:border-[#2E9D50]"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={resendLoading || cooldown > 0}
              className="w-full py-2.5 px-4 bg-[#2E9D50] hover:bg-[#237A3C] disabled:opacity-60 text-white font-bold text-[13px] rounded-[8px] transition-colors flex items-center justify-center gap-2 shadow-sm"
            >
              <RefreshCw className={`w-4 h-4 ${resendLoading ? "animate-spin" : ""}`} />
              <span>
                {cooldown > 0
                  ? `Resend Available in ${cooldown}s`
                  : resendLoading
                  ? "Sending Verification Email..."
                  : "Resend Verification Link"}
              </span>
            </button>
          </form>
        </div>
      )}

      <div className="pt-4 border-t border-[#F0F0EC] flex items-center justify-between text-[12px] text-[#666666]">
        <Link href="/login" className="text-[#2E9D50] hover:underline font-bold">
          Back to Sign In
        </Link>
        <Link href="/register" className="hover:underline">
          Create Workspace
        </Link>
      </div>
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-center text-[13px] text-[#666666]">
          Loading verification flow...
        </div>
      }
    >
      <VerifyEmailContent />
    </Suspense>
  );
}
