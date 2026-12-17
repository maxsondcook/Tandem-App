// A whole ride on screen, the way a rider does it.
import {
  atDock, expect, expectNoWords, log, navText, planTrip, run, runUntil, scenario, startNav, test, worldMinutes,
} from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

test("happy path: plan, walk, pick up, ride, dock, arrive [A2 B1 B2 C1 C5 C17 E1 F1 G1 H1 H3 I1]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);

  await expect(page.locator("#start-chance")).toContainText("100%");
  await expect(page.locator("#steps")).toContainText("Walk");
  await expect(page.locator("#steps")).toContainText("Home Corner");
  const suggested = page.locator("#dock-picker [role=radio][aria-checked=true]");
  await expect(suggested).toContainText("Work Corner");
  await expect(suggested).toContainText("100%");
  await expect(page.locator("#just-walk")).toHaveCount(0);
  await expectNoWords(page);

  await startNav(page);
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await runUntil(page, atDock(page, "End ride"));
  await expect(log(page)).not.toContainText("Rerouted");
  await atDock(page, "End ride").click();
  await runUntil(page, page.locator("#nav-dist", { hasText: "Arrived" }));
  await expect(navText(page)).toContainText("99 Work Ave");
});

test("typed address, not picked, still plans [A1]", async ({ page }) => {
  await page.goto("/");
  await page.fill("#o-addr", "home");
  await page.fill("#d-addr", "work");
  await page.click("#go");
  await expect(page.locator("#eta")).toBeVisible();
});

test("unknown address and empty start show a clear error [A6 A8]", async ({ page }) => {
  await page.goto("/");
  await page.fill("#d-addr", "work");
  await page.click("#go");
  await expect(page.locator("#plan-error")).toContainText("starting from");
  await page.fill("#o-addr", "nowhere at all");
  await page.click("#go");
  await expect(page.locator("#plan-error")).toContainText("Couldn't find");
  await expect(page.locator("#eta")).toHaveCount(0);
});

test("use my location: allowed, then denied [A9 A10 A11]", async ({ page, context }) => {
  await context.grantPermissions(["geolocation"]);
  await context.setGeolocation({ latitude: 40.7295, longitude: -73.995 });
  await page.goto("/");
  await page.click("#o-locate");
  await expect(page.locator("#o-addr")).toHaveValue("Current location");
  await page.fill("#d-addr", "work");
  await page.click("#go");
  await expect(page.locator("#steps")).toContainText("Home Corner");

  await context.clearPermissions();
  page.once("dialog", (d) => d.dismiss());
  await page.click("#o-locate");
  await expect(page.locator("#o-addr")).toHaveValue("");
});

test("rider picks another drop-off dock [D1 D3 D8]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  const before = await page.locator("#eta").innerText();
  await page.locator("#dock-picker [role=radio]", { hasText: "Work Far" }).click();
  await expect(page.locator("#dock-picker [aria-checked=true]")).toContainText("Work Far");
  await expect(page.locator("#steps")).toContainText("to Work Far");
  await expect(page.locator("#eta")).not.toHaveText(before);
  await expect(page.locator("#gmaps")).toHaveAttribute("href", /google\.com\/maps/);
  // tapping the chosen dock again changes nothing
  await page.locator("#dock-picker [role=radio]", { hasText: "Work Far" }).click();
  await expect(page.locator("#plan-error")).toBeHidden();
});

test("short hop: just walk is suggested and toggles [C16 D6]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page, "10 Home", "Corner Coffee");
  await expect(page.locator("#just-walk")).toHaveClass(/suggested/);
  await page.click("#walk-toggle");
  await expect(page.locator("#walk-overview")).toBeVisible();
  await expect(page.locator("#overview")).toBeHidden();
  await page.click("#walk-toggle");
  await expect(page.locator("#overview")).toBeVisible();
});

test("drop-off dock fills while riding: rerouted on screen [G2 G7 G10]", async ({ page, request }) => {
  await scenario(request, { feed: { 1: { E1: [20, 0] } }, chances: { 1: { E1: 0 } } });
  await page.goto("/");
  await planTrip(page);
  await startNav(page, "10");
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await worldMinutes(request, 1);                         // Work Corner fills up
  await runUntil(page, log(page).getByText(/Rerouted/));
  await expect(log(page)).toContainText("Work Next");
  await runUntil(page, atDock(page, "End ride"));
  await atDock(page, "End ride").click();
  await runUntil(page, page.locator("#nav-dist", { hasText: "Arrived" }));
});

test("dock is full at the drop-off: one tap, sent to another dock [H2]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page);
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await runUntil(page, atDock(page, "Dock is full"));
  await atDock(page, "Dock is full").click();
  await runUntil(page, log(page).getByText(/Rerouted/), { ms: 3000 });   // right away, not at the next 15 s check
  await expect(log(page)).toContainText("Work Corner is full");
  await runUntil(page, atDock(page, "End ride"));
  await expect(log(page)).not.toContainText("Now heading to Work Corner");
});

test("a reroute shows a card the rider can't miss, until Got it [G15]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page);
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await expect(page.locator("#reroute-card")).toBeHidden();   // no reroute yet, no card
  await runUntil(page, atDock(page, "Dock is full"));
  await atDock(page, "Dock is full").click();
  const card = page.locator("#reroute-card");
  await runUntil(page, card, { ms: 3000 });
  await expect(card).toContainText("New drop-off dock");
  await expect(page.locator("#reroute-dock")).not.toHaveText("Work Corner");
  await expect(card).toContainText("%");
  await run(page, 10_000);                                    // it stays: no timer hides it
  await expect(card).toBeVisible();
  await page.click("#reroute-ok");
  await expect(card).toBeHidden();
  await expectNoWords(page);
});

test("no bike at the pick-up: one tap, sent to another dock [F2 F3]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page);
  await runUntil(page, atDock(page, "No bike"));
  await atDock(page, "No bike").click();
  await runUntil(page, log(page).getByText(/No bike at Home Corner/), { ms: 3000 });
  await expect(page.locator("#steps")).not.toContainText("Walk 1 min to Home Corner");
  await runUntil(page, atDock(page, "Got a bike"));
});

test("reload mid-ride: the ride comes back where it was [J3]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page, "10");
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await run(page, 10_000);
  await page.reload();
  await runUntil(page, log(page).getByText("Ride resumed after the page reloaded."));
  await expect(page.locator("#nav-leg")).toContainText("Biking");
  await runUntil(page, atDock(page, "End ride"));
});

test("end after a reroute: the plan on screen matches its own route again [J9]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  // The steps as text, without clock times (those move on while the ride runs).
  const steps = async () => (await page.locator("#steps").innerText()).replace(/\d{1,2}:\d{2}\s?[AP]M/g, "");
  const planned = await steps();
  await startNav(page);
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await runUntil(page, atDock(page, "Dock is full"));
  await atDock(page, "Dock is full").click();
  await runUntil(page, log(page).getByText(/Rerouted/), { ms: 3000 });
  await page.click("#stop-nav");
  await expect(page.locator("#nav")).toBeHidden();
  // The bike step, the chosen dock card and the turns all describe the same trip as before the ride,
  // not a mix of the planned route and the mid-ride reroute (bug seen on the live site, 2026-12-09).
  expect(await steps()).toBe(planned);
});

test("end mid-ride, then plan a new trip [J1 J2 D9 I2]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await startNav(page);
  await run(page, 1000);
  await page.click("#stop-nav");
  await expect(page.locator("#nav")).toBeHidden();
  await expect(page.locator("#start-nav")).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem("tandem.ride"))).toBeNull();
  await page.fill("#d-addr", "gym");
  await page.click("#go");
  await expect(page.locator("#steps")).toContainText("Midway Gym");
});

// Check-ins go to /api/checkin; the screen-test server has no database, so the test catches them here.
async function catchCheckins(page) {
  const sent = [];
  await page.route("**/api/checkin", async (route) => {
    sent.push(route.request().postDataJSON());
    await route.fulfill({ json: { saved: true } });
  });
  return sent;
}

test("simulated ride: the dock taps are saved as check-ins, marked simulated [F5 H4]", async ({ page }) => {
  const sent = await catchCheckins(page);
  await page.goto("/");
  await planTrip(page);
  await startNav(page);
  await runUntil(page, atDock(page, "Got a bike"));
  await atDock(page, "Got a bike").click();
  await runUntil(page, atDock(page, "Dock is full"));
  await atDock(page, "Dock is full").click();
  await expect.poll(() => sent.length).toBe(2);
  expect(sent[0]).toMatchObject({ kind: "pick", outcome: "yes", station_id: "S1", shown_pct: 100, simulated: true });
  expect(sent[1]).toMatchObject({ kind: "drop", outcome: "no", station_id: "E1", shown_pct: 100, simulated: true });
  expect(sent[0]).not.toHaveProperty("lat");                       // nothing about where the rider is
});

test("real ride: at the drop-off dock, one tap says whether there was room [H4]", async ({ page, context }) => {
  const sent = await catchCheckins(page);
  await context.grantPermissions(["geolocation"]);
  await context.setGeolocation({ latitude: 40.7295, longitude: -73.995 });
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#checkin")).toHaveCount(0);
  await context.setGeolocation({ latitude: 40.744, longitude: -73.995 });   // standing at Work Corner
  const card = page.locator("#checkin");
  await runUntil(page, card, { ms: 10_000 });
  await expect(card).toContainText("Was there room at Work Corner?");
  await card.getByRole("button", { name: "No" }).click();
  await expect(card).toHaveCount(0);
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0]).toMatchObject({ kind: "drop", outcome: "no", station_id: "E1", simulated: false });
});
