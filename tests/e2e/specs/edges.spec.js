// The small things riders do that break pages: double taps, slow networks, odd input.
import { expect, planTrip, riderSpeed, run, runUntil, scenario, startNav, test } from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

test("fewer than 3 letters: no suggestions [A3]", async ({ page }) => {
  await page.goto("/");
  await page.fill("#o-addr", "ho");
  await run(page, 1000);
  await expect(page.locator("#o-addr-list [role=option]")).toHaveCount(0);
});

test("voice button only where the browser can listen [A13]", async ({ page }) => {
  await page.goto("/");
  const canListen = await page.evaluate(() => !!(window.SpeechRecognition || window.webkitSpeechRecognition));
  await expect(page.locator("#o-speak")).toHaveCount(canListen ? 1 : 0);
});

test("a picked dock's route loads once; a second tap while loading is ignored [D2 D4]", async ({ page }) => {
  const calls = [];
  await page.route("**/api/end-route", async (route) => {
    calls.push(route.request().postDataJSON().station_id);
    await new Promise((r) => setTimeout(r, 300));           // a slow network
    await route.continue();
  });
  await page.goto("/");
  await planTrip(page);
  const far = page.locator("#dock-picker [role=radio]", { hasText: "Work Far" });
  const next = page.locator("#dock-picker [role=radio]", { hasText: "Work Next" });
  await far.click();
  await next.click();                                        // while Work Far is still loading
  await expect(page.locator("#dock-picker [aria-checked=true]")).toContainText("Work Far");
  await page.locator("#dock-picker [role=radio]", { hasText: "Work Corner" }).click();
  await far.click();                                         // back to Work Far: already loaded
  await expect(page.locator("#dock-picker [aria-checked=true]")).toContainText("Work Far");
  expect(calls).toEqual(["E3"]);
});

test("walking route fails to load: a clear error, the bike plan stays [D7]", async ({ page }) => {
  await page.route("**/api/walk-route", (route) => route.fulfill({ status: 502, json: { error: "Google is down" } }));
  await page.goto("/");
  await planTrip(page, "10 Home", "Corner Coffee");
  await page.click("#walk-toggle");
  await expect(page.locator("#plan-error")).toContainText("Couldn't load the walking route");
  await expect(page.locator("#overview")).toBeVisible();
});

test("Go pressed twice fast: one plan, no error [D10]", async ({ page }) => {
  let plans = 0;
  await page.route("**/api/plan", async (route) => { plans += 1; await route.continue(); });
  await page.goto("/");
  await page.fill("#o-addr", "home");
  await page.fill("#d-addr", "work");
  await page.locator("#go").dblclick();
  await expect(page.locator("#eta")).toBeVisible();
  await expect(page.locator("#plan-error")).toBeHidden();
  expect(plans).toBeLessThanOrEqual(2);
});

test("GPS slow to come: 'Finding you…', then the ride carries on [E2]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page, "0");
  await run(page, 2000);
  await expect(page.locator("#nav-dist")).toHaveText("Finding you…");
  await riderSpeed(page, "60");
  await runUntil(page, page.locator("#at-dock button", { hasText: "Got a bike" }));
});
