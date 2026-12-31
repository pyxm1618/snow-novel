import { defineConfig } from "@playwright/test";
const port = Number(process.env.WEB_TEST_PORT || 58142);
export default defineConfig({
  testDir: "tests",
  workers: 1,
  outputDir: process.env.WEB_TEST_OUTPUT || "test-results",
  timeout: 40000,
  use: {
    baseURL: "http://127.0.0.1:" + port,
    channel: process.env.PW_CHANNEL || "chrome",
    viewport: { width: 1440, height: 900 },
    locale: "zh-CN",
  },
  webServer: {
    command:
      "./node_modules/.bin/vite --host 127.0.0.1 --strictPort --port " + port,
    port,
  },
});
