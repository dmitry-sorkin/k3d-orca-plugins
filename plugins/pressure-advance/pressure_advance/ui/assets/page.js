function mountPage(root, orcaBridge) {
  "use strict";
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const element = (id) => root.getElementById(id);
  const fieldErrors = new Map();
  const editors = new Map();
  const { animateStep, openStepExclusive, cancelPendingStep, showProfileError } =
    createWizardSteps(root);
  let buildStampClicks = 0;
  const developerFieldKeys = new Set([
    "segment_height_mm",
    "tower_width_mm",
    "slow_line_length_mm",
    "perimeter_count",
  ]);
  let developerMode = false;
  const overrides = Object.create(null);
  let state;
  let pending;
  let lastRequest;
  let reviewedPlan;
  let settingsWarnings = [];
  let checks = { plate: null, pipeline: null };
  let prepared = false;
  let waitingForModel = false;
  let settingsPreviewTimer;
  let settingsPreviewDirty = false;
  let settingsErrors = [];
  let checkingFilaments = false;
  let filamentCheckPending = false;
  let requestWatchdog;
  /* A state message arrives before the result and clears `pending`, so the
     requested action is kept separately until its own reply lands. */

  function text(key, values = {}) {
    return (state?.catalog[key] || key).replace(
      /\{(\w+)\}/g,
      (token, name) => values[name] ?? token,
    );
  }

  function add(parent, tag, value, cssClass) {
    const child = document.createElement(tag);
    if (value != null) child.textContent = value;
    if (cssClass) child.className = cssClass;
    parent.append(child);
    return child;
  }

  const UNIT_KEYS = {
    mm: "unit.mm",
    "mm/s": "unit.mm_s",
    "mm/s²": "unit.mm_s2",
    "mm³/s": "unit.mm3_s",
    s: "unit.s",
    "°C": "unit.celsius",
    "%": "unit.percent",
  };
  function unitText(unit) {
    if (!unit) return "";
    return UNIT_KEYS[unit] ? text(UNIT_KEYS[unit]) : unit;
  }

  const SVG_NS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs = {}, parent) {
    const child = document.createElementNS(SVG_NS, tag);
    for (const [name, attr] of Object.entries(attrs)) child.setAttribute(name, String(attr));
    if (parent) parent.append(child);
    return child;
  }

  // --- step badges ---------------------------------------------------------

  function stepState(step) {
    const details = element(`step-${step}`);
    return details ? details.querySelector(".step-state") : null;
  }

  function setStepBadge(step, mode) {
    const badge = stepState(step);
    if (!badge) return;
    badge.dataset.state = mode;
    badge.setAttribute("aria-label", text(`wizard.state.${mode}`));
  }

  function setStep(step, mode) {
    setStepBadge(step, mode);
    if (mode === "error") void openStepExclusive(element(`step-${step}`));
    if (mode === "ok") void animateStep(element(`step-${step}`), false);
  }

  function openStep(step) {
    return openStepExclusive(element(`step-${step}`));
  }

  // --- form fields ---------------------------------------------------------

  function syncField(field) {
    const editor = editors.get(field.key);
    if (!editor) return;
    const own = overrides[field.key];
    const inherited = state?.values?.[field.key];
    let value = own !== undefined ? own : inherited ? inherited[0] : field.default;
    if (field.key === "goal" && !field.choices.includes(value)) value = field.default;
    if (field.kind === "boolean") editor.input.checked = value === true;
    else editor.input.value = value ?? "";
    const error = fieldErrors.get(field.key);
    editor.error.textContent = error || "";
  }

  function createField(parent, field, showHelp = true) {
    const isToggle = field.kind === "boolean";
    const row = document.createElement("tr");
    row.className = "param";
    parent.append(row);
    const nameCell = document.createElement("th");
    nameCell.scope = "row";
    nameCell.className = "param-name";
    row.append(nameCell);
    const label = add(nameCell, "label", text(`field.${field.key}`));
    label.htmlFor = field.key;
    const help = showHelp ? add(nameCell, "small", text(`help.${field.key}`), "help") : null;
    const error = add(nameCell, "small", "", "field-error");
    const inputCell = document.createElement("td");
    inputCell.className = "param-input";
    row.append(inputCell);
    const unitCell = document.createElement("td");
    unitCell.className = "param-unit";
    unitCell.textContent = unitText(field.unit);
    row.append(unitCell);
    const input = add(inputCell, field.kind === "choice" ? "select" : "input");
    input.id = field.key;
    input.dataset.kind = field.kind;
    if (isToggle) {
      input.type = "checkbox";
      const control = document.createElement("div");
      control.className = "toggle-control";
      control.append(input);
      inputCell.append(control);
    }
    if (field.kind === "choice") {
      const choices =
        field.key === "goal"
          ? field.choices.map((key) => [key, text(`choice.${field.key}.${key}`)])
          : [
              ["", text("source.missing")],
              ...field.choices.map((key) => [key, text(`choice.${field.key}.${key}`)]),
            ];
      for (const [key, labelText] of choices) {
        const option = add(input, "option", labelText);
        option.value = key;
      }
    }
    if (help) {
      input.setAttribute("aria-describedby", help.id || ((help.id = `${field.key}-help`), help.id));
    }
    bindFieldInput(field, input, error, row);
  }

  function bindFieldInput(field, input, error, row) {
    editors.set(field.key, { input, error, row, field });
    syncField(field);
    input.addEventListener("input", () => {
      clearReview();
      overrides[field.key] = field.kind === "boolean" ? input.checked : input.value;
      fieldErrors.delete(field.key);
      syncField(field);
      applyFieldVisibility();
      setStep("settings", "idle");
      clearSettingsErrors();
      settingsPreviewDirty = true;
      scheduleSettingsPreview();
    });
  }

  function createRangeRow(parent, firstField, secondField, options) {
    const row = document.createElement("tr");
    row.className = "param";
    parent.append(row);
    const nameCell = document.createElement("th");
    nameCell.scope = "row";
    nameCell.className = "param-name";
    row.append(nameCell);
    const label = add(nameCell, "label", text(options.title));
    label.htmlFor = firstField.key;
    const help = add(nameCell, "small", text(options.help), "help");
    help.id = options.helpId;
    const inputCell = document.createElement("td");
    inputCell.className = "param-input pa-range-inputs";
    row.append(inputCell);
    const controls = add(inputCell, "div", undefined, "pa-range-controls");
    const unitCell = document.createElement("td");
    unitCell.className = "param-unit";
    unitCell.textContent = unitText(options.unit);
    row.append(unitCell);
    for (const [field, labelKey] of [
      [firstField, options.firstLabel],
      [secondField, options.secondLabel],
    ]) {
      const control = add(controls, "div", undefined, "pa-range-control");
      const sublabel = add(control, "label", text(labelKey));
      sublabel.htmlFor = field.key;
      const input = add(control, "input");
      input.id = field.key;
      input.dataset.kind = field.kind;
      const error = add(control, "small", "", "field-error");
      input.setAttribute("aria-describedby", help.id);
      bindFieldInput(field, input, error, row);
    }
  }

  const RANGE_PAIRS = new Map([
    [
      "pa_start",
      { second: "pa_end", title: "field.pa_range", help: "help.pa_range", helpId: "pa-range-help" },
    ],
    [
      "slow_speed_mm_s",
      {
        second: "fast_speed_mm_s",
        title: "field.speed_range",
        help: "help.speed_range",
        helpId: "speed-range-help",
      },
    ],
    [
      "smooth_start_s",
      {
        second: "smooth_end_s",
        title: "field.smooth_range",
        help: "help.goal_range",
        helpId: "smooth-range-help",
      },
    ],
    [
      "acceleration_start_mm_s2",
      {
        second: "acceleration_end_mm_s2",
        title: "field.acceleration_range",
        help: "help.goal_range",
        helpId: "acceleration-range-help",
      },
    ],
    [
      "flow_start_mm3_s",
      {
        second: "flow_end_mm3_s",
        title: "field.flow_range",
        help: "help.goal_range",
        helpId: "flow-range-help",
      },
    ],
  ]);
  const RANGE_SECOND_FIELDS = new Set([...RANGE_PAIRS.values()].map((item) => item.second));

  function fieldValue(key) {
    if (overrides[key] !== undefined) return overrides[key];
    const inherited = state?.values?.[key];
    if (inherited) return inherited[0];
    return state?.fields?.find((field) => field.key === key)?.default;
  }

  function fieldVisible(field) {
    if (!field.when || !field.when.length) return true;
    return field.when.every(([key, allowed]) => {
      const value = fieldValue(key);
      return Array.isArray(allowed) ? allowed.includes(value) : allowed === value;
    });
  }

  function updateGoalAvailability() {
    const goal = element("goal");
    if (!goal) return;
    const klipper = fieldValue("firmware") === "klipper";
    const smoothOption = [...goal.options].find((option) => option.value === "smooth_time");
    if (smoothOption) smoothOption.disabled = !klipper;
    if (!klipper && goal.value === "smooth_time") {
      goal.value = "none";
      overrides.goal = "none";
    }
  }

  function applyFieldVisibility() {
    updateGoalAvailability();
    const klipper = fieldValue("firmware") === "klipper";
    for (const editor of editors.values()) {
      const inactive =
        editor.field.key === "smooth_time_s" && (!klipper || fieldValue("goal") === "smooth_time");
      if (editor.input) editor.input.disabled = inactive;
      if (editor.row) {
        editor.row.hidden = !fieldVisible(editor.field);
        editor.row.classList.toggle("is-disabled", inactive);
      }
    }
  }

  function renderFields() {
    const test = element("test-fields");
    const testBody = test.tBodies[0] || test.createTBody();
    testBody.replaceChildren();
    editors.clear();
    for (const field of state.fields) {
      const developerField = developerFieldKeys.has(field.key);
      if (field.group !== "test" && !(developerMode && developerField)) continue;
      const config = RANGE_PAIRS.get(field.key);
      const secondField =
        config && state.fields.find((candidate) => candidate.key === config.second);
      if (config && secondField) {
        createRangeRow(testBody, field, secondField, {
          ...config,
          firstLabel: field.key === "slow_speed_mm_s" ? "speed_range.slow" : "pa_range.start",
          secondLabel: field.key === "slow_speed_mm_s" ? "speed_range.fast" : "pa_range.end",
          unit: field.unit,
        });
        continue;
      }
      if (RANGE_SECOND_FIELDS.has(field.key)) continue;
      createField(testBody, field, !developerField);
    }
    applyFieldVisibility();
  }

  // --- state ---------------------------------------------------------------

  function renderState(next) {
    state = next;
    element("tool-error").hidden = true;
    root.host.lang = next.locale;
    const buildStamp = element("build-stamp");
    if (buildStamp) buildStamp.textContent = next.build ? `build-${next.build}` : "";
    for (const node of root.querySelectorAll("[data-message]"))
      node.textContent = text(node.dataset.message);
    const methodology = element("methodology");
    if (next.methodology_url) methodology.href = next.methodology_url;
    methodology.hidden = !next.methodology_url;
    element("profile").textContent = next.profile.filter(Boolean).join(" · ");
    const missingProfile = text("view.filament_missing");
    element("profile-printer").textContent = next.profile?.[0] || missingProfile;
    element("profile-filament").textContent = next.filament_name || missingProfile;
    element("profile-process").textContent = next.profile?.[1] || missingProfile;
    // Bambu post-processes in the editor before the native Preview is shown.
    const nativePreview = fieldValue("firmware") === "bambu";
    element("auto-preview").closest("label").hidden = nativePreview;
    element("auto-preview-hint").hidden = nativePreview;
    renderFilamentChoice(next);
    renderFields();
    renderSettingsNotices();
    renderLanguage(next);
    if (pending) return;
    for (const step of ["tool", "settings", "generate"]) {
      if (stepState(step).dataset.state === "error") continue;
      setStep(step, stepState(step).dataset.state || "idle");
    }
  }

  function renderFilamentChoice(next) {
    const choice = element("filament-choice");
    const names = next.filament_names ?? [];
    const count = next.filament_count ?? (names.length || 1);
    choice.hidden = count < 2;
    if (choice.hidden) return;
    const select = element("filament-select");
    select.replaceChildren();
    for (let index = 0; index < count; index += 1) {
      const tool = (next.filament_tools ?? [])[index] ?? index;
      const option = add(select, "option", `T${tool} - ${names[index] || text("filament")}`);
      option.value = String(index);
    }
    select.value = String(next.filament_index ?? 0);
  }

  function renderLanguage(next) {
    const select = element("language");
    select.replaceChildren();
    for (const [key, label] of [
      ["auto", text(next.auto_language_label)],
      ...next.languages.map((key) => [key, key]),
    ]) {
      const option = add(select, "option", label);
      option.value = key;
    }
    select.value = next.language;
    renderLanguageFlag(next.locale);
  }

  function renderLanguageFlag(locale) {
    const host = element("language-flag");
    if (!host) return;
    host.replaceChildren();
    const language = String(locale || "en")
      .toLowerCase()
      .split(/[-_]/)[0];
    if (language === "ru") {
      const svg = svgEl(
        "svg",
        { viewBox: "0 0 3 2", "aria-hidden": "true", focusable: "false" },
        host,
      );
      svgEl("rect", { width: 3, height: 2, fill: "#fff" }, svg);
      svgEl("rect", { y: 2 / 3, width: 3, height: 2 / 3, fill: "#0039a6" }, svg);
      svgEl("rect", { y: 4 / 3, width: 3, height: 2 / 3, fill: "#d52b1e" }, svg);
      return;
    }
    if (language === "en") {
      const svg = svgEl(
        "svg",
        { viewBox: "0 0 60 30", "aria-hidden": "true", focusable: "false" },
        host,
      );
      svgEl("rect", { width: 60, height: 30, fill: "#012169" }, svg);
      svgEl(
        "path",
        { d: "M0 0l60 30M60 0L0 30", fill: "none", stroke: "#fff", "stroke-width": 6 },
        svg,
      );
      svgEl(
        "path",
        { d: "M0 0l60 30M60 0L0 30", fill: "none", stroke: "#C8102E", "stroke-width": 2 },
        svg,
      );
      svgEl(
        "path",
        { d: "M30 0v30M0 15h60", fill: "none", stroke: "#fff", "stroke-width": 10 },
        svg,
      );
      svgEl(
        "path",
        { d: "M30 0v30M0 15h60", fill: "none", stroke: "#C8102E", "stroke-width": 6 },
        svg,
      );
      return;
    }
    const globe = svgEl(
      "svg",
      { viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false" },
      host,
    );
    svgEl(
      "circle",
      { cx: 12, cy: 12, r: 10, fill: "none", stroke: "currentColor", "stroke-width": 1.7 },
      globe,
    );
    svgEl(
      "path",
      {
        d: "M2 12h20M12 2c4 4 4 16 0 20M12 2c-4 4-4 16 0 20",
        fill: "none",
        stroke: "currentColor",
        "stroke-width": 1.7,
      },
      globe,
    );
  }

  // --- requests ------------------------------------------------------------

  function payload(type, extra = {}) {
    const values = {};
    for (const [key, value] of Object.entries(overrides)) values[key] = value;
    return {
      type,
      webview_locale: navigator.language,
      base_revision: state?.settings_revision,
      overrides: values,
      ...extra,
    };
  }

  function request(type, extra = {}) {
    pending = type;
    lastRequest = type;
    filamentCheckPending = false;
    for (const button of root.querySelectorAll("button")) button.disabled = true;
    const busy = element("busy");
    if (busy) busy.textContent = text("working");
    orcaBridge.postMessage(payload(type, extra));
    clearTimeout(requestWatchdog);
    requestWatchdog = setTimeout(() => {
      if (pending !== type) return;
      pending = undefined;
      requestWatchdog = undefined;
      for (const button of root.querySelectorAll("button")) button.disabled = false;
      if (busy) busy.textContent = "";
      updateCheckFlags();
      syncSettingsNext();
      const message = text("error.request_timeout");
      if (type === "preview" || type === "inspect") {
        setSettingsErrors([message]);
        setStepBadge("settings", "error");
      } else {
        setStepBadge("generate", "error");
        element("status").textContent = message;
      }
    }, 15000);
  }

  function updateCheckFlags() {
    for (const key of ["plate", "pipeline"]) {
      const flag = element(`flag-${key}`);
      if (!flag) continue;
      const state = checks[key];
      flag.dataset.state = state === null ? "idle" : state ? "ok" : "error";
    }
    const preparedFlag = element("flag-prepared");
    if (preparedFlag) {
      preparedFlag.dataset.state = prepared ? "ok" : "idle";
      preparedFlag.title = text(
        prepared && fieldValue("firmware") === "bambu"
          ? "wizard.bambu.hint"
          : prepared
            ? "wizard.flag.prepared.ready"
            : "wizard.flag.prepared.idle",
      );
    }
    const generate = element("generate");
    if (generate) {
      generate.textContent = text(
        reviewedPlan ? "wizard.bambu.prepare_above_limit" : "wizard.generate",
      );
      generate.disabled = waitingForModel || !(checks.plate === true && checks.pipeline === true);
    }
    const reset = element("reset-preparation");
    if (reset) reset.disabled = !prepared && !waitingForModel;
  }

  function runChecks() {
    if (!state || pending) return;
    checks = { plate: null, pipeline: null };
    updateCheckFlags();
    setStepBadge("generate", "idle");
    request("check_plate");
  }

  function release() {
    clearTimeout(requestWatchdog);
    requestWatchdog = undefined;
    pending = undefined;
    const busy = element("busy");
    if (busy) busy.textContent = "";
    if (!state) return;
    for (const button of root.querySelectorAll("button")) button.disabled = false;
    updateCheckFlags();
    syncSettingsNext();
  }

  function renderSettingsNotices() {
    const host = element("settings-warnings");
    if (!host) return;
    host.replaceChildren();
    for (const message of settingsErrors) add(host, "p", message, "settings-warning is-error");
    for (const message of settingsWarnings) add(host, "p", message, "settings-warning");
    host.hidden = !settingsErrors.length && !settingsWarnings.length;
    syncSettingsNext();
  }

  function setSettingsErrors(messages) {
    settingsWarnings = [];
    settingsErrors = messages;
    renderSettingsNotices();
  }

  function clearSettingsErrors(warnings = []) {
    settingsWarnings = warnings;
    settingsErrors = [];
    renderSettingsNotices();
  }

  function clearSettingsErrorSlot() {
    const slot = element("settings-error");
    if (!slot) return;
    slot.textContent = "";
    slot.hidden = true;
  }

  function syncSettingsNext() {
    const next = element("settings-next");
    if (next) next.disabled = Boolean(pending) || settingsErrors.length > 0;
  }

  function scheduleSettingsPreview(delay = 400) {
    clearTimeout(settingsPreviewTimer);
    settingsPreviewTimer = setTimeout(runSettingsPreview, delay);
  }

  function runSettingsPreview() {
    settingsPreviewTimer = undefined;
    if (!settingsPreviewDirty || !state) return;
    if (pending) {
      settingsPreviewTimer = setTimeout(runSettingsPreview, 150);
      return;
    }
    settingsPreviewDirty = false;
    request("preview");
  }

  // --- tables --------------------------------------------------------------

  function renderTable(table, columns, rows) {
    table.replaceChildren();
    const head = add(add(table, "thead"), "tr");
    for (const column of columns) {
      const cell = add(head, "th", text(`result.${column}`));
      cell.scope = "col";
    }
    const body = add(table, "tbody");
    for (const values of rows) {
      const row = add(body, "tr");
      for (const value of values)
        add(row, "td", typeof value === "number" ? Number(value.toFixed(3)) : text(value));
    }
  }

  function clearReview() {
    reviewedPlan = undefined;
    settingsWarnings = [];
    element("results").hidden = true;
    updateCheckFlags();
  }

  function renderSamples(message) {
    renderTable(element("samples"), message.columns, message.rows);
    const notes = element("calibration-notes");
    notes.textContent = message.notes.join("\n");
    notes.hidden = !message.notes.length;
    const omitted = element("omitted");
    const warnings = [...message.warnings];
    if (message.omitted) warnings.unshift(text("result.omitted", { count: message.omitted }));
    omitted.textContent = warnings.join("\n");
    omitted.hidden = !warnings.length;
    element("results").hidden = false;
    // Only the next user click may accept this exact, visible plan.
    reviewedPlan = message.requires_confirmation ? message.plan_id : undefined;
    updateCheckFlags();
  }

  // --- messages ------------------------------------------------------------

  orcaBridge.onMessage((message) => {
    try {
      handleMessage(message);
    } catch (error) {
      orcaBridge.postMessage({ type: "js_error", detail: String((error && error.stack) || error) });
    }
  });

  function handleMessage(message) {
    if (message.type === "preview_preference") {
      autoPreview.checked = message.enabled === true;
      autoPreview.disabled = false;
      element("auto-preview-error").hidden = !message.failed;
      return;
    }
    if (message.type === "developer_mode") {
      developerMode = message.enabled === true;
      if (state) renderFields();
      return;
    }
    if (message.type === "state" || message.type === "shared_state") {
      const profileChanged = state && state.settings_revision !== message.settings_revision;
      if (profileChanged || state?.locale !== message.locale) clearReview();
      renderState(message);
      release();
      element("status").textContent = "";
      if (!message.values || !state) return;
      orcaBridge.postMessage({ type: "preparation_status" });
      // Profile changes can resolve a hidden field error without another edit.
      if (profileChanged && element("step-settings").open) {
        settingsPreviewDirty = true;
        scheduleSettingsPreview(0);
      }
      return;
    }
    if (message.type === "preparation") {
      prepared = Boolean(message.prepared);
      updateCheckFlags();
      return;
    }
    if (message.type === "wizard_check") {
      const step = message.step;
      const valid = step === "plate" || step === "pipeline";
      if (valid) checks[step] = Boolean(message.ok);
      release();
      if (!valid) return;
      updateCheckFlags();
      const flag = element(`flag-${step}`);
      if (flag) flag.title = [message.message, message.hint].filter(Boolean).join("\n");
      const hint = element(`${step}-hint`);
      hint.textContent = message.hint || "";
      hint.hidden = !message.hint;
      if (step === "plate") {
        if (!message.ok) setStepBadge("generate", "error");
        request("check_pipeline");
        return;
      }
      const ready = checks.plate === true && checks.pipeline === true;
      setStepBadge("generate", ready ? "ok" : "error");
      if (!ready) void openStep("generate");
      return;
    }
    if (message.type === "errors") {
      const action = lastRequest;
      release();
      if (!state) return showProfileError(message);
      const lines = message.items.map((item) => item.message);
      if (action === "refresh" || action === "select_filament") {
        element("status").textContent = "";
        setStep("tool", "error");
        element("tool-error").textContent = lines.join("\n");
        element("tool-error").hidden = false;
        renderFilamentChoice(state);
      } else if (action === "generate") {
        element("status").textContent = lines.join("\n");
        for (const item of message.items) {
          if (item.field && editors.has(item.field)) fieldErrors.set(item.field, item.message);
        }
        for (const field of state.fields) syncField(field);
        setStep("generate", "error");
      } else {
        element("status").textContent = "";
        fieldErrors.clear();
        for (const field of state.fields) syncField(field);
        setSettingsErrors(lines);
        clearSettingsErrorSlot();
        setStep("settings", "error");
      }
      return;
    }
    if (message.type === "samples") {
      const action = lastRequest;
      release();
      element("status").textContent = "";
      if (message.preview) {
        clearSettingsErrors(message.warnings);
        clearSettingsErrorSlot();
        fieldErrors.clear();
        for (const field of state.fields) syncField(field);
        setStepBadge("settings", "ok");
        return;
      }
      renderSamples(message);
      if (action === "generate") return;
      setStep("settings", "ok");
      void openStep("generate").then(runChecks);
      return;
    }
    if (message.type === "wizard_import" || message.type === "wizard_done") {
      waitingForModel = Boolean(message.waiting);
      prepared = message.type === "wizard_done";
      release();
      const hint = element("generate-message");
      hint.textContent = message.message;
      if (message.hint) {
        if (waitingForModel) add(hint, "code", message.hint);
        else hint.append("\n" + message.hint);
      }
      hint.hidden = false;
      setStepBadge("generate", prepared ? "ok" : waitingForModel ? "idle" : "error");
      element("status").textContent = "";
      return;
    }
    if (message.type === "status") {
      release();
      element("status").textContent = [message.message, message.detail].filter(Boolean).join("\n");
      return;
    }
    if (message.type === "settings_check" || message.type === "settings_event") {
      release();
      return;
    }
    if (message.type === "filament_count") {
      checkingFilaments = false;
      filamentCheckPending = false;
      if (state) {
        release();
        if (!message.ok) {
          setStep("tool", "error");
          element("tool-error").textContent = text("error.filaments");
          element("tool-error").hidden = false;
        }
      }
      return;
    }
  }

  function checkFilamentCount() {
    if (!state || checkingFilaments || filamentCheckPending || document.hidden || root.host.hidden)
      return;
    checkingFilaments = true;
    filamentCheckPending = true;
    orcaBridge.postMessage({ type: "filament_count" });
  }

  function activatePage(reloadPlateMap = false) {
    if (pending || document.hidden || root.host.hidden) return;
    request("refresh", reloadPlateMap ? { reload_plate_map: true } : {});
  }

  // --- actions -------------------------------------------------------------

  element("methodology").onclick = (event) => {
    event.preventDefault();
    orcaBridge.postMessage({ type: "open_methodology" });
  };
  for (const link of root.querySelectorAll("[data-support]")) {
    link.addEventListener(
      "click",
      (event) => {
        event.preventDefault();
        const menu = link.closest("details");
        if (menu) menu.open = false;
        orcaBridge.postMessage({ type: "open_support", site: link.dataset.support });
      },
      { signal },
    );
  }
  element("settings-defaults").onclick = () => {
    clearReview();
    for (const key of Object.keys(overrides)) delete overrides[key];
    fieldErrors.clear();
    setStep("settings", "idle");
    for (const field of state.fields) syncField(field);
    applyFieldVisibility();
    clearSettingsErrors();
    settingsPreviewDirty = true;
    scheduleSettingsPreview();
  };
  element("settings-next").onclick = () => {
    clearTimeout(settingsPreviewTimer);
    settingsPreviewTimer = undefined;
    settingsPreviewDirty = false;
    clearSettingsErrors();
    clearSettingsErrorSlot();
    request("inspect");
  };
  element("tool-next").onclick = () => {
    if (!state) return request("refresh");
    setStep("tool", "ok");
    openStep("settings");
  };
  element("tool-refresh").onclick = () => request("refresh", { reload_plate_map: true });
  element("filament-select").onchange = (event) => {
    request("select_filament", { filament: Number(event.target.value) });
  };
  element("check-again").onclick = runChecks;
  element("reset-preparation").onclick = () => {
    prepared = false;
    waitingForModel = false;
    updateCheckFlags();
    setStepBadge("generate", "idle");
    const message = element("generate-message");
    message.textContent = "";
    message.hidden = true;
    element("status").textContent = "";
    orcaBridge.postMessage(payload("reset_preparation"));
  };
  element("generate").onclick = () => {
    setStep("generate", "idle");
    request("generate", reviewedPlan ? { accepted_plan_id: reviewedPlan } : {});
  };
  element("language").onchange = (event) => request("language", { language: event.target.value });
  const preferences = root.querySelector(".preferences");
  root.addEventListener(
    "pointerdown",
    (event) => {
      if (!preferences.contains(event.target)) preferences.open = false;
    },
    { signal },
  );
  preferences.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape" && preferences.open) {
        preferences.open = false;
        preferences.querySelector("summary").focus();
      }
    },
    { signal },
  );
  const autoPreview = element("auto-preview");
  autoPreview.onchange = () => {
    autoPreview.disabled = true;
    orcaBridge.postMessage({ type: "preview_preference", enabled: autoPreview.checked });
  };
  for (const details of root.querySelectorAll("details.step")) {
    const summary = details.querySelector(":scope > summary");
    if (!summary) continue;
    summary.addEventListener("click", (event) => {
      event.preventDefault();
      cancelPendingStep();
      const isOpen = details.open && details.dataset.closing !== "1";
      if (isOpen) {
        void animateStep(details, false);
        return;
      }
      void openStepExclusive(details).then(() => {
        if (details.id === "step-generate") runChecks();
        if (details.id === "step-tool") checkFilamentCount();
      });
    });
  }
  const settingsDetails = element("step-settings");
  if (settingsDetails) {
    settingsDetails.addEventListener(
      "toggle",
      () => {
        if (!settingsDetails.open) return;
        settingsPreviewDirty = true;
        runSettingsPreview();
      },
      { signal },
    );
  }
  element("build-stamp").addEventListener(
    "click",
    () => {
      if (typeof orcaBridge.toggleDeveloperMode !== "function") return;
      buildStampClicks += 1;
      if (buildStampClicks >= 5) {
        buildStampClicks = 0;
        orcaBridge.toggleDeveloperMode();
      }
    },
    { signal },
  );
  window.addEventListener("focus", () => activatePage(true), { signal });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (!document.hidden) activatePage(true);
    },
    { signal },
  );
  root.host.addEventListener("calculator-activated", () => activatePage(true), { signal });
  root.host.addEventListener("calculator-activated", checkFilamentCount, { signal });
  root.host.addEventListener("pointerenter", () => state && activatePage(), { signal });
  root.host.addEventListener("pointerenter", checkFilamentCount, { signal });

  request("refresh");
  orcaBridge.postMessage({ type: "preview_preference" });
  return () => {
    clearTimeout(settingsPreviewTimer);
    lifetime.abort();
  };
}
