import { test } from "node:test";
import assert from "node:assert/strict";
import { JSDOM, VirtualConsole } from "jsdom";
import { html, choices, routes, states } from "./catalog.mjs";

function catalog(t) {
  const console = new VirtualConsole();
  const errors = [];
  console.on("jsdomError", (error) => errors.push(error.message));
  const { window } = new JSDOM(html, {
    runScripts: "outside-only",
    pretendToBeVisual: true,
    virtualConsole: console,
  });
  const sent = [];
  let receive;
  const { document } = window;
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
      sent.filter((m) => m.payload?.type === "js_error"),
      [],
    );
  });
  window.eval(document.querySelector("script").textContent);
  assert.equal(sent.at(-1).type, "ready");
  receive(choices);
  const tab = (route) => document.getElementById("tab-" + route.key);
  const panel = (route) => document.getElementById("panel-" + route.key);
  function open(route) {
    tab(route).click();
    assert.equal(sent.at(-1).key, route.key);
    receive(route);
    return panel(route).shadowRoot;
  }
  return { window, receive, sent, document, tab, panel, open };
}

test("only released tabs mount on demand and a stale route cannot replace the selection", (t) => {
  const { receive, sent, tab, panel, open, document, window } = catalog(t);
  const [pa, flow] = routes;
  assert.equal(document.querySelectorAll("[role=tab]").length, 2);
  assert.equal(sent.at(-1).key, pa.key);
  assert.equal(panel(flow).shadowRoot, null);
  open(pa);
  tab(pa).dispatchEvent(new window.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
  receive(pa);
  assert.equal(sent.at(-1).key, flow.key);
  const root = open(flow);
  assert.equal(panel(pa).hidden, true);
  assert.equal(tab(flow).getAttribute("aria-selected"), "true");
  for (let click = 0; click < 5; click++) root.getElementById("build-stamp").click();
  assert.equal(document.querySelectorAll("[role=tab]").length, 4);
  receive(choices);
  assert.equal(document.querySelectorAll("[role=tab]").length, 2);
  assert.equal(root.host.isConnected, false);
});

for (const route of routes) {
  test(route.key + " sends the selected tool and renders the matching material", (t) => {
    const { open, receive, window, sent } = catalog(t);
    const root = open(route);
    const [initial, selected] = states(route);
    receive(initial);
    const select = root.getElementById("tool-select");
    assert.equal(select.options.length, 2);
    assert.equal(root.getElementById("profile-filament").textContent, "PLA");
    select.value = "1";
    select.dispatchEvent(new window.Event("change"));
    assert.equal(sent.at(-1).payload.type, "select_tool");
    assert.equal(sent.at(-1).payload.tool, 1);
    receive(selected);
    assert.equal(root.getElementById("profile-filament").textContent, "PETG");
    assert.equal(select.value, "1");
    assert.equal(root.getElementById("generate").disabled, true);
  });
}

test("Max Flowrate retains manual values and ignores hidden panel actions", (t) => {
  const { open, receive, window, sent } = catalog(t);
  const [pa, flow] = routes;
  const root = open(flow);
  receive(states(flow)[0]);
  const input = root.querySelector("#test-fields input");
  input.value = "12";
  input.dispatchEvent(new window.Event("input"));
  open(pa);
  const count = sent.length;
  root.getElementById("language").dispatchEvent(new window.Event("change"));
  assert.equal(sent.length, count);
  assert.equal(open(flow), root);
  assert.equal(input.value, "12");
});

test("normalized and legacy beta versions retain release ordering", (t) => {
  const { window } = catalog(t);
  const compare = (a, b) =>
    window.compareReleaseVersions(window.parseReleaseVersion(a), window.parseReleaseVersion(b));
  assert.equal(compare("v1.5-beta", "1.5b0"), 0);
  assert.ok(compare("v1.5", "1.5b0") > 0);
  assert.ok(compare("1.5b1", "1.5rc1") < 0);
  assert.equal(window.parseReleaseVersion("unreleased"), null);
});
