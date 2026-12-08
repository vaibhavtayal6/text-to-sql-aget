import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // One small self-contained server (node server.js) for the Docker image.
  output: "standalone",
  // Every page here is per-user and behind a login, so there is nothing to prerender
  // or cache: Cache Components stays off and pages render on demand.
  cacheComponents: false,
  // Gzip would buffer the Server-Sent Events stream of agent steps.
  compress: false,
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
