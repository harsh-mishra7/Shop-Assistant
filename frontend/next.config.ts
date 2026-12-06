import type { NextConfig } from "next";

// The backend the browser never talks to directly: every /api/* request is
// forwarded there, so cookies and chat calls stay on this origin.
const BACKEND_URL = (process.env.BACKEND_URL ?? "http://localhost:8000").replace(/\/+$/, "");

const nextConfig: NextConfig = {
  experimental: {
    // Sending a chat message waits for the agent (up to about a minute), and
    // reading documents takes as long. The default for forwarded requests is 30 s.
    proxyTimeout: 120_000,
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` }];
  },
  async headers() {
    return [
      {
        // Everything except the chat page (/widget) and its loader script.
        // /widget gets a per-store frame-ancestors value from proxy.ts.
        source: "/((?!widget(?:$|[/?.])).*)",
        headers: [
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
