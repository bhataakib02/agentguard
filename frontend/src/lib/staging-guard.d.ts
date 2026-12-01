export interface FrontendEnvInput {
  NEXT_PUBLIC_APP_ENV?: string;
  NEXT_PUBLIC_ENVIRONMENT?: string;
  VERCEL_ENV?: string;
  NEXT_PUBLIC_VERCEL_ENV?: string;
  VERCEL_GIT_COMMIT_REF?: string;
  NEXT_PUBLIC_SUPABASE_URL?: string;
  NEXT_PUBLIC_SUPABASE_ANON_KEY?: string;
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY?: string;
  NEXT_PUBLIC_API_URL?: string;
  NEXT_PUBLIC_WS_URL?: string;
  NEXT_PUBLIC_SITE_URL?: string;
  BACKEND_API_URL?: string;
}

export const PROD_SUPABASE_REF: string;
export const PROD_SUPABASE_URL: string;
export const PROD_SUPABASE_ANON_KEY: string;
export const PROD_SITE_URL: string;
export const PROD_API_HOSTS: string[];
export const PROD_FRONTEND_HOSTS: string[];

export function isStagingEnv(env?: FrontendEnvInput): boolean;
export function validateStagingFrontendEnv(env?: FrontendEnvInput): {
  isStaging: boolean;
  supabaseUrl?: string;
  supabaseAnonKey?: string;
  apiUrl?: string;
  wsUrl?: string;
  siteUrl?: string;
};
export function resolveSupabaseConfig(env?: FrontendEnvInput): {
  url: string;
  anonKey: string;
};
export function resolveApiBaseUrl(env?: FrontendEnvInput): string;
export function resolveWsUrl(env?: FrontendEnvInput): string;
export function resolveSiteUrl(env?: FrontendEnvInput): string;
