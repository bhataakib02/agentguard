import type { StagingGuardEnv } from "./staging-guard";

export type VerificationParseResult =
  | {
      status: "ERROR";
      errorCode: string;
      message: string;
      email: string;
      nextPath: string;
    }
  | {
      status: "PKCE_CODE";
      code: string;
      email: string;
      nextPath: string;
    }
  | {
      status: "TOKEN_HASH";
      tokenHash: string;
      type: "signup" | "email" | "email_change" | "magiclink" | "recovery" | "invite";
      email: string;
      nextPath: string;
    }
  | {
      status: "IMPLICIT_SESSION";
      accessToken: string;
      refreshToken: string;
      type: string;
      email: string;
      nextPath: string;
    }
  | {
      status: "MISSING";
      email: string;
      nextPath: string;
    };

export const SUPPORTED_EMAIL_VERIFICATION_TYPES: Set<string>;
export function sanitizePostVerifyRedirect(candidatePath: string | null | undefined, role?: string): string;
export function parseEmailVerificationParams(searchStr?: string, hashStr?: string): VerificationParseResult;
export function buildEmailRedirectTo(env?: StagingGuardEnv, browserOrigin?: string): string;
