/** @type {import('next').NextConfig} */
import { validateStagingFrontendEnv } from "./src/lib/staging-guard.mjs";

validateStagingFrontendEnv(process.env);

const nextConfig = {
  reactStrictMode: true,
  async rewrites() {
    const rawApiUrl = process.env.BACKEND_API_URL || process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
    const backendUrl = rawApiUrl.replace(/\/api\/?$/, '').replace(/\/+$/, '');
    return [
      {
        source: '/api/:path*',
        destination: `${backendUrl}/api/:path*`,
      },
    ];
  },
};

export default nextConfig;
