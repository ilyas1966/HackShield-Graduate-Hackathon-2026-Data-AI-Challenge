import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
test("upload a dossier, analyze it, resolve evidence and download the letter", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims overview" }),
  ).toBeVisible();
  await page
    .getByRole("link", { name: "New claim", exact: true })
    .last()
    .click();
  const id = "BROWSER-" + Date.now();
  await page.getByLabel("Claim reference").fill(id);
  await page.getByLabel("Loss date").fill("2026-09-12");
  await page.getByLabel("Declared amount").fill("1850");
  await page
    .getByLabel("Claimant statement")
    .fill("A collision with a bollard.");
  await page.getByLabel("Policy reference").fill("AUTO-TEST");
  await page.getByLabel("Coverage codes").fill("collision_damage");
  await page.getByLabel("Effective from").fill("2026-01-01");
  await page.getByLabel("Effective through").fill("2026-12-31");
  await page.getByLabel("Deductible").fill("300");
  await page
    .getByLabel("Policy wording")
    .setInputFiles(
      "../data/synthetic-dataset/contracts/auto-policy-synthetic.md",
    );
  await page.getByLabel("Supporting files").setInputFiles({
    name: "garage.txt",
    mimeType: "text/plain",
    buffer: Buffer.from(
      "Estimate total: 1850 EUR\nEstimate date: 2026-09-14\n",
    ),
  });
  await page.getByRole("button", { name: "Submit dossier" }).click();
  await page.getByRole("button", { name: "Run analysis" }).click();
  await expect(
    page.getByRole("heading", { name: "Specialist findings" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Decision & evidence" }).click();
  await expect(page.getByText("€1,550.00", { exact: true })).toBeVisible();
  await page
    .getByRole("link", { name: "ev-repair-estimate", exact: true })
    .click();
  await expect(page.locator("#e-ev-repair-estimate")).toContainText(
    "garage.txt",
  );
  await page.getByRole("button", { name: "Decision letter" }).click();
  await expect(page.locator(".letter")).toContainText("EUR 1,550.00");
  const promise = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download text" }).click();
  const path = await (await promise).path();
  expect(readFileSync(path!, "utf8")).toContain("C-05");
  await page.emulateMedia({ media: "print" });
  await expect(page.locator("aside")).toBeHidden();
  await expect(page.locator(".letter")).toContainText(id);
  expect((await page.pdf({ format: "A4" })).subarray(0, 5).toString()).toEqual(
    "%PDF-",
  );
});
test("recorded case reads the stored question at mobile width", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/#/claim/R65");
  await expect(page.getByText(/courtesy van/).first()).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
});
