// Saved trips and plan ahead (docs/prd-saved-trips.md).
import { expect, planTrip, scenario, startNav, test } from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

const trip = (page, name) => page.locator("#trips .trip", { hasText: name });
const planBody = (page) => page.waitForRequest((r) => r.url().endsWith("/api/plan")).then((r) => r.postDataJSON());

// "5:15PM" or "5:15 PM" -> minutes since midnight
function minutesOf(text) {
  const [, h, m, ampm] = text.match(/(\d{1,2}):(\d{2})\s*([AP]M)/i);
  return ((Number(h) % 12) + (ampm.toUpperCase() === "PM" ? 12 : 0)) * 60 + Number(m);
}

async function saveTrip(page, name) {
  await page.click("#save-trip");
  await page.fill("#trip-name", name);
  await page.click("#trip-name-save");
  await expect(page.locator("#trip-saved")).toContainText(name);
}

test("save a trip, reload, plan it again in one tap [A23]", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator("#trips")).toHaveCount(0);          // nothing saved: the row isn't there
  await planTrip(page);
  const from = await page.locator("#o-addr").inputValue();
  const to = await page.locator("#d-addr").inputValue();

  await page.click("#save-trip");
  await expect(page.locator("#trip-name")).toHaveValue("10 Home St to 99 Work Ave");
  await page.fill("#trip-name", "Commute");
  await page.click("#trip-name-save");
  await expect(page.locator("#trip-saved")).toHaveText("Saved as Commute");
  await expect(trip(page, "Commute")).toContainText("10 Home St → 99 Work Ave");

  await page.reload();
  await expect(page.locator("#o-addr")).toHaveValue("");
  const body = planBody(page);
  await trip(page, "Commute").click();
  const sent = await body;
  expect(sent.origin).toMatchObject({ lat: 40.7295, lon: -73.995 });
  expect(sent.destination).toMatchObject({ lat: 40.7442, lon: -73.995 });
  expect(sent.leave_in).toBeUndefined();
  await expect(page.locator("#eta")).toBeVisible();
  await expect(page.locator("#o-addr")).toHaveValue(from);
  await expect(page.locator("#d-addr")).toHaveValue(to);
  await expect(page.locator("#trip-saved")).toHaveText("Saved as Commute");
});

test("same name replaces; remove with undo [A23]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await saveTrip(page, "Commute");

  await planTrip(page, "99 Work", "10 Home");
  await page.click("#save-trip");
  await page.fill("#trip-name", "commute");
  await expect(page.locator("#trip-name-save")).toHaveText("Replace");
  await expect(page.locator(".trip-save-note")).toContainText("Replaces your trip called Commute");
  await page.click("#trip-name-save");
  await expect(page.locator("#trips .trip")).toHaveCount(1);
  await expect(trip(page, "commute")).toContainText("99 Work Ave → 10 Home St");

  await page.click("#trips-edit");
  await page.getByRole("button", { name: "Remove commute" }).click();
  await expect(page.locator("#trips")).toHaveCount(0);
  await expect(page.locator("#trip-note")).toContainText("Removed commute.");
  await page.click("#trip-undo");
  await expect(trip(page, "commute")).toBeVisible();

  await page.click("#trips-edit");
  await page.getByRole("button", { name: "Remove commute" }).click();
  await page.reload();
  await expect(page.locator("#trips")).toHaveCount(0);
});

test("a trip saved from Current location asks for the location again [A23]", async ({ page, context }) => {
  await context.grantPermissions(["geolocation"]);
  await context.setGeolocation({ latitude: 40.7295, longitude: -73.995 });
  await page.goto("/");
  await page.click("#o-locate");
  await expect(page.locator("#o-addr")).toHaveValue("Current location");
  await page.fill("#d-addr", "work");
  await page.click("#go");
  await expect(page.locator("#eta")).toBeVisible();
  await page.click("#save-trip");
  await expect(page.locator("#trip-name")).toHaveValue("Here to work");
  await page.click("#trip-name-save");

  await page.reload();
  await context.setGeolocation({ latitude: 40.7301, longitude: -73.9953 });   // the rider moved a little
  const body = planBody(page);
  await trip(page, "Here to work").click();
  const sent = await body;
  expect(sent.origin).toEqual({ lat: 40.7301, lon: -73.9953 });
  expect(sent.destination).toEqual({ address: "work" });
  await expect(page.locator("#o-addr")).toHaveValue("Current location");
  await expect(page.locator("#eta")).toBeVisible();
});

test("plan ahead: leave in 20 minutes, then back to now [A20]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#leave-at")).toHaveCount(0);
  const now = minutesOf(await page.locator("#eta").innerText());

  // Changing when you leave plans the trip on screen again, for that start.
  const body = planBody(page);
  await page.click("#leave-20");
  expect((await body).leave_in).toBe(20);
  await expect(page.locator("#leave-20")).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("#go")).toHaveText(/^Plan for \d{1,2}:\d{2}\s?[AP]M/);
  await expect(page.locator("#leave-at")).toContainText("Leaving at");
  await expect(page.locator("#leave-at")).toContainText("The % are for then");
  const later = minutesOf(await page.locator("#eta").innerText());
  expect((later - now + 1440) % 1440).toBeGreaterThanOrEqual(19);
  expect((later - now + 1440) % 1440).toBeLessThanOrEqual(21);

  // Starting a ride means leaving now: the next plan is for now again.
  await startNav(page);
  await page.click("#stop-nav");
  await expect(page.locator("#leave-0")).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("#go")).toHaveText(/Plan my ride/);
  const again = planBody(page);
  await page.click("#go");
  expect((await again).leave_in).toBeUndefined();
  await expect(page.locator("#leave-at")).toHaveCount(0);
});
