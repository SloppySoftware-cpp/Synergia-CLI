import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies /api to the backend so the browser talks to one origin.
// Production serves the static build behind the same reverse proxy as the API.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5186,
    host: "127.0.0.1",
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
