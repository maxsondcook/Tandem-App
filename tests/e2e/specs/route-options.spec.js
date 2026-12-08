// Route options (docs/prd-route-options.md): the panel, saved settings, notes under the bike step.
// The fake world has no Google, so the route itself can't change here; tests/test_route_options.py
// covers the choice. These check what the rider sees and what the page sends.
import { atDock, expect, expectNoWords, log, planTrip, runUntil, scenario, startNav, test } from "./helpers.js";

test.beforeEach(async ({ request }) => scenario(request));

async function seenOptions(request) {
  return (await request.get("/__test/route-options")).json();
}

async function openOptions(page) {
  if ((await page.locator("#ro-toggle").getAttribute("aria-expanded")) !== "true") await page.click("#ro-toggle");
}

test("route options: defaults, saved on the phone, kept after a reload, sent with the plan [A22]", async ({ page, request }) => {
  await page.goto("/");
  await expect(page.locator("#ro-summary")).toHaveText("Avoids cobblestone · Fastest");
  await openOptions(page);
  await expect(page.locator("#ro-cobble")).toBeChecked();
  await expect(page.locator("#ro-fastest")).toHaveAttribute("aria-checked", "true");

  await page.locator("#ro-cobble").uncheck();
  await page.click("#ro-safer");
  await expect(page.locator("#ro-summary")).toHaveText("Cobblestone allowed · Safer roads");
  await planTrip(page);
  expect((await seenOptions(request)).at(-1)).toEqual({ avoid_cobblestone: false, prefer: "safer" });

  await page.reload();
  await expect(page.locator("#ro-summary")).toHaveText("Cobblestone allowed · Safer roads");
  await openOptions(page);
  await expect(page.locator("#ro-cobble")).not.toBeChecked();
  await expect(page.locator("#ro-safer")).toHaveAttribute("aria-checked", "true");
});

test("changing an option re-plans the trip on screen", async ({ page, request }) => {
  await page.goto("/");
  await planTrip(page);
  expect((await seenOptions(request)).at(-1)).toEqual({ avoid_cobblestone: true, prefer: "fastest" });
  await openOptions(page);
  await page.click("#ro-safer");
  await expect.poll(async () => (await seenOptions(request)).at(-1)?.prefer).toBe("safer");
  await expect(page.locator("#eta")).toBeVisible();
});

test("notes under the bike step; cobblestone that can't be avoided in red [C22 C23]", async ({ page, request }) => {
  await scenario(request, { road_notes: [
    { kind: "cobblestone_dock", meters: 40, text: "Walk your bike the last 40 m (cobblestone)." },
    { kind: "cobblestone", meters: 60, text: "Includes 60 m of cobblestone on Water Street." },
  ] });
  await page.goto("/");
  await planTrip(page);
  const notes = page.locator("#steps .road-notes li");
  await expect(notes).toHaveText(["Walk your bike the last 40 m (cobblestone).",
                                  "Includes 60 m of cobblestone on Water Street."]);
  await expect(notes.nth(0)).not.toHaveClass(/bad/);
  await expect(notes.nth(1)).toHaveClass(/bad/);
  await expect(page.locator("#credits")).toContainText("OpenStreetMap contributors");
  await expectNoWords(page);
});

test("safer roads says why in one line [C24]", async ({ page, request }) => {
  await scenario(request, { road_notes: [{ kind: "safer", text: "2 min longer, 1.4 km more protected lane" }] });
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#steps .road-notes li")).toHaveText(["2 min longer, 1.4 km more protected lane"]);
});

test("straight lines say the route wasn't checked [B13]", async ({ page }) => {
  await page.goto("/");
  await planTrip(page);
  await expect(page.locator("#steps .road-notes li")).toHaveText(["Route not checked for cobblestone or closures."]);
});

test("options are locked during a ride and go with No bike's new plan [G14]", async ({ page, request }) => {
  await page.goto("/");
  await openOptions(page);
  await page.click("#ro-safer");
  await planTrip(page);
  await startNav(page, "10");
  await expect(page.locator("#ro-safer")).toBeDisabled();
  await expect(page.locator("#ro-cobble")).toBeDisabled();
  const before = (await seenOptions(request)).length;
  await runUntil(page, atDock(page, "No bike"));
  await atDock(page, "No bike").click();
  await runUntil(page, log(page).getByText(/Rerouted/));
  const seen = await seenOptions(request);
  expect(seen.length).toBeGreaterThan(before);
  expect(seen.every((o) => o.prefer === "safer")).toBe(true);
});
