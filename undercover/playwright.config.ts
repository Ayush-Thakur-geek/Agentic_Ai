import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./e2e",
  use: { baseURL: "http://127.0.0.1:15173" },
  webServer: [
    {
      command:
        "node root-command.mjs uv run -m uvicorn undercover.backend.tests.browser_app:app --port 18000",
      url: "http://127.0.0.1:18000/api/health",
      reuseExistingServer: false,
    },
    {
      command: "npm run dev:dashboard -- --port 15173 --mode e2e",
      env: {
        UNDERCOVER_VITE_CACHE: "../node_modules/.vite-e2e",
        UNDERCOVER_BACKEND_ORIGIN: "http://127.0.0.1:18000",
      },
      url: "http://127.0.0.1:15173/api/health",
      reuseExistingServer: false,
    },
  ],
});
