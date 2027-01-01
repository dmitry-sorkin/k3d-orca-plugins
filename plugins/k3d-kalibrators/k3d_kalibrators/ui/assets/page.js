const element = (id) => document.getElementById(id);
const choices = element("choices");
const panels = element("panels");
const tabs = new Map();
const routes = new Map();
let activeRoute;
let requestedTab;
let lastChoices;
let calibratorsUnlocked = false;
let updateCheckSequence = 0;

const updateLink = element("update-link");
const updateLinkText = element("update-link-text");

updateLink.addEventListener("click", (event) => {
  event.preventDefault();
  orca.postMessage({ type: "open_releases" });
});

function parseReleaseVersion(value) {
  const match = /^v?(\d+(?:\.\d+)*)(?:-?([a-z]+)(?:\.?(\d+))?)?$/i.exec(String(value ?? "").trim());
  if (!match) return null;
  const channels = { alpha: 0, a: 0, beta: 1, b: 1, pre: 2, preview: 2, rc: 3 };
  const label = (match[2] || "").toLowerCase();
  if (label && !Object.hasOwn(channels, label)) return null;
  return {
    parts: match[1].split(".").map(Number),
    prerelease: label ? channels[label] : null,
    number: match[3] ? Number(match[3]) : 0,
  };
}

function compareReleaseVersions(left, right) {
  const length = Math.max(left.parts.length, right.parts.length);
  for (let index = 0; index < length; index += 1) {
    const difference = (left.parts[index] || 0) - (right.parts[index] || 0);
    if (difference) return difference;
  }
  if (left.prerelease === null || right.prerelease === null) {
    if (left.prerelease === right.prerelease) return 0;
    return left.prerelease === null ? 1 : -1;
  }
  if (left.prerelease !== right.prerelease) return left.prerelease - right.prerelease;
  return left.number - right.number;
}

function resetUpdateNotice() {
  updateCheckSequence += 1;
  updateLink.hidden = true;
  updateLink.removeAttribute("href");
  updateLink.removeAttribute("title");
  updateLinkText.textContent = "";
}

async function checkForUpdate(message) {
  const current = parseReleaseVersion(message.version);
  if (!current || typeof message.releases_api !== "string") return;
  const sequence = updateCheckSequence;
  try {
    const response = await fetch(message.releases_api, {
      headers: { Accept: "application/vnd.github+json" },
      cache: "no-store",
      credentials: "omit",
    });
    if (!response.ok) return;
    const releases = await response.json();
    if (!Array.isArray(releases)) return;
    let newest;
    for (const release of releases) {
      if (!release || release.draft) continue;
      const version = parseReleaseVersion(release.tag_name);
      if (!version) continue;
      if (!newest || compareReleaseVersions(version, newest.version) > 0) {
        newest = { version, release };
      }
    }
    if (
      sequence !== updateCheckSequence ||
      !newest ||
      compareReleaseVersions(newest.version, current) <= 0
    )
      return;
    updateLink.href = message.releases_url;
    updateLink.title = newest.release.tag_name;
    updateLinkText.textContent = message.strings["update.available"] || "Update available";
    updateLink.hidden = false;
  } catch {
    // An offline update check is not an application error.
  }
}

function selectTab(key) {
  if (key === requestedTab) return;
  requestedTab = key;
  orca.postMessage({ type: "open", key });
}

function showRoute({ key, route_id: id }) {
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
  const root = tab.panel.attachShadow({ mode: "open" });
  root.append(element("calculator-" + key).content.cloneNode(true));
  const route = { id, key };
  routes.set(id, route);
  activeRoute = route;
  route.dispose = calculatorMounts[key](root, {
    onMessage(listener) {
      route.receive = listener;
    },
    postMessage(payload) {
      if (activeRoute === route) orca.postMessage({ type: "route_message", route_id: id, payload });
    },
    toggleDeveloperMode() {
      toggleCalibrators();
    },
  });
  if (calibratorsUnlocked) route.receive?.({ type: "developer_mode", enabled: true });
}

function addTab(item, message) {
  const { key } = item;
  const button = document.createElement("button");
  button.type = "button";
  button.id = "tab-" + key;
  button.textContent = item.in_development
    ? item.label + " · " + message.strings.development
    : item.label;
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

  tabs.set(key, { button, panel });
  choices.append(button);
  panels.append(panel);
}

function renderChoices(message) {
  activeRoute = undefined;
  requestedTab = undefined;
  lastChoices = message;
  calibratorsUnlocked = false;
  resetUpdateNotice();
  for (const route of routes.values()) route.dispose?.();
  routes.clear();
  tabs.clear();
  choices.replaceChildren();
  panels.replaceChildren();
  document.documentElement.lang = message.language;
  choices.setAttribute("aria-label", message.strings.title);

  const items = message.items.filter(
    ({ key, hidden }) => Object.hasOwn(calculatorMounts, key) && !hidden,
  );
  for (const item of items) addTab(item, message);
  if (items.length) selectTab(items[0].key);
  void checkForUpdate(message);
}

function revealHiddenCalibrators() {
  if (calibratorsUnlocked || !lastChoices) return;
  calibratorsUnlocked = true;
  for (const item of lastChoices.items) {
    if (!item.hidden || tabs.has(item.key) || !Object.hasOwn(calculatorMounts, item.key)) continue;
    addTab(item, lastChoices);
  }
  for (const route of routes.values()) route.receive?.({ type: "developer_mode", enabled: true });
}

function hideHiddenCalibrators() {
  if (!calibratorsUnlocked || !lastChoices) return;
  calibratorsUnlocked = false;
  for (const route of routes.values()) route.receive?.({ type: "developer_mode", enabled: false });
  for (const item of lastChoices.items) {
    if (!item.hidden) continue;
    const tab = tabs.get(item.key);
    if (!tab) continue;
    for (const [id, route] of [...routes.entries()]) {
      if (route.key !== item.key) continue;
      route.dispose?.();
      routes.delete(id);
    }
    tab.button.remove();
    tab.panel.remove();
    tabs.delete(item.key);
  }
  if (activeRoute && !tabs.has(activeRoute.key)) activeRoute = undefined;
  if (requestedTab && !tabs.has(requestedTab)) {
    requestedTab = undefined;
    const fallbackKey = tabs.keys().next().value;
    if (fallbackKey) selectTab(fallbackKey);
  }
}

function toggleCalibrators() {
  if (!lastChoices) return;
  if (calibratorsUnlocked) hideHiddenCalibrators();
  else revealHiddenCalibrators();
}

choices.addEventListener("keydown", (event) => {
  const buttons = [...tabs.values()].map((tab) => tab.button);
  const current = buttons.indexOf(event.target);
  if (current < 0) return;
  const offset = { ArrowLeft: -1, ArrowRight: 1 }[event.key];
  let next;
  if (offset) next = (current + offset + buttons.length) % buttons.length;
  else if (event.key === "Home") next = 0;
  else if (event.key === "End") next = buttons.length - 1;
  else return;
  event.preventDefault();
  buttons[next].focus();
  buttons[next].click();
});

orca.onMessage((message) => {
  if (message.type === "choices") {
    renderChoices(message);
  } else if (message.type === "route") {
    showRoute(message);
  } else if (message.type === "route_message") {
    routes.get(message.route_id)?.receive?.(message.payload);
  }
});
orca.postMessage({ type: "ready", locale: navigator.language });
