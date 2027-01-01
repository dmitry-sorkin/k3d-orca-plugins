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
      await expect(panel.locator("#filament-select")).toBeVisible();
      await expect(panel.locator("#tool-refresh")).toBeVisible();
      await expect(panel.locator("#tool-next")).toBeVisible();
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
      const alignments = await fields
        .locator('input:not([type="checkbox"]):not([type="radio"]):not([type="file"])')
        .evaluateAll((inputs) => inputs.map((input) => getComputedStyle(input).textAlign));
      expect(alignments.length).toBeGreaterThan(0);
      expect(alignments.every((alignment) => alignment === "center")).toBe(true);
      await expect(panel.locator("#generate")).toBeDisabled();
      if (route.key === "retraction") {
        const hardMode = fields.locator("#hard_mode");
        const numericInput = fields.locator("#retract_length_step_mm");
        await expect(hardMode).toBeVisible();
        const checkbox = await hardMode.boundingBox();
        const numeric = await numericInput.boundingBox();
        expect(checkbox).not.toBeNull();
        expect(numeric).not.toBeNull();
        expect(
          Math.abs(checkbox.x + checkbox.width / 2 - (numeric.x + numeric.width / 2)),
        ).toBeLessThan(1);
        expect(checkbox.width).toBeLessThan(numeric.height / 2);
        expect(checkbox.height).toBeLessThan(numeric.height / 2);
      }
      if (route.key === "pressure-advance") {
        const [profile] = states(route);
        const start = 7.9;
        const end = 12;
        const values = {
          ...profile.payload.values,
          firmware: ["bambu", "printer_model"],
          flow_start_mm3_s: [start, "nozzle_diameter"],
          flow_end_mm3_s: [end, "filament_max_volumetric_speed"],
        };
        await receive({ ...profile, payload: { ...profile.payload, values } });
        await expect(panel.locator("#auto-preview")).toBeHidden();
        await expect(panel.locator("#smooth_time_s")).toBeDisabled();
        await expect(panel.locator('#goal option[value="smooth_time"]')).toBeDisabled();
        await panel.locator("#goal").selectOption("flow");
        await expect(panel.locator("#flow_start_mm3_s")).toHaveValue(String(start));
        await expect(panel.locator("#flow_end_mm3_s")).toHaveValue(String(end));
        const peak = 25;
        const warning = profile.payload.catalog["result.bambu_flow_limit"]
          .replace("{peak}", String(peak))
          .replace("{limit}", String(end));
        await panel.locator("#flow_end_mm3_s").fill(String(peak));
        await receive({
          ...profile,
          payload: { type: "samples", preview: true, warnings: [warning] },
        });
        await expect(panel.locator("#settings-warnings")).toBeVisible();
        await expect(panel.locator("#settings-warnings")).toHaveText(warning);
        await expect(panel.locator("#settings-next")).toBeEnabled();
        await expect
          .poll(() => panel.evaluate((host) => host.scrollWidth <= host.clientWidth + 1))
          .toBe(true);
      }
    }
    expect(
      await page.evaluate(() => window.sent.filter((m) => m.payload?.type === "js_error")),
    ).toEqual([]);
    expect(errors).toEqual([]);
  });
}
