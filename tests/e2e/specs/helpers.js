// Shared steps for the screen tests. Each test title lists the catalog IDs it covers, e.g. "[A2 C1]",
// from docs/ride-test-roadmap.md; tests/test_coverage.py reads them.
import { test as base, expect } from "@playwright/test";

export { expect };

// Navigation follows the phone's GPS. In the tests a fake rider moves a fake GPS position along the
// ride's current leg (read from window.__tandemRide), `speed` times faster than the leg's time, and
// waits within 30 m of a dock until the test taps a dock button. It starts only when startNav turns it
// on (sessionStorage, so it carries on after a reload); tests that set the browser's location with
// context.setGeolocation are left alone until then.
function fakeRider() {
  const callbacks = [];
  const geo = navigator.geolocation;
  if (geo) {
    const realWatch = geo.watchPosition.bind(geo);
    geo.watchPosition = (ok, bad, opts) => {
      callbacks.push(ok);
      return realWatch(ok, () => {}, opts);
    };
  }
  let key = null;
  let d = 0;
  setInterval(() => {
    const speed = Number(sessionStorage.getItem("fake-rider") || 0);
    const ride = window.__tandemRide?.();
    if (!speed || !ride) return;
    const leg = ride.legs[ride.i];
    const k = `${ride.i}:${JSON.stringify(leg.pts[0])}:${JSON.stringify(leg.pts[leg.pts.length - 1])}`;
    if (k !== key) {
      key = k;
      d = 0;
    }
    d += (leg.total / leg.seconds) * 0.25 * speed;
    if (!ride.own && ride.i < 2) d = Math.min(d, Math.max(0, leg.total - 30));
    d = Math.min(d, leg.total);
    let pos = leg.pts[leg.pts.length - 1];
    for (let i = 1; i < leg.pts.length; i++) {
      if (leg.cum[i] >= d) {
        const f = (d - leg.cum[i - 1]) / Math.max(leg.cum[i] - leg.cum[i - 1], 1e-9);
        const a = leg.pts[i - 1];
        const b = leg.pts[i];
        pos = [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
        break;
      }
    }
    const fix = { coords: { latitude: pos[0], longitude: pos[1], accuracy: 5, heading: null, speed: null }, timestamp: Date.now() };
    callbacks.forEach((cb) => cb(fix));
  }, 250);
}

// Every test: no internet (the map and Google are blocked, so the page shows no map tiles), and the
// page's clock is ours, so a 15-second dock check takes a few milliseconds.
export const test = base.extend({
  page: async ({ page }, use) => {
    await page.route((url) => url.hostname !== "127.0.0.1", (route) => route.abort());
    await page.clock.install();
    await page.addInitScript(fakeRider);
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

// Start navigation with the fake rider moving `speed` times faster than real time ("0": no GPS yet).
export async function startNav(page, speed = "60") {
  await riderSpeed(page, speed);
  await page.click("#start-nav");
  await expect(page.locator("#nav")).toBeVisible();
}

export async function riderSpeed(page, speed) {
  await page.evaluate((s) => sessionStorage.setItem("fake-rider", s), String(speed));
}

export const atDock = (page, label) => page.locator("#at-dock button", { hasText: label });
export const navText = (page) => page.locator("#nav-text");
export const log = (page) => page.locator("#nav-log");

// Riders see plain % only, never words (user, 2026-12-04).
export async function expectNoWords(page) {
  const text = (await page.locator("#plan-result").innerText()).toLowerCase();
  for (const w of [" likely", "unlikely", "risky", " probably"]) expect(text).not.toContain(w);
}
