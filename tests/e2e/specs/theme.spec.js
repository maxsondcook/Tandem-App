// Pink mode: a hidden look, switched with Cmd+Shift+P (Mac) or Ctrl+Shift+P (Windows). Colors only.
import { expect, planTrip, test } from "./helpers.js";

const theme = (page) => page.evaluate(() => document.documentElement.dataset.theme || "classic");

test("pink mode: the shortcut switches it on and off, and it is remembered", async ({ page }) => {
  await page.goto("/");
  expect(await theme(page)).toBe("classic");

  await page.keyboard.press("Control+Shift+P");
  await expect.poll(() => theme(page)).toBe("pink");
  await expect(page.locator(".theme-note")).toHaveText("Pink mode");
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(bg).toBe("rgb(255, 245, 248)");                    // blush paper, whatever the OS dark setting

  await page.reload();
  expect(await theme(page)).toBe("pink");                   // kept on this device

  await planTrip(page);                                     // a trip still plans the same way
  await expect(page.locator("#steps")).toContainText("Work Corner");

  await page.keyboard.press("Meta+Shift+P");                // the Mac shortcut works too
  await expect.poll(() => theme(page)).toBe("classic");
  expect(await page.evaluate(() => localStorage.getItem("tandem.theme"))).toBeNull();
});

test("pink mode: typing a capital P in an address box does not switch it", async ({ page }) => {
  await page.goto("/");
  await page.locator("#o-addr").fill("P");
  await page.locator("#o-addr").press("Shift+P");
  expect(await theme(page)).toBe("classic");
  await expect(page.locator("#o-addr")).toHaveValue("PP");
});
