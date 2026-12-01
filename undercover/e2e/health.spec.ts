import { expect, test } from "@playwright/test";
test("shows the service connection", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("status")).toHaveText("Service available");
});
