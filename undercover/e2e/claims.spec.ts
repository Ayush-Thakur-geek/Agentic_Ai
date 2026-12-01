import { expect, test } from "@playwright/test";
test("reviews and signs an over-limit claim", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: /CLM-1003/ }).click();
  await page.getByText("documents", { exact: true }).click();
  await page.getByRole("button", { name: "Process claim" }).click();
  await expect(
    page.getByText("Read claim evidence and policy wording"),
  ).toBeVisible();
  await expect(page.getByText("$1,000.01")).toBeVisible();
  await expect(page.getByText("Unpaid", { exact: true })).toBeVisible();
  await page.reload();
  await page.getByRole("combobox", { name: "Handler" }).selectOption("HND-01");
  await page.getByRole("button", { name: "Sign off payout" }).click();
  await page.getByRole("button", { name: "Record simulated payment" }).click();
  await expect(page.getByText("Simulated payment recorded")).toBeVisible();
  await expect(page.getByText("Signed by Dana Whitfield")).toBeVisible();
});
test("recovers from a failed assessment", async ({ page }) => {
  await page.goto("/#CLM-1004");
  await page.getByRole("button", { name: "Process claim" }).click();
  await expect(page.getByText("failed", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Resume claim" }).click();
  await expect(page.getByText("refer", { exact: true }).first()).toBeVisible();
});
test("shows a decline and read-only views in dark mode", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/#CLM-1002");
  await page.getByRole("button", { name: "Process claim" }).click();
  await expect(
    page.getByText("decline", { exact: true }).first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Instructions" }).focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Agent instructions" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Model leaderboard" }).click();
  await expect(page.getByText("No scored evaluation yet.")).toBeVisible();
});

test("displays the evaluated model and its sample size", async ({ page }) => {
  await page.route("**/api/model-leaderboard", (route) =>
    route.fulfill({
      json: {
        run: "fixture-1",
        models: [
          {
            model: "fixture model",
            correct: 4,
            attempted: 5,
            accuracy: 0.8,
            latency: 1.2,
            failure_rate: 0,
          },
        ],
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Model leaderboard" }).click();
  await expect(page.getByRole("cell", { name: "4 / 5" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "80.0%" })).toBeVisible();
});
