/** @type {import('next').NextConfig} */
const nextConfig = {
  output: "standalone",
  // Pin the file-tracing root to this app dir. Next 15+ otherwise infers the
  // workspace root from sibling lockfiles (monorepo) and nests the standalone
  // output under that path, which breaks the Dockerfile's
  // `COPY .next/standalone ./` + `CMD ["node","server.js"]`.
  outputFileTracingRoot: __dirname,
  images: { unoptimized: true },
  async redirects() {
    return [
      // Analytics moved to be the default Dashboard. Keep old bookmarks alive.
      {
        source: "/dashboard/analytics",
        destination: "/dashboard",
        permanent: false,
      },
    ];
  },
  async headers() {
    // Prevent clickjacking: disallow embedding any page (incl. /login) in a frame.
    // Exception: the proxied Grafana may be framed by the dashboard page itself.
    const noStoreHeaders = [
      { key: "Cache-Control", value: "private, no-store" },
    ];
    return [
      {
        source: "/(.*)?",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
        ],
      },
      // Keep authenticated admin and internal API responses out of the browser HTTP disk cache.
      // Intentionally excludes /api/public/* and /api/grafana/jwks, which set explicit public caching.
      { source: "/api/omi/:path*", headers: noStoreHeaders },
      { source: "/api/organizations/:path*", headers: noStoreHeaders },
      { source: "/api/distributors/:path*", headers: noStoreHeaders },
      { source: "/api/agent/:path*", headers: noStoreHeaders },
      { source: "/api/internal/:path*", headers: noStoreHeaders },
    ];
  },
};

module.exports = nextConfig;
