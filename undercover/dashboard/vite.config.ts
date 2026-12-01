import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    strictPort: true,
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    coverage: {
      provider: "v8",
      reportsDirectory: "../coverage/dashboard",
      include: ["**/*.tsx", "**/*.ts"],
      exclude: ["**/*.test.*", "vite.config.ts"],
      thresholds: { lines: 80, statements: 80, functions: 80, branches: 80 },
    },
  },
});
