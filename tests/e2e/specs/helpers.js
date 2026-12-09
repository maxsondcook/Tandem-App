// Shared steps for the screen tests. Each test title lists the catalog IDs it covers, e.g. "[A2 C1]",
// from docs/ride-test-roadmap.md; tests/test_coverage.py reads them.
import { test as base, expect } from "@playwright/test";

export { expect };

// Every test: no internet (the map and Google are blocked, so the page shows no map tiles), and the
// page's clock is ours, so a 15-second dock check takes a few milliseconds.
export const test = base.extend({
  page: async ({ page }, use) => {
    await page.route((url) => url.hostname !== "127.0.0.1", (route) => route.abort());
    await page.clock.install();
    await use(page);
  },
});

// Load a scenario into the fake world: a ride file's name ("R09") or ride-file fields ({feed, chances}).
export async function scenario(request, which = {}) {
  const data = typeof which === "string" ? { ride: which } : { spec: which };
  const res = await request.post("/__test/scenario", { data });
  expect(res.ok()).toBeTruthy();
}

// Move the fake world's clock (Citi Bike feed + % changes), not the page's.
export async function worldMinutes(request, minutes) {
  const res = await request.post("/__test/advance", { data: { minutes } });
  expect(res.ok()).toBeTruthy();
}

// Let the page's clock run until `locator` is visible (or `ms` of page time pass).
export async function runUntil(page, locator, { ms = 20 * 60_000, step = 250 } = {}) {
  for (let t = 0; t < ms; t += step) {
    if (await locator.isVisible()) return;
    await page.clock.runFor(step);
    await page.waitForTimeout(5);            // real time for fetches to come back
  }
  await expect(locator).toBeVisible({ timeout: 1 });
}

export async function run(page, ms) {
  for (let t = 0; t < ms; t += 250) {
    await page.clock.runFor(250);
    await page.waitForTimeout(5);
  }
}

// Type into an address box and pick the first suggestion.
export async function pickPlace(page, field, text) {
  const box = page.locator(field === "from" ? "#o-addr" : "#d-addr");
  await box.fill(text);
  const first = page.locator(`#${field === "from" ? "o" : "d"}-addr-list [role=option]`).first();
  await runUntil(page, first, { ms: 5000, step: 100 });
  await first.click();
}

export async function planTrip(page, from = "10 Home", to = "99 Work") {
  await pickPlace(page, "from", from);
  await pickPlace(page, "to", to);
  await page.click("#go");
  await expect(page.locator("#eta")).toBeVisible();
}

export async function startNav(page, speed = "60") {
  await page.selectOption("#speed", speed);
  await page.click("#start-nav");
  await expect(page.locator("#nav")).toBeVisible();
}

export const atDock = (page, label) => page.locator("#at-dock button", { hasText: label });
export const navText = (page) => page.locator("#nav-text");
export const log = (page) => page.locator("#nav-log");

// Riders see plain % only, never words (user, 2026-12-04).
export async function expectNoWords(page) {
  const text = (await page.locator("#plan-result").innerText()).toLowerCase();
  for (const w of [" likely", "unlikely", "risky", " probably"]) expect(text).not.toContain(w);
}
