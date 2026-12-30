import { defineConfig } from "@playwright/test";
import suite from "./playwright.config";

// The walkthrough starts with the original ¥299.00 balance. Run it on its own
// isolated test servers and fresh store, independent of workflow.spec.ts.
export default defineConfig(suite, {
  testDir: "./scripts",
  testMatch: "receipt.spec.ts",
  outputDir: "./output/playwright/receipt-results",
  reporter: [["list"]],
});
