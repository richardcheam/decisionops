import { defineConfig } from "vite";
export default defineConfig({
  build: {
    // Ship every font as a file. Inlined `data:` fonts are blocked by the
    // strict `default-src 'self'` Content-Security-Policy in production.
    assetsInlineLimit: (file) => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined),
  },
  server: {
    proxy: {
      "/demo-api": "http://127.0.0.1:8000",
      "/api": "http://127.0.0.1:8000",
      "/customer-api": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
});
