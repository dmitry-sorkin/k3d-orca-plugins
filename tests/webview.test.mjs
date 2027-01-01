import { test } from "node:test";
import { readFileSync } from "node:fs";
import { setImmediate as settle } from "node:timers/promises";
import assert from "node:assert/strict";
import { JSDOM, VirtualConsole } from "jsdom";
import {
  html,
  choices,
  inputs,
  routes,
  routeFor,
  states,
  afterFilamentRemoval,
} from "./catalog.mjs";

function webview(t, documentHtml, releases = []) {
  const console = new VirtualConsole();
  const errors = [];
  console.on("jsdomError", (error) => errors.push(error.message));
  const { window } = new JSDOM(documentHtml, {
    runScripts: "outside-only",
    pretendToBeVisual: true,
    virtualConsole: console,
  });
  const sent = [];
  let receive;
  const { document } = window;
  window.fetch = async (url) => ({ ok: url === choices.releases_api, json: async () => releases });
  window.orca = {
    postMessage: (m) => sent.push(m),
    onMessage: (handler) => {
      receive = handler;
    },
  };
  t.after(() => {
    window.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(
      sent.filter((m) => (m.payload ?? m).type === "js_error"),
      [],
    );
  });
  for (const script of document.scripts) window.eval(script.textContent);
  return { window, receive, sent, document };
}

function catalog(t, { version = choices.version, releases } = {}) {
  const view = webview(t, html, releases);
  const { sent, receive, document } = view;
  assert.equal(sent.at(-1).type, "ready");
  receive({ ...choices, version });
  const tab = (route) => document.getElementById("tab-" + route.key);
  const panel = (route) => document.getElementById("panel-" + route.key);
  function open(route) {
    tab(route).click();
    assert.equal(sent.at(-1).key, route.key);
    receive(route);
    return panel(route).shadowRoot;
  }
  return { ...view, tab, panel, open };
}

test("only visible tabs mount on demand and a stale route cannot replace the selection", (t) => {
  const { receive, sent, tab, panel, open, document, window } = catalog(t);
  const pa = routeFor("pressure-advance");
  const retraction = routeFor("retraction");
  const flow = routeFor("max-flowrate");
  assert.equal(document.querySelectorAll("[role=tab]").length, 3);
  assert.equal(sent.at(-1).key, pa.key);
  assert.equal(panel(flow).shadowRoot, null);
  open(pa);
  tab(pa).dispatchEvent(new window.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
  receive(pa);
  assert.equal(sent.at(-1).key, retraction.key);
  const root = open(retraction);
  assert.equal(panel(pa).hidden, true);
  assert.equal(tab(retraction).getAttribute("aria-selected"), "true");
  revealHiddenTabs(root);
  assert.equal(document.querySelectorAll("[role=tab]").length, 4);
  receive(choices);
  assert.equal(document.querySelectorAll("[role=tab]").length, 3);
  assert.equal(root.host.isConnected, false);
});

for (const key of ["pressure-advance", "retraction", "max-flowrate"]) {
  test(`${key} build stamp toggles developer mode off`, (t) => {
    const { open, receive, document } = catalog(t);
    const route = routeFor(key);
    const root = open(route);
    receive(states(route)[0]);
    const developerField =
      key === "pressure-advance"
        ? "segment_height_mm"
        : key === "retraction"
          ? "tower_width_mm"
          : null;
    const visibleTabs = document.querySelectorAll("[role=tab]").length;
    if (developerField) assert.equal(root.getElementById(developerField), null);
    revealHiddenTabs(root);
    assert.equal(document.querySelectorAll("[role=tab]").length, visibleTabs + 1);
    assert.ok(document.getElementById("tab-accuracy"));
    if (developerField) assert.ok(root.getElementById(developerField));
    revealHiddenTabs(root);
    assert.equal(document.querySelectorAll("[role=tab]").length, visibleTabs);
    assert.equal(document.getElementById("tab-accuracy"), null);
    if (developerField) assert.equal(root.getElementById(developerField), null);
  });
}

for (const route of routes) {
  test(route.key + " sends the selected filament and renders the matching material", (t) => {
    const { open, receive, window, sent } = catalog(t);
    const root = open(route);
    const [initial, selected] = states(route);
    const { printer, process, filaments, selectedFilament, filamentTools } = inputs;
    receive(initial);
    assert.equal(root.getElementById("profile-printer").textContent, printer);
    assert.equal(root.getElementById("profile-process").textContent, process);
    const select = root.getElementById("filament-select");
    assert.equal(select.options.length, filaments.length);
    assert.deepEqual(
      Array.from(select.options, (option) => option.textContent),
      filaments.map((name, index) => `T${filamentTools[index]} - ${name}`),
    );
    assert.equal(root.getElementById("profile-filament").textContent, filaments[0]);
    select.value = String(selectedFilament);
    select.dispatchEvent(new window.Event("change"));
    assert.equal(sent.at(-1).payload.type, "select_filament");
    assert.equal(sent.at(-1).payload.filament, selectedFilament);
    receive(selected);
    assert.equal(root.getElementById("profile-filament").textContent, filaments[selectedFilament]);
    assert.equal(select.value, String(selectedFilament));
    assert.equal(root.getElementById("generate").disabled, true);
  });
}

test("retraction selects a filament from the shared profile card", (t) => {
  const { open, receive, sent, window } = catalog(t);
  const retraction = routeFor("retraction");
  const root = open(retraction);
  const [initial, selected] = states(retraction);
  const { filaments, filamentTools } = inputs;
  receive(initial);
  const select = root.getElementById("filament-select");
  assert.equal(select.options.length, filaments.length);
  assert.deepEqual(
    Array.from(select.options, (option) => option.textContent),
    filaments.map((name, index) => `T${filamentTools[index]} - ${name}`),
  );
  const nextFilament = 1;
  select.value = String(nextFilament);
  select.dispatchEvent(new window.Event("change"));
  assert.equal(sent.at(-1).payload.type, "select_filament");
  assert.equal(sent.at(-1).payload.filament, nextFilament);
  receive(selected);
  assert.equal(select.value, String(nextFilament));
});

for (const { key } of routes) {
  for (const retry of ["button", "reactivation", "focus"]) {
    test(key + " recovers after filament removal via " + retry, (t) => {
      const { open, receive, sent, window } = catalog(t);
      const { route, error, recovered } = afterFilamentRemoval(key);
      const root = open(route);
      const notice = root.getElementById("tool-error");
      const next = root.getElementById("tool-next");
      const labels = recovered.payload.catalog;
      const focus = () => window.dispatchEvent(new window.Event("focus"));
      const refreshCount = () =>
        sent.filter((m) => m.route_id === route.route_id && m.payload?.type === "refresh").length;

      receive(error);
      assert.equal(notice.hidden, false);
      assert.equal(notice.textContent, labels["error.filament"]);
      assert.equal(next.textContent, labels.refresh);
      assert.equal(root.getElementById("settings-next").disabled, true);
      assert.equal(root.getElementById("generate").disabled, true);

      const before = refreshCount();
      if (retry === "button") {
        root.host.dispatchEvent(new window.Event("pointerenter"));
        assert.equal(refreshCount(), before);
        next.click();
      } else if (retry === "focus") {
        focus();
      } else {
        open(routes.find((other) => other.key !== key));
        focus();
        open(route);
      }
      assert.equal(refreshCount(), before + 1);
      focus();
      assert.equal(refreshCount(), before + 1);

      receive(recovered);
      assert.equal(notice.hidden, true);
      assert.equal(root.getElementById("profile-printer").textContent, inputs.printer);
      assert.equal(root.getElementById("filament-choice").hidden, true);
      assert.equal(next.textContent, labels["wizard.next"]);
      assert.equal(next.disabled, false);
    });
  }
}

for (const { key } of routes) {
  test(key + " reloads the plate map on activation and the refresh button", (t) => {
    const { open, receive, sent, window } = catalog(t);
    const route = routeFor(key);
    const root = open(route);
    const initial = states(route)[0];
    receive(initial);
    const refreshes = () =>
      sent.filter((m) => m.route_id === route.route_id && m.payload?.type === "refresh");

    root.host.dispatchEvent(new window.Event("pointerenter"));
    assert.equal(refreshes().at(-1).payload.reload_plate_map, undefined);

    receive(initial);
    window.dispatchEvent(new window.Event("focus"));
    assert.equal(refreshes().at(-1).payload.reload_plate_map, true);

    receive(initial);
    root.host.dispatchEvent(new window.Event("calculator-activated"));
    assert.equal(refreshes().at(-1).payload.reload_plate_map, true);

    receive(initial);
    root.getElementById("tool-refresh").click();
    assert.equal(refreshes().at(-1).payload.reload_plate_map, true);
  });
}

test("Max Flowrate retains manual values and ignores hidden panel actions", (t) => {
  const { open, receive, window, sent } = catalog(t);
  const pa = routeFor("pressure-advance");
  const flow = routeFor("max-flowrate");
  const root = open(flow);
  receive(states(flow)[0]);
  const field = "start_flow_mm3_s";
  const manualValue = "12";
  const input = root.getElementById(field);
  input.value = manualValue;
  input.dispatchEvent(new window.Event("input"));
  open(pa);
  const count = sent.length;
  root.getElementById("language").dispatchEvent(new window.Event("change"));
  assert.equal(sent.length, count);
  assert.equal(open(flow).getElementById(field).value, manualValue);
});

for (const route of routes) {
  test(route.key + " checks the filament count when opened or reactivated", async (t) => {
    const { open, receive, sent, window } = catalog(t);
    const root = open(route);
    const [initial, selected] = states(route);
    const labels = initial.payload.catalog;
    const controls = () =>
      sent.filter((m) => m.route_id === route.route_id && m.payload?.type === "filament_count");
    receive(initial);
    receive(selected);
    const refresh = root.getElementById("tool-refresh");
    const next = root.getElementById("tool-next");
    assert.equal(refresh.textContent, labels.refresh);
    assert.equal(next.textContent, labels["wizard.next"]);
    assert.equal(refresh.disabled, false);
    assert.deepEqual(controls(), []);
    refresh.click();
    assert.equal(sent.at(-1).payload.type, "refresh");
    receive(selected);
    root.host.dispatchEvent(new window.Event("calculator-activated"));
    assert.equal(controls().length, 1);
    root.host.dispatchEvent(new window.Event("calculator-activated"));
    assert.equal(controls().length, 1);
    receive({
      type: "route_message",
      route_id: route.route_id,
      payload: { type: "filament_count", ok: false },
    });
    const error = root.getElementById("tool-error");
    assert.equal(root.getElementById("step-tool").open, true);
    assert.equal(error.hidden, false);
    assert.equal(error.textContent, labels["error.filaments"]);
    assert.equal(root.getElementById("generate").disabled, true);
    receive(selected);
    assert.equal(error.hidden, true);
    assert.equal(next.textContent, labels["wizard.next"]);
    next.click();
    assert.equal(root.getElementById("step-tool").open, false);
    const beforeOpen = controls().length;
    root.getElementById("step-tool").querySelector("summary").click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.equal(controls().length, beforeOpen + 1);
    receive({
      type: "route_message",
      route_id: route.route_id,
      payload: { type: "filament_count", ok: true },
    });
    assert.equal(error.hidden, true);
  });
}
for (const key of ["pressure-advance", "max-flowrate", "retraction"]) {
  test(key + " opens the calibration guide through Orca", (t) => {
    const { root, sent } = openCalibrator(t, key);
    const link = root.getElementById("methodology");
    assert.equal(link.hidden, false);
    link.click();
    assert.equal(sent.at(-1).payload.type, "open_methodology");
  });
}

const standalone = JSON.parse(readFileSync("build/standalone.json", "utf8"));
for (const item of choices.items) {
  test(item.key + " shows the current printer and process on its standalone page", (t) => {
    const { sent, receive, document } = webview(t, standalone[item.key]);
    assert.ok(sent.some((message) => ["ready", "resume", "refresh"].includes(message.type)));
    receive(states(routeFor(item.key))[0].payload);
    const root = document.getElementById("calculator").shadowRoot;
    const profile = root.getElementById("profile").textContent;
    assert.ok(profile.includes(inputs.printer) && profile.includes(inputs.process));
  });
}

function revealHiddenTabs(root) {
  for (let click = 0; click < 5; click++) root.getElementById("build-stamp").click();
}

function openCalibrator(t, key) {
  const { open, receive, sent, window } = catalog(t);
  if (choices.items.find((item) => item.key === key).hidden)
    revealHiddenTabs(open(routeFor("max-flowrate")));
  const route = routeFor(key);
  const root = open(route);
  receive(states(route)[0]);
  return { root, sent, window };
}

test("Accuracy shows the prototype warning at the top", (t) => {
  const { root, window } = openCalibrator(t, "accuracy");
  const banner = root.querySelector(".prototype-warning");
  assert.ok(banner);
  assert.equal(banner.getAttribute("role"), "note");
  assert.equal(banner.hidden, false);
  assert.equal(banner.parentElement, root.querySelector("main"));
  assert.equal(banner.parentElement.firstElementChild, banner);
  assert.notEqual(window.getComputedStyle(banner).backgroundColor, "rgba(0, 0, 0, 0)");
  const state = states(routeFor("accuracy"))[0].payload;
  const warning = state.strings["warning.not_ready"];
  assert.equal(banner.textContent, warning);
  assert.ok(banner.textContent.length > 20);
});

test("released calibrators do not show the prototype warning", (t) => {
  for (const key of ["pressure-advance", "retraction", "max-flowrate"]) {
    const { root } = openCalibrator(t, key);
    assert.equal(root.querySelector(".prototype-warning"), null, key);
  }
});

test("PA lets the user review a Bambu flow warning before accepting that exact plan", (t) => {
  const { open, receive, sent, window } = catalog(t);
  const pa = routeFor("pressure-advance");
  const root = open(pa);
  const [initial, changed] = states(pa);
  const field = (id) => root.getElementById(id);
  const reply = (payload) => receive({ ...initial, payload });
  const state = initial.payload;
  const values = { ...state.values, firmware: ["bambu", "printer_model"] };
  reply({ ...state, values });
  const warning = "25 mm³/s exceeds 12 mm³/s";
  const plan = {
    type: "samples",
    columns: [],
    rows: [],
    notes: [],
    warnings: [warning],
    requires_confirmation: true,
    plan_id: "first",
  };
  reply({ ...plan, preview: true });
  assert.equal(field("settings-warnings").textContent, warning);
  assert.equal(field("settings-next").disabled, false);
  for (const step of ["plate", "pipeline"]) reply({ type: "wizard_check", step, ok: true });
  const prepare = field("generate");
  prepare.click();
  const count = sent.length;
  reply(plan);
  assert.equal(sent.length, count);
  assert.equal(field("omitted").textContent, warning);
  assert.equal(prepare.textContent, state.catalog["wizard.bambu.prepare_above_limit"]);
  prepare.click();
  assert.equal(sent.at(-1).payload.accepted_plan_id, plan.plan_id);
  reply(plan);
  const input = field("flow_end_mm3_s");
  input.value = "20";
  input.dispatchEvent(new window.Event("input"));
  prepare.click();
  assert.equal(sent.at(-1).payload.accepted_plan_id, undefined);
  reply({ ...plan, plan_id: "second" });
  reply({ ...changed.payload, values });
  assert.equal(prepare.textContent, state.catalog["wizard.generate"]);
  prepare.click();
  assert.equal(sent.at(-1).payload.accepted_plan_id, undefined);
  reply({ ...plan, preview: true, warnings: [], requires_confirmation: false });
  assert.equal(field("settings-warnings").hidden, true);
});

test("PA rechecks a changed Bambu profile and preserves manual flow bounds", async (t) => {
  const { open, receive, sent, window } = catalog(t);
  const pa = routeFor("pressure-advance");
  const root = open(pa);
  const [initial, changed] = states(pa);
  receive(initial);
  const field = (id) => root.getElementById(id);
  field("step-settings").open = true;
  const tick = () => new Promise((resolve) => window.setTimeout(resolve, 10));
  await tick();
  const reply = (payload) => receive({ ...initial, payload });
  reply({ type: "samples", preview: true });
  const goal = "flow";
  const manual = "8.5";
  for (const [id, value] of [
    ["goal", goal],
    ["flow_start_mm3_s", manual],
  ]) {
    field(id).value = value;
    field(id).dispatchEvent(new window.Event("input"));
  }
  reply({ type: "errors", items: [{ field: "firmware", message: "Unsupported printer" }] });
  assert.equal(field("settings-next").disabled, true);
  const limit = 12;
  const values = {
    ...changed.payload.values,
    firmware: ["bambu", "printer_model"],
    flow_start_mm3_s: [7.9, "nozzle_diameter"],
    flow_end_mm3_s: [limit, "filament_max_volumetric_speed"],
  };
  const count = sent.length;
  reply({ ...changed.payload, values });
  await tick();
  const preview = sent.slice(count).find((item) => item.payload?.type === "preview");
  assert.equal(preview.payload.overrides.flow_start_mm3_s, manual);
  assert.equal(preview.payload.overrides.goal, goal);
  reply({ type: "samples", preview: true });
  assert.equal(field("settings-next").disabled, false);
  assert.equal(field("flow_start_mm3_s").value, manual);
  assert.equal(field("flow_end_mm3_s").value, String(limit));
  assert.equal(field("smooth_time_s").disabled, true);
  assert.equal(field("auto-preview").closest("label").hidden, true);
  receive(initial);
  assert.equal(field("auto-preview").closest("label").hidden, false);
});

test("Pressure Advance shows only the selected goal's bounds and keeps both speeds", (t) => {
  const { root, window } = openCalibrator(t, "pressure-advance");
  const goal = root.getElementById("goal");
  const visible = (id) => !root.getElementById(id).closest("[hidden]");
  const bounds = {
    smooth_time: ["smooth_start_s", "smooth_end_s"],
    acceleration: ["acceleration_start_mm_s2", "acceleration_end_mm_s2"],
    flow: ["flow_start_mm3_s", "flow_end_mm3_s"],
  };
  const defaultGoal = "none";
  assert.equal(goal.value, defaultGoal);
  assert.equal(root.getElementById("pa_step").value, "0.01");
  for (const choice of [...Object.keys(bounds), defaultGoal]) {
    goal.value = choice;
    goal.dispatchEvent(new window.Event("input"));
    assert.ok(visible("slow_speed_mm_s") && visible("fast_speed_mm_s") && visible("smooth_time_s"));
    for (const [kind, fields] of Object.entries(bounds)) {
      for (const field of fields) assert.equal(visible(field), kind === choice, field);
    }
  }
});

test("unlocked Accuracy allows capture but cannot delete an absent run", (t) => {
  const { root, sent } = openCalibrator(t, "accuracy");
  assert.equal(root.getElementById("delete-run").disabled, true);
  const action = "capture";
  root.getElementById(action).click();
  assert.equal(sent.at(-1).payload.type, action);
});

test("Retraction can request a calculation from the wizard", (t) => {
  const { root, sent } = openCalibrator(t, "retraction");
  const action = "inspect";
  root.getElementById("settings-next").click();
  assert.equal(sent.at(-1).payload.type, action);
});

test("Retraction uses the wizard with paired sweep ranges", (t) => {
  const { root } = openCalibrator(t, "retraction");
  const state = states(routeFor("retraction"))[0].payload;
  for (const step of ["tool", "settings", "generate"]) {
    assert.ok(root.getElementById("step-" + step), step);
  }
  const ranges = [
    {
      first: "retract_length_bottom_mm",
      second: "retract_length_top_mm",
      label: "field.retract_length_range",
      help: "help.retract_length_range",
      unit: "unit.mm",
    },
    {
      first: "retract_speed_bottom_mm_s",
      second: "retract_speed_top_mm_s",
      label: "field.retract_speed_range",
      help: "help.retract_speed_range",
      unit: "unit.mm_s",
    },
  ];
  for (const range of ranges) {
    const first = root.getElementById(range.first);
    const second = root.getElementById(range.second);
    assert.ok(first, range.first);
    assert.ok(second, range.second);
    const row = first.closest("tr");
    assert.equal(second.closest("tr"), row, range.first);
    assert.equal(row.querySelector(".param-name label").textContent, state.catalog[range.label]);
    assert.equal(row.querySelector(".help").textContent, state.catalog[range.help]);
    assert.equal(row.querySelector(".param-unit").textContent, state.catalog[range.unit]);
    for (const key of [range.first, range.second]) {
      const field = state.fields.find((candidate) => candidate.key === key);
      assert.equal(root.getElementById(key).value, String(field.default), key);
    }
  }
  assert.equal(root.getElementById("inspect"), null);
  assert.equal(root.getElementById("segment_height_mm"), null);
  assert.equal(root.getElementById("tower_width_mm"), null);
  assert.equal(root.getElementById("raft_width_mm"), null);
  assert.equal(root.getElementById("segment_count"), null);
  const stepFields = [
    {
      key: "retract_length_step_mm",
      label: "field.retract_length_step_mm",
      help: "help.retract_length_step_mm",
      unit: "unit.mm",
    },
    {
      key: "retract_speed_step_mm_s",
      label: "field.retract_speed_step_mm_s",
      help: "help.retract_speed_step_mm_s",
      unit: "unit.mm_s",
    },
  ];
  for (const step of stepFields) {
    const input = root.getElementById(step.key);
    assert.ok(input, step.key);
    const row = input.closest("tr");
    assert.equal(row.querySelector(".param-name label").textContent, state.catalog[step.label]);
    assert.equal(row.querySelector(".help").textContent, state.catalog[step.help]);
    assert.equal(row.querySelector(".param-unit").textContent, state.catalog[step.unit]);
    const field = state.fields.find((candidate) => candidate.key === step.key);
    assert.equal(input.value, String(field.default), step.key);
  }
  const hardMode = root.getElementById("hard_mode");
  assert.equal(hardMode.closest("td").classList.contains("param-input"), true);
  assert.equal(hardMode.parentElement.className, "toggle-control");
});

test("Retraction exposes advanced controls only in developer mode", (t) => {
  const { open, receive, window } = catalog(t);
  const flow = routeFor("max-flowrate");
  const flowRoot = open(flow);
  receive(states(flow)[0]);
  const retraction = routeFor("retraction");
  revealHiddenTabs(flowRoot);
  const root = open(retraction);
  receive(states(retraction)[0]);
  const state = states(retraction)[0].payload;
  const developerFields = [
    "tower_width_mm",
    "raft_width_mm",
    "segment_height_mm",
    "layer_height_mm",
    "outer_wall_line_width_mm",
    "first_layer_line_width_mm",
    "print_speed_mm_s",
    "first_layer_speed_mm_s",
    "acceleration_mm_s2",
  ];
  for (const key of developerFields) {
    const input = root.getElementById(key);
    assert.ok(input, key);
    const field = state.fields.find((candidate) => candidate.key === key);
    assert.equal(input.value, String(state.values[key]?.[0] ?? field.default), key);
    assert.equal(input.closest("tr").querySelector(".help"), null, key);
    assert.equal(input.hasAttribute("aria-describedby"), false, key);
  }
  assert.ok(root.getElementById("apply_pressure_advance"));
  assert.equal(root.getElementById("pressure_advance").closest("tr").hidden, true);
  assert.equal(root.getElementById("layer_height_limit_mm"), null);
  assert.equal(root.getElementById("nozzle_temperature_c"), null);
  const disable = { type: "developer_mode", enabled: false };
  receive({ type: "route_message", route_id: retraction.route_id, payload: disable });
  for (const key of developerFields) assert.equal(root.getElementById(key), null, key);
  assert.ok(root.getElementById("retract_length_step_mm"));
  assert.ok(root.getElementById("retract_speed_step_mm_s"));
  receive({
    type: "route_message",
    route_id: retraction.route_id,
    payload: { ...disable, enabled: true },
  });
  const apply = root.getElementById("apply_pressure_advance");
  apply.checked = true;
  apply.dispatchEvent(new window.Event("input"));
  assert.equal(root.getElementById("pressure_advance").closest("tr").hidden, false);
});

test("Retraction shows the simultaneous length and speed warning in yellow", (t) => {
  const { open, receive, window } = catalog(t);
  const retraction = routeFor("retraction");
  const root = open(retraction);
  const state = states(retraction)[0].payload;
  receive(states(retraction)[0]);
  const warning = state.catalog["warning.separate_length_speed"];
  receive({
    type: "route_message",
    route_id: retraction.route_id,
    payload: {
      type: "samples",
      preview: true,
      warnings: [warning],
      requires_confirmation: false,
    },
  });
  const notices = root.getElementById("settings-warnings");
  assert.equal(notices.hidden, false);
  assert.equal(notices.textContent, warning);
  const notice = notices.querySelector(".settings-warning");
  assert.ok(notice);
  assert.notEqual(window.getComputedStyle(notice).backgroundColor, "rgba(0, 0, 0, 0)");
});

for (const key of ["pressure-advance", "retraction", "max-flowrate", "accuracy"]) {
  test(`${key} centers text in every input field`, (t) => {
    const { root, window } = openCalibrator(t, key);
    const inputs = [
      ...root.querySelectorAll(
        'input:not([type="checkbox"]):not([type="radio"]):not([type="file"])',
      ),
    ];
    assert.ok(inputs.length > 0, key);
    for (const input of inputs) {
      assert.equal(window.getComputedStyle(input).textAlign, "center", input.id || input.outerHTML);
    }
  });
}

test("Max Flowrate sends support links through Orca", (t) => {
  const { root, sent } = openCalibrator(t, "max-flowrate");
  for (const site of ["boosty", "donatex", "donate.stream"]) {
    root.querySelector('[data-support="' + site + '"]').click();
    assert.equal(sent.at(-1).payload.type, "open_support");
    assert.equal(sent.at(-1).payload.site, site);
  }
});

test("Max Flowrate CSV reports the last flow before 10% under-extrusion", (t) => {
  const { open, receive, sent } = catalog(t);
  const flow = routeFor("max-flowrate");
  const root = open(flow);
  receive(states(flow)[0]);
  const lastGoodFlow = 10;
  const belowCutoff = "2," + lastGoodFlow + ",9.01,no";
  const atCutoff = "3,15,9,no";
  const relativeAtCutoff = "90.00";
  root.getElementById("analysis-load").click();
  assert.equal(sent.at(-1).payload.type, "load_analysis_csv");
  receive({
    type: "route_message",
    route_id: flow.route_id,
    payload: {
      type: "analysis_load",
      ok: true,
      path: "readings.csv",
      content: [
        "# Reference mass 200 mm,10",
        "number,flow,mass,skip",
        "1,5,10,no",
        belowCutoff,
        atCutoff,
      ].join("\n"),
    },
  });
  assert.ok(root.getElementById("analysis-table").textContent.includes(relativeAtCutoff + "%"));
  root.getElementById("analysis-save-csv").click();
  const saved = sent.at(-1).payload;
  assert.equal(saved.type, "save_analysis_csv");
  const lines = saved.content.split(/\r?\n/);
  assert.ok(lines.includes(belowCutoff + ",90.10,9.90"));
  assert.ok(lines.includes(atCutoff + "," + relativeAtCutoff + ",10.00"));
  assert.ok(lines.includes('"# MVF, mm³/s",' + lastGoodFlow));
});

const legacyBeta = "v1.5-beta";
const candidate = "v1.5rc1";
const stable = "v1.5";
const nightly = "nightly-20261226-abcdef01abcd";
for (const [version, tags, update] of [
  ["1.4", ["nightly", nightly], null],
  ["1.4", [nightly, legacyBeta], legacyBeta],
  ["1.5b0", [legacyBeta], null],
  ["1.5b1", [candidate], candidate],
  ["1.5rc1", ["v1.5b1"], null],
  ["1.5b0", [stable, candidate], stable],
]) {
  test("release notice for " + version + " with " + tags.join(", "), async (t) => {
    const releases = [
      { tag_name: "v999.0", draft: true },
      { tag_name: "unreleased" },
      ...tags.map((tag_name) => ({ tag_name })),
    ];
    const { document, sent } = catalog(t, { version, releases });
    await settle();
    const link = document.getElementById("update-link");
    assert.equal(link.hidden, update === null);
    if (update) {
      assert.equal(link.title, update);
      assert.equal(link.href, choices.releases_url);
      assert.ok(link.textContent.includes(choices.strings["update.available"]));
      link.click();
      assert.equal(sent.at(-1).type, "open_releases");
    }
  });
}

function chartFromAnalysis(t, { firstPoint, laterPoints, referenceMass, skipPoints = [] }) {
  const { open, receive, window, sent } = catalog(t);
  const flow = routeFor("max-flowrate");
  const root = open(flow);
  receive(states(flow)[0]);
  const skipDay = "yes";
  const keepDay = "no";
  root.getElementById("analysis-save-csv").click();
  assert.equal(sent.at(-1).payload.type, "save_analysis_csv");
  const columns = ["number", "flow", "mass", "skip"];
  const rowFor = (number, flow, skip) =>
    columns.map((column) => ({ number, flow, mass: 0, skip })[column]).join(",");
  const allPoints = [firstPoint, ...laterPoints];
  const csv = [
    "No.,Flow, mm³/s,Sample mass, g,Skip steps",
    ...allPoints.map((point, index) =>
      rowFor(index + 1, point.flow, skipPoints.includes(point.flow) ? skipDay : keepDay),
    ),
  ].join(String.fromCharCode(13, 10));
  receive({
    type: "route_message",
    route_id: flow.route_id,
    payload: {
      type: "analysis_load",
      ok: true,
      path: "chart.csv",
      content: csv,
    },
  });
  const reference = root.getElementById("analysis-reference-mass");
  reference.value = String(referenceMass);
  reference.dispatchEvent(new window.Event("input"));
  const dataRows = [...root.querySelectorAll("#analysis-table tbody tr")];
  assert.equal(dataRows.length, allPoints.length);
  for (const [index, row] of dataRows.entries()) {
    const mass = row.querySelector(".analysis-mass-input");
    const point = allPoints[index];
    mass.value = String(point.relative);
    mass.dispatchEvent(new window.Event("input"));
  }

  const svg = root.getElementById("analysis-chart");
  assert.equal(svg.querySelectorAll(".chart-point").length, allPoints.length);
  return { root, svg, window, allPoints };
}

test("Max Flowrate chart colors the dashed origin by MOR and keeps skipped joins solid", (t) => {
  const referenceMass = 100;
  const firstPoint = { flow: 10, relative: referenceMass * 0.96 };
  const skippedFlow = 20;
  const laterFlow = 30;
  const laterRelative = referenceMass * 0.96;
  const { root, svg, window } = chartFromAnalysis(t, {
    firstPoint,
    laterPoints: [
      { flow: skippedFlow, relative: laterRelative },
      { flow: laterFlow, relative: laterRelative },
    ],
    referenceMass,
    skipPoints: [skippedFlow],
  });
  const lines = [...svg.querySelectorAll(".chart-line")];
  const dashedLines = lines.filter((line) => line.classList.contains("chart-line-dashed"));
  assert.equal(dashedLines.length, 3);
  assert.ok(dashedLines.every((line) => line.classList.contains("chart-line-origin")));
  assert.deepEqual(
    dashedLines.map((line) => [...line.classList].at(-1)),
    ["chart-line-green", "chart-line-blue", "chart-line-yellow"],
  );
  assert.equal(lines[0], dashedLines[0]);
  const xMin = 0;
  const xMax = laterFlow;
  const plotWidth = Number(svg.getAttribute("viewBox").split(" ")[2]) - 84;
  const expectedX = (flow) => (64 + (flow / xMax) * plotWidth).toFixed(2);
  assert.equal(dashedLines[0].getAttribute("x1"), expectedX(xMin));
  assert.equal(dashedLines.at(-1).getAttribute("x2"), expectedX(firstPoint.flow));
  const yMin = 88,
    yMax = 102,
    top = 28,
    plotHeight = 288;
  const expectedY = (value) => (top + ((yMax - value) / (yMax - yMin)) * plotHeight).toFixed(2);
  const y100 = 100;
  assert.equal(dashedLines[0].getAttribute("y1"), expectedY(y100));
  assert.equal(dashedLines.at(-1).getAttribute("y2"), expectedY(firstPoint.relative));
  for (const line of lines.slice(dashedLines.length))
    assert.equal(line.classList.contains("chart-line-dashed"), false);
  assert.equal(lines[dashedLines.length].getAttribute("x1"), expectedX(firstPoint.flow));
  assert.equal(lines[dashedLines.length].getAttribute("y1"), expectedY(firstPoint.relative));
  const skipBox = root.querySelectorAll(".analysis-skip-input")[2];
  skipBox.checked = true;
  skipBox.dispatchEvent(new window.Event("change"));
  const afterSkipLines = [...svg.querySelectorAll(".chart-line")];
  const afterSkipDashed = afterSkipLines.filter((line) =>
    line.classList.contains("chart-line-dashed"),
  );
  assert.equal(afterSkipDashed.length, 1);
  assert.ok(afterSkipDashed[0].classList.contains("chart-line-origin"));
  assert.ok(afterSkipDashed[0].classList.contains("chart-line-green"));
  assert.equal(afterSkipLines[0].getAttribute("x1"), expectedX(xMin));
  assert.equal(afterSkipLines[0].getAttribute("x2"), expectedX(firstPoint.flow));
  assert.equal(afterSkipLines[0].getAttribute("y1"), expectedY(y100));
  assert.equal(afterSkipLines[0].getAttribute("y2"), expectedY(firstPoint.relative));
  assert.ok(afterSkipLines.slice(1).every((line) => !line.classList.contains("chart-line-dashed")));
});

for (const [firstFlow, categories] of [
  [4, ["chart-line-green"]],
  [6, ["chart-line-green", "chart-line-blue"]],
  [9.5, ["chart-line-green", "chart-line-blue", "chart-line-yellow"]],
  [10, ["chart-line-green", "chart-line-blue", "chart-line-yellow"]],
]) {
  test(`Max Flowrate dashed origin line follows MOR colour boundaries for first flow ${firstFlow}`, (t) => {
    const referenceMass = 100;
    const referenceFlow = 10;
    const skippedFlow = 12;
    const relative = referenceMass * 0.96;
    const firstPoint = { flow: firstFlow, relative };
    const laterPoints =
      firstFlow === referenceFlow
        ? [{ flow: skippedFlow, relative }]
        : [
            { flow: referenceFlow, relative },
            { flow: skippedFlow, relative },
          ];
    const { svg } = chartFromAnalysis(t, {
      firstPoint,
      laterPoints,
      referenceMass,
      skipPoints: [skippedFlow],
    });
    const originLines = [...svg.querySelectorAll(".chart-line-origin")];
    assert.deepEqual(
      originLines.map((line) =>
        [...line.classList].find(
          (name) =>
            name.startsWith("chart-line-") &&
            name !== "chart-line-dashed" &&
            name !== "chart-line-origin",
        ),
      ),
      categories,
    );
    assert.ok(originLines.every((line) => line.classList.contains("chart-line-dashed")));
    assert.ok(
      originLines.every(
        (line) =>
          !line.classList.contains("chart-line-green") || categories.includes("chart-line-green"),
      ),
    );
    const solidLines = [...svg.querySelectorAll(".chart-line:not(.chart-line-origin)")];
    assert.ok(solidLines.some((line) => line.classList.contains("chart-line-red")));
    assert.ok(solidLines.every((line) => !line.classList.contains("chart-line-dashed")));
  });
}

test("Pressure Advance shows developer geometry fields only after build-stamp unlock", (t) => {
  const { open, receive } = catalog(t);
  const pa = routeFor("pressure-advance");
  const root = open(pa);
  receive(states(pa)[0]);
  const developerFields = new Map([
    ["segment_height_mm", "3"],
    ["tower_width_mm", "40"],
    ["slow_line_length_mm", "2"],
    ["perimeter_count", "2"],
  ]);
  const alwaysHiddenFields = [
    "layer_height_limit_mm",
    "min_speed_delta_mm_s",
    "max_speed_delta_mm_s",
  ];
  for (const key of [...developerFields.keys(), ...alwaysHiddenFields]) {
    assert.equal(root.getElementById(key), null);
  }
  revealHiddenTabs(root);
  for (const [key, expected] of developerFields) {
    const input = root.getElementById(key);
    assert.ok(input, key);
    assert.equal(input.value, expected, key);
    assert.equal(input.closest("tr").querySelector(".help"), null, key);
    assert.equal(input.hasAttribute("aria-describedby"), false, key);
  }
  for (const key of alwaysHiddenFields) assert.equal(root.getElementById(key), null);
});

test("Pressure Advance receives developer mode enabled from another calibrator", (t) => {
  const { open, receive, document } = catalog(t);
  const pa = routeFor("pressure-advance");
  const paRoot = open(pa);
  receive(states(pa)[0]);
  const flow = routeFor("max-flowrate");
  const flowRoot = open(flow);
  receive(states(flow)[0]);
  assert.equal(paRoot.getElementById("segment_height_mm"), null);
  revealHiddenTabs(flowRoot);
  assert.ok(paRoot.getElementById("segment_height_mm"));
  assert.ok(paRoot.getElementById("perimeter_count"));
  revealHiddenTabs(flowRoot);
  assert.equal(paRoot.getElementById("segment_height_mm"), null);
  assert.equal(document.querySelectorAll("[role=tab]").length, 3);
});
