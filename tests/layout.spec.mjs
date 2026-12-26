import { test, expect } from "@playwright/test";
import { html, choices, routes, states } from "./catalog.mjs";

for (const colorScheme of ["dark", "light"]) {
  test("wizard layout and tab switching in " + colorScheme + " mode", async ({ page }) => {
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width: 840, height: 720 });
    await page.evaluate(() => {
      window.sent = [];
      window.fetch = async () => ({ ok: false });
      window.orca = {
        postMessage: (message) => window.sent.push(message),
        onMessage: (handler) => {
          window.receive = handler;
        },
      };
    });
    await page.setContent(html);
    const receive = (message) => page.evaluate((m) => window.receive(m), message);
    await receive(choices);
    for (const route of routes) {
      await page.locator("#tab-" + route.key).click();
      await receive(route);
      await receive(states(route)[0]);
      const panel = page.locator("#panel-" + route.key);
      await expect(panel.locator("#tool-select")).toBeVisible();
      // Entering a panel requests a fresh profile before buttons become active.
      await panel.locator("#tool-next").hover();
      await receive(states(route)[0]);
      await panel.locator("#tool-next").click();
      await expect(panel.locator("#step-settings")).toHaveJSProperty("open", true);
      const fields = panel.locator("#test-fields");
      await expect(fields).toBeVisible();
      await expect(fields.locator("input").first()).toBeVisible();
      await expect
        .poll(() =>
          fields.evaluate((table) => table.getBoundingClientRect().right <= innerWidth + 1),
        )
        .toBe(true);
      await expect(panel.locator("#generate")).toBeDisabled();
    }
    expect(
      await page.evaluate(() => window.sent.filter((m) => m.payload?.type === "js_error")),
    ).toEqual([]);
    expect(errors).toEqual([]);
  });
}
