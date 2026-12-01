/** @type {import('next').NextConfig} */
const nextConfig = {
  // Do not advertise the framework.
  poweredByHeader: false,
  // Rewrite proxy defaults to a 30s timeout, which drops slow AI generations with ECONNRESET.
  experimental: {
    proxyTimeout: 120000,
  },
  typescript: {
    ignoreBuildErrors: false,
  },
  eslint: {
    ignoreDuringBuilds: true,
  },
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          // Allow unload to suppress "Permissions policy violation: unload is not allowed" warnings
          { key: "Permissions-Policy", value: "unload=*" },
          // Browsers keep using HTTPS for a year, subdomains included.
          { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          // Only this site may put the app in a frame (clickjacking). No other CSP directive: it must not block scripts.
          { key: "Content-Security-Policy", value: "frame-ancestors 'self'" },
        ],
      },
    ];
  },
  async rewrites() {
    const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
    return [
      // Proxy /api/* → backend (covers routes like /api/tcf/transcribe-audio)
      {
        source: "/api/:path*",
        destination: `${apiBase}/api/:path*`,
      },
      // Proxy /audio/* → backend static audio files (avoids browser CORS on audio)
      {
        source: "/audio/:path*",
        destination: `${apiBase}/audio/:path*`,
      },
      // Proxy bare backend routes (no /api prefix) that the api.ts service uses
      // e.g. /signup, /login, /tcf/*, /learn/*, /ai/chat, etc.
      {
        source: "/:path((?!_next|favicon|api|audio|version).*)",
        destination: `${apiBase}/:path*`,
      },
    ];
  },
};

export default nextConfig;
