const element = id => document.getElementById(id);
const choices = element("choices");
const panels = element("panels");
const tabs = new Map();
const routes = new Map();
let activeRoute;
let requestedTab;
let lastChoices;
let calibratorsUnlocked = false;

function selectTab(key) {
  if (key === requestedTab) return;
  requestedTab = key;
  orca.postMessage({type: "open", key});
}

function showRoute({key, route_id: id}) {
  const tab = tabs.get(key);
  if (!tab || key !== requestedTab) return;

  for (const entry of tabs.values()) {
    const selected = entry === tab;
    entry.button.setAttribute("aria-selected", String(selected));
    entry.button.tabIndex = selected ? 0 : -1;
    entry.panel.hidden = !selected;
  }
  const existing = routes.get(id);
  if (existing) {
    activeRoute = existing;
    tab.panel.dispatchEvent(new Event("calculator-activated"));
    return;
  }

  // Mount each calculator once so form values, results and measurement
  // drafts stay in the panel when the user switches to a different tab.
  const root = tab.panel.attachShadow({mode: "open"});
  root.append(element("calculator-" + key).content.cloneNode(true));
  const route = {id};
  routes.set(id, route);
  activeRoute = route;
  route.dispose = calculatorMounts[key](root, {
    onMessage(listener) { route.receive = listener; },
    postMessage(payload) {
      if (activeRoute === route) orca.postMessage({type: "route_message", route_id: id, payload});
    },
    revealCalibrators() { revealHiddenCalibrators(); }
  });
}

function addTab(item, message) {
  const {key} = item;
  const button = document.createElement("button");
  button.type = "button";
  button.id = "tab-" + key;
  button.textContent = item.in_development ? item.label + " · " + message.strings.development : item.label;
  button.tabIndex = -1;
  button.setAttribute("role", "tab");
  button.setAttribute("aria-selected", "false");
  button.setAttribute("aria-controls", "panel-" + key);
  button.addEventListener("click", () => selectTab(key));

  const panel = document.createElement("div");
  panel.id = "panel-" + key;
  panel.className = "tab-panel";
  panel.hidden = true;
  panel.tabIndex = 0;
  panel.setAttribute("role", "tabpanel");
  panel.setAttribute("aria-labelledby", button.id);

  tabs.set(key, {button, panel});
  choices.append(button);
  panels.append(panel);
}

function renderChoices(message) {
  activeRoute = undefined;
  requestedTab = undefined;
  lastChoices = message;
  calibratorsUnlocked = false;
  for (const route of routes.values()) route.dispose?.();
  routes.clear();
  tabs.clear();
  choices.replaceChildren();
  panels.replaceChildren();
  document.documentElement.lang = message.language;
  choices.setAttribute("aria-label", message.strings.title);

  const items = message.items.filter(({key, hidden}) =>
    Object.hasOwn(calculatorMounts, key) && !hidden);
  for (const item of items) addTab(item, message);
  if (items.length) selectTab(items[0].key);
}

function revealHiddenCalibrators() {
  if (calibratorsUnlocked || !lastChoices) return;
  calibratorsUnlocked = true;
  for (const item of lastChoices.items) {
    if (!item.hidden || tabs.has(item.key) || !Object.hasOwn(calculatorMounts, item.key)) continue;
    addTab(item, lastChoices);
  }
}

choices.addEventListener("keydown", event => {
  const buttons = [...tabs.values()].map(tab => tab.button);
  const current = buttons.indexOf(event.target);
  if (current < 0) return;
  const offset = {ArrowLeft: -1, ArrowRight: 1}[event.key];
  let next;
  if (offset) next = (current + offset + buttons.length) % buttons.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = buttons.length - 1;
  else return;
  event.preventDefault();
  buttons[next].focus();
  buttons[next].click();
});

orca.onMessage(message => {
  if (message.type === "choices") {
    renderChoices(message);
  } else if (message.type === "route") {
    showRoute(message);
  } else if (message.type === "route_message") {
    routes.get(message.route_id)?.receive?.(message.payload);
  }
});
orca.postMessage({type: "ready", locale: navigator.language});
