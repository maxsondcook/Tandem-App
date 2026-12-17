// My bike mode: one bike leg door to door (POST /api/own-bike). No docks, no odds, no dock buttons;
// the same route options, directions, simulated ride and Share my ETA as a Citi Bike trip.
import { atDock, expect, expectNoWords, log, navText, planTrip, run, runUntil, scenario, startNav, test } from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

async function seenOptions(request) {
  return (await request.get("/__test/route-options")).json();
}

test("my bike: one ride door to door, no docks or odds, remembered after a reload", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#mode-citibike")).toHaveAttribute("aria-checked", "true");
  await page.click("#mode-own");
  await expect(page.locator("#mode-own")).toHaveAttribute("aria-checked", "true");
  const asked = page.waitForRequest((r) => r.url().endsWith("/api/own-bike"));
  await planTrip(page);
  await asked;

  await expect(page.locator("#overview")).toContainText("on your bike");
  await expect(page.locator("#steps > li")).toHaveCount(1);
  await expect(page.locator("#steps")).toContainText("Bike");
  await expect(page.locator("#steps")).toContainText("99 Work Ave");
  for (const gone of ["#start-chance", "#dock-picker", "#just-walk", "#unlock-step", ".lg-pick", ".lg-drop"]) {
    await expect(page.locator(gone)).toHaveCount(0);
  }
  await expect(page.locator("#share-eta")).toBeVisible();
  await expect(page.locator("#gmaps")).toHaveAttribute("href", /travelmode=bicycling/);
  await expectNoWords(page);

  await page.reload();
  await expect(page.locator("#mode-own")).toHaveAttribute("aria-checked", "true");
});

test("my bike: route options are sent and notes show under the ride", async ({ page, request }) => {
  await scenario(request, { road_notes: [{ kind: "safer", text: "2 min longer, 1.4 km more protected lane" }] });
  await page.goto("/");
  await page.click("#mode-own");
  await page.click("#ro-toggle");
  await page.click("#ro-safer");
  await planTrip(page);
  expect((await seenOptions(request)).at(-1)).toEqual({ avoid_cobblestone: true, prefer: "safer" });
  await expect(page.locator("#steps .road-notes li")).toHaveText(["2 min longer, 1.4 km more protected lane"]);
});

test("my bike: the simulated ride goes straight to the destination with no dock stops", async ({ page }) => {
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await startNav(page);
  await expect(page.locator("#fill-dock")).toBeHidden();
  await runUntil(page, page.locator("#nav-dist", { hasText: "Arrived" }));
  await expect(navText(page)).toContainText("99 Work Ave");
  await expect(atDock(page, "Got a bike")).toHaveCount(0);
  await expect(atDock(page, "End ride")).toHaveCount(0);
  await expect(page.locator("#checkin")).toHaveCount(0);
  await expect(log(page)).not.toContainText("Rerouted");
});

test("switching back to Citi Bike re-plans with docks", async ({ page }) => {
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await expect(page.locator("#dock-picker")).toHaveCount(0);
  const asked = page.waitForRequest((r) => r.url().endsWith("/api/plan"));
  await page.click("#mode-citibike");
  await asked;
  await expect(page.locator("#dock-picker")).toBeVisible();
  await expect(page.locator("#start-chance")).toBeVisible();
});

test("my bike: Share my ETA sends one bike leg that leaves out the rider's door", async ({ page }) => {
  await page.goto("/");
  await page.click("#mode-own");
  const planned = page.waitForResponse((r) => r.url().endsWith("/api/own-bike"));
  await planTrip(page);
  const plan = await (await planned).json();
  const sent = page.waitForRequest((r) => r.url().endsWith("/api/share") && r.method() === "POST");
  await page.click("#share-start");
  const body = (await sent).postDataJSON();
  expect(body.legs).toHaveLength(1);
  expect(body.legs[0].mode).toBe("BICYCLE");
  expect(body.start_dock).toBeNull();
  expect(body.end_dock).toBeNull();
  const first = body.legs[0].path[0];
  const start = plan.route[0].path[0];
  expect(first).not.toEqual(start);   // the line the friend gets starts away from the rider's door
  expect(body.legs[0].path.at(-1)).toEqual(plan.route[0].path.at(-1));
});

test("my bike: reload mid-ride and the ride comes back, still with no dock stops", async ({ page }) => {
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await startNav(page, "10");
  await run(page, 10_000);
  await page.reload();
  await runUntil(page, log(page).getByText("Ride resumed after the page reloaded."));
  await expect(page.locator("#nav-leg")).toContainText("Biking");
  await runUntil(page, page.locator("#nav-dist", { hasText: "Arrived" }));
  await expect(atDock(page, "End ride")).toHaveCount(0);
});

// ---- bike parking near the destination (99 Work Ave is at 40.7442, -73.9950) ----

const PARKING = [
  [40.7437, -73.9950, "corral", 1, "5 Work Ave"],      // ~55 m south: the nearest
  [40.7450, -73.9950, "rack", 2, "20 Work Ave"],       // ~90 m north
  [40.7455, -73.9952, "shelter", 1, "Work Plaza"],     // ~145 m
];

test("my bike: rides to the nearest bike parking, then walks; the other spots are a tap away", async ({ page, request }) => {
  await scenario(request, { parking: PARKING });
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await expect(page.locator("#steps > li")).toHaveCount(2);
  await expect(page.locator("#steps > li").first()).toContainText("Bike corral at 5 Work Ave");
  await expect(page.locator("#steps > li").nth(1)).toContainText("Walk");
  const options = page.locator("#parking-picker [role=radio]");
  await expect(options).toHaveCount(3);
  await expect(options.nth(0)).toHaveAttribute("aria-checked", "true");
  await expect(options.nth(0)).toContainText("Nearest");
  await expect(options.nth(1)).toContainText("2 bike racks at 20 Work Ave");
  await expect(options.nth(2)).toContainText("Covered bike parking at Work Plaza");
  await expect(page.locator(".map-legend")).toContainText("Bike parking");

  const asked = page.waitForRequest((r) => r.url().endsWith("/api/own-bike"));
  await options.nth(1).click();
  expect((await asked).postDataJSON().park_id).toBeGreaterThanOrEqual(0);
  await expect(page.locator("#steps > li").first()).toContainText("2 bike racks at 20 Work Ave");
  await expect(options.nth(1)).toHaveAttribute("aria-checked", "true");
});

test("my bike: the ride stops at the parking to lock up, then walks to the door", async ({ page, request }) => {
  await scenario(request, { parking: PARKING });
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await startNav(page);
  await runUntil(page, log(page).getByText("Lock your bike: Bike corral at 5 Work Ave"));
  await runUntil(page, page.locator("#nav-dist", { hasText: "Arrived" }));
  await expect(navText(page)).toContainText("99 Work Ave");
  await expect(atDock(page, "End ride")).toHaveCount(0);
});

test("my bike: no parking nearby says so and rides to the door", async ({ page }) => {
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  await expect(page.locator("#no-parking")).toContainText("No public bike parking within 400 m");
  await expect(page.locator("#steps > li")).toHaveCount(1);
});

test("my bike: the friend's link says where the rider is parking", async ({ page, request }) => {
  await scenario(request, { parking: PARKING });
  await page.goto("/");
  await page.click("#mode-own");
  await planTrip(page);
  const sent = page.waitForRequest((r) => r.url().endsWith("/api/share") && r.method() === "POST");
  await page.click("#share-start");
  const body = (await sent).postDataJSON();
  expect(body.legs.map((l) => l.mode)).toEqual(["BICYCLE", "WALK"]);
  expect(body.end_dock.name).toBe("Bike corral at 5 Work Ave");
});
