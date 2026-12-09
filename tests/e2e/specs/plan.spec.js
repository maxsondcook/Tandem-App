// What the plan screen shows when the world isn't perfect.
import { expect, expectNoWords, pickPlace, planTrip, runUntil, scenario, test } from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

test("save a Home destination and fill it again after reload [A2]", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#save-home")).toBeDisabled();

  await pickPlace(page, "to", "10 Home");
  const saved = await page.locator("#d-addr").inputValue();
  await page.click("#save-home");
  await expect(page.locator("#home-shortcut")).toHaveText("To home");
  await expect(page.locator(".home-notice")).toHaveText("Home saved on this device.");

  await page.reload();
  await page.locator("#d-addr").fill("");
  await page.click("#home-shortcut");
  await expect(page.locator("#d-addr")).toHaveValue(saved);
  await expect(page.locator(".home-notice")).toHaveText("Home filled in.");
});

test("save a labeled place and fill it again after reload [A2]", async ({ page }) => {
  await page.goto("/");
  await page.click("#saved-places-toggle");
  await page.locator("#place-address").fill("99 Work");
  const suggestion = page.locator("#place-address-list [role=option]").first();
  await runUntil(page, suggestion, { ms: 5000, step: 100 });
  await suggestion.click();
  const saved = await page.locator("#place-address").inputValue();
  await page.locator("#place-label").fill("Work");
  await page.click("#save-place");
  await expect(page.locator(".saved-place-use", { hasText: "Work" })).toContainText(saved);
  await expect(page.locator("#saved-places-toggle")).toContainText("(1)");

  await page.reload();
  await page.click("#saved-places-toggle");
  await page.locator(".saved-place-use", { hasText: "Work" }).click();
  await expect(page.locator("#d-addr")).toHaveValue(saved);
  await expect(page.locator(".home-notice")).toHaveText("Work filled in.");
});

test("every drop-off dock under 50%: heads-up, plain % only [C10 C17]", async ({ page, request }) => {
  await scenario(request, { chances: { 0: { E1: 10, E2: 20, E3: 30, E4: 10 } } });
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#alert")).toContainText("under a 50% chance of room");
  await expectNoWords(page);
});

test("pick-up dock unlikely to keep a bike: heads-up with the backup [C6]", async ({ page, request }) => {
  await scenario(request, { bike_chances: { 0: { S1: 20, S2: 20, S3: 20, S4: 20, S5: 20 } } });
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#start-alert")).toContainText("20% chance of a bike");
  await expect(page.locator("#start-alert")).toContainText("walk on to");
});

test("no bikes anywhere: an error, not a broken plan [C7]", async ({ page, request }) => {
  await scenario(request, "R05");
  await page.goto("/");
  await planTrip(page).catch(() => {});
  await expect(page.locator("#plan-error")).toContainText("No dock with a bike");
});

test("server just started: try again, then it works [B6]", async ({ page, request }) => {
  await scenario(request, { feed: { 0: { loaded: false }, 1: { loaded: true } } });
  await page.goto("/");
  await planTrip(page).catch(() => {});
  await expect(page.locator("#plan-error")).toContainText("isn't loaded yet");
  await request.post("/__test/advance", { data: { minutes: 1 } });
  await page.click("#go");
  await expect(page.locator("#eta")).toBeVisible();
});

test("bike leg past the included 30 minutes: the extra cost in numbers [C18 G13]", async ({ page, request }) => {
  await scenario(request, { city: "long" });
  await page.goto("/");
  await planTrip(page, "1 Downtown", "500 Uptown");
  await expect(page.locator("#ride-fee")).toContainText("min over 30");
  await expect(page.locator("#ride-fee")).toContainText("$");
});

test("a short trip shows no fee note [C18]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#ride-fee")).toHaveCount(0);
});
