import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

// The dev server proxies API and WebSocket traffic to the coordinator so the
// dashboard is origin-free — the same relative URLs work behind nginx in the
// container image.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    port: 8401,
    proxy: {
      "/api": {
        target: "http://localhost:8400",
        changeOrigin: true,
        ws: true,
      },
    },
  },
});
