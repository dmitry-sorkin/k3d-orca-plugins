function mountPage(root, orcaBridge) {
  "use strict";
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const element = (id) => root.getElementById(id);
  const fieldErrors = new Map();
  const editors = new Map();
  const { animateStep, openStepExclusive, cancelPendingStep, showProfileError } =
    createWizardSteps(root);
  const overrides = Object.create(null);
  let state;
  let pending;
  let lastRequest;
  let settingsPreviewTimer;
  let settingsPreviewDirty = false;
  let settingsWarningSpecs = [];
  let settingsErrors = [];
  let checkingFilaments = false;
  let filamentCheckPending = false;
  let buildStampClicks = 0;
  let autoAccepted = false;
  let prepared = false;
  let analysisLength;
  let analysisSignature = "";
  let analysisSourceRows = [];
  let analysisStates = [];
  let analysisMor = Infinity;
  let pendingAnalysisSave = null;
  let pendingAnalysisImage = null;
  const bandRank = { green: 0, blue: 1, yellow: 2, red: 3 };
  const CROSS_SECTION_LIMIT = 0.64;
  let chartMin = 88;
  let chartMax = 102;
  const checks = { plate: null, pipeline: null };
  let checkSeq = 0;
  let chainToken = null;
  /* Цепочка проверок перед генерацией: null, "plate" или "pipeline". */
  let chain = null;
  /* Подтверждение частичного плана отправляется не более одного раза за нажатие. */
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

  const SVG_NS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs = {}, parent, value = null) {
    const child = document.createElementNS(SVG_NS, tag);
    for (const [name, attr] of Object.entries(attrs)) child.setAttribute(name, String(attr));
    if (value != null) child.textContent = value;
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
    void openStepExclusive(element(`step-${step}`));
    if (step === "done") setTimeout(renderAnalysisChart, 0);
  }

  // --- form fields ---------------------------------------------------------

  function syncField(field) {
    const editor = editors.get(field.key);
    if (!editor) return;
    const own = overrides[field.key];
    const inherited = state?.values?.[field.key];
    const value = own !== undefined ? own : inherited ? inherited[0] : field.default;
    if (field.kind === "boolean") editor.input.checked = value === true;
    else editor.input.value = value ?? "";
    const error = fieldErrors.get(field.key);
    editor.error.textContent = error || "";
  }

  function createField(parent, field) {
    const row = document.createElement("tr");
    row.className = "param";
    parent.append(row);

    const nameCell = document.createElement("th");
    nameCell.scope = "row";
    nameCell.className = "param-name";
    row.append(nameCell);

    const label = add(nameCell, "label", text(`field.${field.key}`));
    label.htmlFor = field.key;
    const help = add(nameCell, "small", text(`help.${field.key}`), "help");
    const error = add(nameCell, "small", "", "field-error");

    const inputCell = document.createElement("td");
    inputCell.className = "param-input";
    row.append(inputCell);

    const unitCell = document.createElement("td");
    unitCell.className = "param-unit";
    unitCell.textContent = field.unit || "";
    row.append(unitCell);

    const input = add(inputCell, field.kind === "choice" ? "select" : "input");
    input.id = field.key;
    input.dataset.kind = field.kind;
    if (field.kind === "boolean") {
      input.type = "checkbox";
      const control = document.createElement("div");
      control.className = "toggle-control";
      control.append(input);
      inputCell.append(control);
    }
    if (field.kind === "choice") {
      const choices = [
        ["", text("source.missing")],
        ...field.choices.map((key) => [key, text(`choice.${field.key}.${key}`)]),
      ];
      for (const [key, labelText] of choices) {
        const option = add(input, "option", labelText);
        option.value = key;
      }
    }
    input.setAttribute("aria-describedby", help.id || ((help.id = `${field.key}-help`), help.id));
    editors.set(field.key, { input, error });
    syncField(field);

    input.addEventListener("input", () => {
      overrides[field.key] = field.kind === "boolean" ? input.checked : input.value;
      fieldErrors.delete(field.key);
      syncField(field);
      setStep("settings", "idle");
      clearSettingsWarnings();
      settingsPreviewDirty = true;
      scheduleSettingsPreview();
    });
  }

  function renderFields() {
    const test = element("test-fields").querySelector("tbody");
    test.replaceChildren();
    editors.clear();
    // Only the test parameters are editable: the rest come from the print
    // profile, so no other group is rendered here.
    for (const field of state.fields) {
      if (field.group !== "test") continue;
      createField(test, field);
    }
  }

  // --- state ---------------------------------------------------------------

  function renderState(next) {
    state = next;
    element("tool-error").hidden = true;
    root.host.lang = next.locale;
    const buildStamp = element("build-stamp");
    if (buildStamp) buildStamp.textContent = next.build ? `build-${next.build}` : "";
    const scaleIcon = element("analysis-chart-scale-icon");
    if (scaleIcon) {
      const label = text("analysis.chart.scale");
      scaleIcon.title = label;
      scaleIcon.setAttribute("aria-label", label);
    }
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
    renderFilamentChoice(next);
    renderFields();
    renderSettingsNotices();
    renderLanguage(next);
    updatePreparationUi();
    const rawLength = next.values?.filament_per_sample_mm;
    let resolvedLength = Array.isArray(rawLength) ? rawLength[0] : rawLength;
    if (resolvedLength == null) {
      resolvedLength = next.fields?.find(
        (field) => field.key === "filament_per_sample_mm",
      )?.default;
    }
    if (
      (analysisLength == null || analysisLength === "") &&
      resolvedLength != null &&
      resolvedLength !== ""
    ) {
      analysisLength = resolvedLength;
    }
    updateAnalysisReferenceLabel();
    ensureAnalysisRows();
    if (pending) return;
    for (const step of ["tool", "settings", "generate", "print", "done"]) {
      const details = element(`step-${step}`);
      const badge = stepState(step);
      if (!details || !badge) continue;
      if (badge.dataset.state === "error") continue;
      setStep(step, badge.dataset.state || "idle");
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
    const summary = element("language-summary");
    if (summary) {
      const label = text("view.preferences");
      summary.setAttribute("aria-label", label);
      summary.title = label;
    }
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
    element("status").textContent = text("working");
    orcaBridge.postMessage(payload(type, extra));
  }

  function release() {
    pending = undefined;
    if (!state) return;
    for (const button of root.querySelectorAll("button")) button.disabled = false;
    updatePreparationUi();
    syncAnalysisRowActions();
    syncSettingsNext();
  }

  function updatePreparationUi() {
    if (!element("flag-prepared")) return;
    const preparedFlag = element("flag-prepared");
    preparedFlag.dataset.state = prepared ? "ok" : "idle";
    preparedFlag.title = text(
      prepared ? "wizard.flag.prepared.ready" : "wizard.flag.prepared.idle",
    );
    for (const [key, id, tooltipKey] of [
      ["plate", "flag-plate", "wizard.flag.plate.tooltip"],
      ["pipeline", "flag-pipeline", "wizard.flag.pipeline.tooltip"],
    ]) {
      const flag = element(id);
      flag.dataset.state = checks[key] === null ? "idle" : checks[key] ? "ok" : "error";
      flag.title = text(tooltipKey);
    }
    const ready = checks.plate === true && checks.pipeline === true;
    const note = element("preparation-note");
    note.textContent = text(ready ? "wizard.note.ready" : "wizard.note.blocked");
    note.dataset.state = ready ? "ok" : "blocked";
    const generate = element("generate");
    if (generate) generate.disabled = !ready;
    const reset = element("reset-preparation");
    if (reset) reset.disabled = !prepared;
  }

  function setPrepared(value) {
    prepared = Boolean(value);
    if (!prepared && state) setStep("generate", "idle");
    updatePreparationUi();
  }

  function setCheck(step, ok, ownOnly = false) {
    if (!(step in checks)) return;
    checks[step] = Boolean(ok);
    if (!ok && !(step === "plate" && ownOnly)) disarmOnError();
    updatePreparationUi();
  }

  function disarmOnError() {
    if (!prepared) return;
    prepared = false;
    updatePreparationUi();
    orcaBridge.postMessage(payload("reset_preparation"));
  }

  function resetPreparation() {
    prepared = false;
    if (state) setStep("generate", "idle");
    updatePreparationUi();
    orcaBridge.postMessage(payload("reset_preparation"));
  }

  function runChecks() {
    if (!state || pending || chain) return;
    orcaBridge.postMessage(payload("check_plate"));
    orcaBridge.postMessage(payload("check_pipeline"));
  }

  function refreshPreparation() {
    if (!state) return;
    orcaBridge.postMessage({ type: "preparation_status" });
    runChecks();
  }

  function refreshProfile(reloadPlateMap = false) {
    if (pending || chain || document.hidden || root.host.hidden) return;
    request("refresh", reloadPlateMap ? { reload_plate_map: true } : {});
  }

  function activatePage(reloadPlateMap = false) {
    refreshPreparation();
    refreshProfile(reloadPlateMap);
  }

  function checkFilamentCount() {
    if (!state || checkingFilaments || filamentCheckPending || document.hidden || root.host.hidden)
      return;
    checkingFilaments = true;
    filamentCheckPending = true;
    orcaBridge.postMessage({ type: "filament_count" });
  }

  function scheduleSettingsPreview(delay = 400) {
    clearTimeout(settingsPreviewTimer);
    settingsPreviewTimer = setTimeout(runSettingsPreview, delay);
  }

  function runSettingsPreview() {
    settingsPreviewTimer = undefined;
    if (!settingsPreviewDirty || !state || chain) return;
    if (pending) {
      settingsPreviewTimer = setTimeout(runSettingsPreview, 150);
      return;
    }
    settingsPreviewDirty = false;
    request("preview");
  }

  // --- tables --------------------------------------------------------------

  function renderTable(table, columns, rows, options = {}) {
    table.replaceChildren();
    const head = add(add(table, "thead"), "tr");
    for (const column of columns) {
      const cell = add(head, "th", text(`result.${column}`));
      cell.scope = "col";
    }
    const body = add(table, "tbody");
    const sectionIndex = columns.indexOf("cross_section");
    const flowIndex = columns.indexOf("flow");
    const limit = CROSS_SECTION_LIMIT;
    const omitted = Number(options.omitted || 0);
    const firstOmitted = omitted > 0 ? rows.length - omitted : rows.length;
    let fallbackStep = 1;
    if (omitted > 0 && flowIndex >= 0 && rows.length) {
      let low = Infinity,
        high = -Infinity;
      for (const rowValues of rows) {
        const flow = Number(rowValues[flowIndex]);
        low = Math.min(low, flow);
        high = Math.max(high, flow);
      }
      fallbackStep = Math.max(1, Math.ceil(high - low));
    }
    const omittedStep = options.requiredStep ?? fallbackStep;
    // The speed is one common value for the whole table: all samples must fit
    // under the Klipper cross-section limit at once.
    let sectionSpeed = 10;
    if (sectionIndex >= 0 && flowIndex >= 0) {
      let peakFlow = 0;
      for (const rowValues of rows) {
        const flow = Number(rowValues[flowIndex]);
        if (Number.isFinite(flow)) peakFlow = Math.max(peakFlow, flow);
      }
      sectionSpeed = Math.ceil(peakFlow / limit / 10 - 1e-9) * 10;
    }
    for (let rowIndex = 0; rowIndex < rows.length; rowIndex += 1) {
      const values = rows[rowIndex];
      const omittedRow = rowIndex >= firstOmitted;
      const row = add(body, "tr");
      let omittedTip = "";
      if (omittedRow) {
        row.classList.add("omitted-row");
        omittedTip = text("result.omitted_row_tooltip", { step: omittedStep });
        row.title = omittedTip;
      }
      values.forEach((value, index) => {
        const cell = add(
          row,
          "td",
          typeof value === "number" ? Number(value.toFixed(3)) : text(value),
        );
        if (omittedRow) {
          cell.title = omittedTip;
          return;
        }
        if (index === sectionIndex && typeof value === "number" && value > limit) {
          cell.classList.add("cross-section-warning");
          cell.title = text("result.cross_section_tooltip", { speed: sectionSpeed });
        }
      });
    }
  }

  function settingsWarnings(message) {
    const columns = message.columns || [];
    const rows = message.rows || [];
    const sectionIndex = columns.indexOf("cross_section");
    const flowIndex = columns.indexOf("flow");
    let peakFlow = 0;
    let maxSection = 0;
    for (const values of rows) {
      if (flowIndex >= 0) {
        const flow = Number(values[flowIndex]);
        if (Number.isFinite(flow)) peakFlow = Math.max(peakFlow, flow);
      }
      if (sectionIndex >= 0) {
        const section = Number(values[sectionIndex]);
        if (Number.isFinite(section)) maxSection = Math.max(maxSection, section);
      }
    }
    const warnings = [];
    if (maxSection > CROSS_SECTION_LIMIT) {
      const speed = Math.ceil(peakFlow / CROSS_SECTION_LIMIT / 10 - 1e-9) * 10;
      warnings.push({ key: "result.cross_section_tooltip", values: { speed } });
    }
    if (Number(message.omitted) > 0) {
      let fallbackStep = 1;
      if (rows.length && flowIndex >= 0) {
        let low = Infinity,
          high = -Infinity;
        for (const values of rows) {
          const flow = Number(values[flowIndex]);
          if (Number.isFinite(flow)) {
            low = Math.min(low, flow);
            high = Math.max(high, flow);
          }
        }
        if (Number.isFinite(low) && Number.isFinite(high)) {
          fallbackStep = Math.max(1, Math.ceil(high - low));
        }
      }
      warnings.push({
        key: "wizard.settings.fit_warning",
        values: { step: message.required_step ?? fallbackStep },
      });
    }
    return warnings;
  }

  function renderSettingsNotices() {
    const host = element("settings-warnings");
    if (!host) return;
    host.replaceChildren();
    for (const warning of settingsWarningSpecs) {
      add(host, "p", text(warning.key, warning.values), "settings-warning");
    }
    for (const message of settingsErrors) add(host, "p", message, "settings-warning is-error");
    host.hidden = !settingsWarningSpecs.length && !settingsErrors.length;
    syncSettingsNext();
  }

  function renderSettingsWarnings(warnings) {
    settingsWarningSpecs = warnings;
    renderSettingsNotices();
  }

  function clearSettingsWarnings() {
    settingsWarningSpecs = [];
    renderSettingsNotices();
  }

  function setSettingsErrors(messages) {
    settingsErrors = messages;
    renderSettingsNotices();
  }

  function clearSettingsErrors() {
    settingsErrors = [];
    renderSettingsNotices();
  }

  function syncSettingsNext() {
    const next = element("settings-next");
    if (next) next.disabled = Boolean(pending) || settingsErrors.length > 0;
  }

  function clearSettingsErrorSlot() {
    const slot = element("settings-error");
    if (!slot) return;
    slot.textContent = "";
    slot.hidden = true;
  }

  function readNumber(value) {
    const raw = String(value ?? "")
      .trim()
      .replace(",", ".");
    return raw === "" ? NaN : Number(raw);
  }

  function readSampleMass(input) {
    const raw = String(input?.value ?? "").trim();
    return raw === "" ? 0 : readNumber(raw);
  }

  function formatCellNumber(value) {
    if (typeof value === "number") return String(Number(value.toFixed(3)));
    return value == null ? "" : String(value);
  }

  function formatTick(value) {
    return Number(value.toFixed(3)).toString();
  }

  function renderAnalysisChart() {
    const svg = element("analysis-chart");
    if (!svg) return;
    svg.replaceChildren();
    const yMin = chartMin;
    const yMax = chartMax;
    if (!(yMax > yMin)) return;

    const points = [];
    for (let index = 0; index < analysisStates.length; index += 1) {
      const state = analysisStates[index];
      if (
        !state ||
        !state.category ||
        !Number.isFinite(state.relative) ||
        !Number.isFinite(state.flow)
      )
        continue;
      points.push({ index, flow: state.flow, relative: state.relative, category: state.category });
    }
    points.sort((a, b) => a.flow - b.flow);
    const xMin = 0;
    const measuredMax = points.length ? Math.max(...points.map((point) => point.flow)) : 20;
    const xMax = measuredMax > 0 ? measuredMax : 20;

    // Keep one SVG user unit equal to one CSS pixel. With a fixed 640-unit
    // viewBox the whole drawing (including text) was scaled up on wide pages,
    // which is why the chart labels looked larger than the page text.
    const measured = svg.getBoundingClientRect().width;
    const width = measured >= 280 ? measured : 640;
    const height = 364,
      left = 64,
      right = 20,
      top = 28,
      bottom = 48;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    const plotWidth = width - left - right;
    const plotHeight = height - top - bottom;
    const xPos = (flow) => left + ((flow - xMin) / (xMax - xMin)) * plotWidth;
    const yPos = (value) => top + ((yMax - value) / (yMax - yMin)) * plotHeight;

    const defs = svgEl("defs", {}, svg);
    const clip = svgEl("clipPath", { id: "analysis-chart-area" }, defs);
    svgEl("rect", { x: left, y: top, width: plotWidth, height: plotHeight }, clip);

    const firstY = Math.ceil(yMin / 5 - 1e-9) * 5;
    for (let value = firstY; value <= yMax + 1e-9; value += 5) {
      const y = yPos(value);
      svgEl("line", { class: "chart-grid", x1: left, y1: y, x2: width - right, y2: y }, svg);
      svgEl(
        "text",
        { class: "chart-tick", x: left - 8, y: y + 4, "text-anchor": "end" },
        svg,
        formatTick(value),
      );
    }
    if (yMin <= 100 && 100 <= yMax) {
      const y = yPos(100);
      svgEl("line", { class: "chart-reference", x1: left, y1: y, x2: width - right, y2: y }, svg);
    }
    for (let value = 0; value <= xMax + 1e-9; value += 5) {
      const x = xPos(value);
      svgEl("line", { class: "chart-grid", x1: x, y1: top, x2: x, y2: top + plotHeight }, svg);
      svgEl(
        "text",
        { class: "chart-tick", x, y: top + plotHeight + 20, "text-anchor": "middle" },
        svg,
        formatTick(value),
      );
    }
    svgEl("line", { class: "chart-axis", x1: left, y1: top, x2: left, y2: top + plotHeight }, svg);
    svgEl(
      "line",
      {
        class: "chart-axis",
        x1: left,
        y1: top + plotHeight,
        x2: width - right,
        y2: top + plotHeight,
      },
      svg,
    );
    svgEl(
      "text",
      {
        class: "chart-axis-label",
        x: left + plotWidth / 2,
        y: height - 8,
        "text-anchor": "middle",
      },
      svg,
      text("analysis.chart.x_axis"),
    );
    svgEl(
      "text",
      {
        class: "chart-axis-label",
        x: 16,
        y: top + plotHeight / 2,
        "text-anchor": "middle",
        transform: `rotate(-90 16 ${top + plotHeight / 2})`,
      },
      svg,
      text("analysis.chart.y_axis"),
    );

    if (!points.length) return;
    const series = svgEl("g", { "clip-path": "url(#analysis-chart-area)" }, svg);
    const drawLine = (fromFlow, fromRelative, toFlow, toRelative, category, extraClass = "") => {
      const classes = ["chart-line"];
      if (extraClass) classes.push(extraClass);
      if (category) classes.push(`chart-line-${category}`);
      svgEl(
        "line",
        {
          class: classes.join(" "),
          x1: xPos(fromFlow).toFixed(2),
          y1: yPos(fromRelative).toFixed(2),
          x2: xPos(toFlow).toFixed(2),
          y2: yPos(toRelative).toFixed(2),
        },
        series,
      );
    };
    if (yMin <= 100 && 100 <= yMax) {
      const firstPoint = points[0];
      const start = { flow: 0, relative: 100 };
      const span = firstPoint.flow - start.flow;
      const cuts = [start];
      if (Number.isFinite(analysisMor) && analysisMor > 0 && span > 0) {
        for (const share of [0.5, 0.9, 1]) {
          const boundary = analysisMor * share;
          if (boundary > start.flow + 1e-9 && boundary < firstPoint.flow - 1e-9) {
            const fraction = (boundary - start.flow) / span;
            cuts.push({
              flow: boundary,
              relative: start.relative + (firstPoint.relative - start.relative) * fraction,
            });
          }
        }
      }
      cuts.push(firstPoint);
      for (let cut = 0; cut < cuts.length - 1; cut += 1) {
        const from = cuts[cut];
        const to = cuts[cut + 1];
        const category =
          Number.isFinite(analysisMor) && analysisMor > 0 && span > 0
            ? analysisCategory((from.flow + to.flow) / 2, analysisMor, true)
            : firstPoint.category;
        drawLine(
          from.flow,
          from.relative,
          to.flow,
          to.relative,
          category,
          "chart-line-dashed chart-line-origin",
        );
      }
    }
    for (let i = 1; i < points.length; i += 1) {
      const previous = points[i - 1];
      const current = points[i];
      const start = Math.min(previous.index, current.index);
      const end = Math.max(previous.index, current.index);
      let fallbackCategory = "";
      let rank = -1;
      for (let row = start; row <= end; row += 1) {
        const state = analysisStates[row];
        if (!state) continue;
        const rowRank = bandRank[state.category] ?? -1;
        if (rowRank > rank) {
          fallbackCategory = state.category;
          rank = rowRank;
        }
      }
      const span = current.flow - previous.flow;
      if (Number.isFinite(analysisMor) && analysisMor > 0 && span > 0) {
        // Split only the drawing at recommendation boundaries; the data
        // points in the table and in `points` stay unchanged.
        const cuts = [previous.flow];
        for (const share of [0.5, 0.9, 1]) {
          const boundary = analysisMor * share;
          if (boundary > previous.flow + 1e-9 && boundary < current.flow - 1e-9)
            cuts.push(boundary);
        }
        cuts.push(current.flow);
        for (let cut = 0; cut < cuts.length - 1; cut += 1) {
          const from = cuts[cut];
          const to = cuts[cut + 1];
          const fromFraction = (from - previous.flow) / span;
          const toFraction = (to - previous.flow) / span;
          const category = analysisCategory((from + to) / 2, analysisMor, true);
          drawLine(
            from,
            previous.relative + (current.relative - previous.relative) * fromFraction,
            to,
            previous.relative + (current.relative - previous.relative) * toFraction,
            category,
          );
        }
      } else if (Number.isFinite(analysisMor) && analysisMor > 0) {
        drawLine(
          previous.flow,
          previous.relative,
          current.flow,
          current.relative,
          analysisCategory(current.flow, analysisMor, true),
        );
      } else {
        drawLine(
          previous.flow,
          previous.relative,
          current.flow,
          current.relative,
          fallbackCategory,
        );
      }
    }
    for (const point of points) {
      svgEl(
        "circle",
        {
          class: `chart-point chart-point-${point.category}`,
          cx: xPos(point.flow).toFixed(2),
          cy: yPos(point.relative).toFixed(2),
          r: 4,
        },
        series,
      );
    }
  }

  function applyChartScale() {
    const min = readNumber(element("analysis-chart-min").value);
    const max = readNumber(element("analysis-chart-max").value);
    if (Number.isFinite(min) && Number.isFinite(max) && max > min) {
      chartMin = min;
      chartMax = max;
    }
    renderAnalysisChart();
  }

  function updateAnalysisReferenceLabel() {
    const label = element("analysis-reference-label");
    if (!label) return;
    if (analysisLength == null || analysisLength === "") {
      label.textContent = "";
      return;
    }
    label.textContent = text("analysis.reference.label", { length: String(analysisLength) });
  }

  function analysisCategory(flow, mor, hasMeasurement) {
    if (!Number.isFinite(flow)) return "";
    if (!Number.isFinite(mor)) return hasMeasurement ? "green" : "";
    if (mor <= 0) return "red";
    const ratio = (flow / mor) * 100;
    if (ratio <= 50) return "green";
    if (ratio <= 90) return "blue";
    if (ratio <= 100) return "yellow";
    return "red";
  }

  function updateAnalysis() {
    const reference = readNumber(element("analysis-reference-mass").value);
    const table = element("analysis-table");
    if (!table) return;
    const rowElements = [...table.querySelectorAll("tbody tr")];
    for (let index = 0; index < rowElements.length; index += 1) {
      const numberCell = rowElements[index].querySelector("td");
      if (numberCell) numberCell.textContent = String(index + 1);
    }
    const states = new Array(rowElements.length);
    for (let index = 0; index < rowElements.length; index += 1) {
      const row = rowElements[index];
      const cells = row.querySelectorAll("td");
      if (cells.length < 6) {
        states[index] = {
          flow: NaN,
          skip: false,
          relative: NaN,
          under: NaN,
          bad: false,
          category: "",
        };
        continue;
      }
      const flow = readNumber(cells[1].querySelector("input")?.value);
      const sample = readSampleMass(cells[2].querySelector("input"));
      const skip = Boolean(cells[3].querySelector("input")?.checked);
      const relativeCell = cells[4];
      const underCell = cells[5];
      let relative = NaN;
      let under = NaN;
      if (!Number.isFinite(reference) || reference <= 0 || !Number.isFinite(sample)) {
        relativeCell.textContent = "";
        underCell.textContent = "";
      } else {
        relative = (sample / reference) * 100;
        under = Math.max(0, 100 - relative);
        relativeCell.textContent = `${relative.toFixed(2)}%`;
        underCell.textContent = `${under.toFixed(2)}%`;
      }
      const bad = skip || (Number.isFinite(under) && under >= 10 - 1e-9);
      states[index] = { flow, skip, relative, under, bad };
    }
    let mor = Infinity;
    // MOR is the point immediately before the first skipped or visibly
    // under-extruded row.
    for (let index = 0; index < states.length; index += 1) {
      if (!states[index].bad) continue;
      mor = 0;
      for (let previous = index - 1; previous >= 0; previous -= 1) {
        if (Number.isFinite(states[previous].flow)) {
          mor = states[previous].flow;
          break;
        }
      }
      break;
    }
    analysisMor = mor;
    const hasMeasurement = states.some((state) => Number.isFinite(state.under));
    for (let index = 0; index < states.length; index += 1) {
      const state = states[index];
      state.category = analysisCategory(state.flow, mor, hasMeasurement);
      const row = rowElements[index];
      if (!row) continue;
      row.classList.remove(
        "analysis-green",
        "analysis-blue",
        "analysis-yellow",
        "analysis-red",
        "analysis-warning",
      );
      if (state.category) row.classList.add(`analysis-${state.category}`);
    }
    analysisStates = states;
    syncAnalysisRowActions();
    renderAnalysisChart();
  }

  function currentAnalysisRows() {
    const table = element("analysis-table");
    return table ? [...table.querySelectorAll("tbody tr")] : [];
  }

  function syncAnalysisRowActions() {
    const rows = currentAnalysisRows();
    rows.forEach((row, index) => {
      const up = row.querySelector(".row-action-up");
      const down = row.querySelector(".row-action-down");
      const remove = row.querySelector(".row-action-delete");
      if (up) up.disabled = index === 0;
      if (down) down.disabled = index === rows.length - 1;
      if (remove) remove.disabled = rows.length <= 1;
    });
  }

  function createAnalysisRow(body, data) {
    const tr = add(body, "tr");
    const numberText = data.number == null ? "" : String(data.number);
    add(tr, "td", numberText);

    const flowCell = add(tr, "td");
    const flow = add(flowCell, "input", null, "analysis-flow-input");
    flow.type = "text";
    flow.setAttribute("inputmode", "decimal");
    flow.value = data.flow == null ? "" : String(data.flow);
    flow.setAttribute("aria-label", `${text("analysis.flow")} ${numberText}`);
    flow.addEventListener("input", updateAnalysis);

    const massCell = add(tr, "td");
    const mass = add(massCell, "input", null, "analysis-mass-input");
    mass.type = "text";
    mass.setAttribute("inputmode", "decimal");
    mass.value = data.mass == null ? "" : String(data.mass);
    mass.setAttribute("aria-label", `${text("analysis.sample_mass")} ${numberText}`);
    mass.addEventListener("input", updateAnalysis);

    const skipCell = add(tr, "td");
    const skip = add(skipCell, "input", null, "analysis-skip-input");
    skip.type = "checkbox";
    skip.checked = Boolean(data.skip);
    skip.setAttribute("aria-label", `${text("analysis.skip")} ${numberText}`);
    skip.addEventListener("change", () => {
      const rows = currentAnalysisRows();
      const index = rows.indexOf(tr);
      if (index < 0) return;
      const boxes = rows.map((row) => row.querySelector(".analysis-skip-input"));
      const firstChecked = boxes.findIndex(
        (box, rowIndex) => box && (rowIndex === index ? !skip.checked : box.checked),
      );
      if (!skip.checked && index === firstChecked) {
        for (const box of boxes) {
          if (box) box.checked = false;
        }
      } else {
        rows.forEach((row, rowIndex) => {
          const box = row.querySelector(".analysis-skip-input");
          if (box) box.checked = rowIndex >= index;
        });
      }
      updateAnalysis();
    });

    add(tr, "td", "", "analysis-relative");
    add(tr, "td", "", "analysis-under");

    const actions = add(tr, "td", null, "analysis-actions");
    const insert = add(actions, "button", "+", "row-action row-action-add");
    insert.type = "button";
    insert.title = text("analysis.add_row");
    insert.setAttribute("aria-label", insert.title);
    insert.addEventListener("click", () => {
      const newRow = createAnalysisRow(tr.parentNode, {
        number: "",
        flow: "",
        mass: "",
        skip: false,
      });
      tr.parentNode.insertBefore(newRow, tr.nextSibling);
      updateAnalysis();
    });

    const up = add(actions, "button", "↑", "row-action row-action-up");
    up.type = "button";
    up.title = text("analysis.move_up");
    up.setAttribute("aria-label", up.title);
    up.addEventListener("click", () => {
      const rows = currentAnalysisRows();
      const index = rows.indexOf(tr);
      if (index <= 0) return;
      tr.parentNode.insertBefore(tr, rows[index - 1]);
      updateAnalysis();
    });

    const down = add(actions, "button", "↓", "row-action row-action-down");
    down.type = "button";
    down.title = text("analysis.move_down");
    down.setAttribute("aria-label", down.title);
    down.addEventListener("click", () => {
      const rows = currentAnalysisRows();
      const index = rows.indexOf(tr);
      if (index < 0 || index >= rows.length - 1) return;
      tr.parentNode.insertBefore(rows[index + 1], tr);
      updateAnalysis();
    });

    const remove = add(actions, "button", "×", "row-action row-action-delete");
    remove.type = "button";
    remove.title = text("analysis.delete_row");
    remove.setAttribute("aria-label", remove.title);
    remove.addEventListener("click", () => {
      if (currentAnalysisRows().length <= 1) return;
      tr.remove();
      updateAnalysis();
    });
    return tr;
  }

  function rebuildAnalysisTable(dataRows) {
    if (!dataRows.length) dataRows = [{ number: 1, flow: "", mass: "", skip: false }];
    const table = element("analysis-table");
    table.replaceChildren();
    const head = add(add(table, "thead"), "tr");
    for (const key of [
      "number",
      "flow",
      "sample_mass",
      "skip",
      "relative_extrusion",
      "under_extrusion",
      "actions",
    ]) {
      const cell = add(head, "th", text(`analysis.${key}`));
      cell.scope = "col";
    }
    const body = add(table, "tbody");
    for (const data of dataRows) createAnalysisRow(body, data);
    updateAnalysis();
  }

  function ensureAnalysisRows() {
    const table = element("analysis-table");
    if (!table) return;
    if (!table.querySelector("tbody tr")) {
      rebuildAnalysisTable([{ number: 1, flow: "", mass: "", skip: false }]);
    }
  }

  function renderAnalysis(columns, rows, filamentLength) {
    if (filamentLength != null) analysisLength = filamentLength;
    updateAnalysisReferenceLabel();
    const numberIndex = columns.indexOf("number");
    const flowIndex = columns.indexOf("flow");
    const signature = JSON.stringify(rows.map((row) => [row[numberIndex], row[flowIndex]]));
    if (signature === analysisSignature) return;
    analysisSignature = signature;
    const dataRows = rows.map((row, index) => ({
      number: formatCellNumber(numberIndex >= 0 ? row[numberIndex] : index + 1),
      flow: formatCellNumber(flowIndex >= 0 ? row[flowIndex] : ""),
      mass: "",
      skip: false,
    }));
    analysisSourceRows = dataRows.map((row) => ({ ...row }));
    rebuildAnalysisTable(dataRows);
  }

  function csvField(value) {
    const raw = value == null ? "" : String(value);
    return /[",\r\n]/.test(raw) ? `"${raw.replace(/"/g, '""')}"` : raw;
  }

  function buildAnalysisCsv() {
    const reference = readNumber(element("analysis-reference-mass").value);
    const rowElements = currentAnalysisRows();
    const rows = [];
    for (let index = 0; index < rowElements.length; index += 1) {
      const cells = rowElements[index].querySelectorAll("td");
      if (cells.length < 6) continue;
      const flow = readNumber(cells[1].querySelector("input")?.value);
      const mass = readSampleMass(cells[2].querySelector("input"));
      const skip = Boolean(cells[3].querySelector("input")?.checked);
      const state = analysisStates[index];
      const relative = state?.relative;
      const under = state?.under;
      rows.push(
        [
          cells[0].textContent.trim(),
          Number.isFinite(flow) ? String(flow) : "",
          Number.isFinite(mass) ? String(mass) : "",
          text(skip ? "analysis.csv.skip.yes" : "analysis.csv.skip.no"),
          Number.isFinite(relative) ? relative.toFixed(2) : "",
          Number.isFinite(under) ? under.toFixed(2) : "",
        ]
          .map(csvField)
          .join(","),
      );
    }
    const lines = [];
    if (analysisLength != null) {
      lines.push(
        [
          `# ${text("analysis.csv.reference", { length: String(analysisLength) })}`,
          Number.isFinite(reference) ? String(reference) : "",
        ]
          .map(csvField)
          .join(","),
      );
    }
    lines.push(
      [
        `# ${text("analysis.csv.mor")}`,
        Number.isFinite(analysisMor) ? formatCellNumber(analysisMor) : "",
      ]
        .map(csvField)
        .join(","),
    );
    lines.push("");
    lines.push(
      [
        text("analysis.csv.number"),
        text("analysis.csv.flow"),
        text("analysis.csv.sample_mass"),
        text("analysis.csv.skip"),
        text("analysis.csv.relative_extrusion"),
        text("analysis.csv.under_extrusion"),
      ]
        .map(csvField)
        .join(","),
    );
    lines.push(...rows);
    return "\uFEFF" + lines.join("\r\n") + "\r\n";
  }

  function analysisFileName() {
    const flows = analysisStates.map((state) => Number(state.flow)).filter(Number.isFinite);
    if (!flows.length) return "k3d_max_flowrate_analysis.csv";
    const first = String(Number(Math.min(...flows).toFixed(3))).replace(".", "_");
    const last = String(Number(Math.max(...flows).toFixed(3))).replace(".", "_");
    return `k3d_max_flowrate_${first}-${last}_analysis.csv`;
  }

  function analysisImageFileName() {
    return analysisFileName().replace(/\.csv$/i, ".png");
  }

  function setAnalysisStatus(message, error = false) {
    const status = element("analysis-status");
    if (!status) return;
    status.textContent = message || "";
    status.hidden = !message;
    status.style.color = error ? "var(--error)" : "";
  }

  function downloadCsv(csv, name) {
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.style.display = "none";
    root.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  async function saveAnalysisCsvInBrowser() {
    const pending = pendingAnalysisSave;
    if (!pending) return;
    if (typeof window.showSaveFilePicker === "function") {
      try {
        const handle = await window.showSaveFilePicker({
          suggestedName: pending.name,
          types: [{ description: "CSV", accept: { "text/csv": [".csv"] } }],
        });
        const writable = await handle.createWritable();
        await writable.write(pending.csv);
        await writable.close();
        setAnalysisStatus(text("analysis.save.done", { name: handle.name }));
        return;
      } catch (error) {
        if (error && error.name === "AbortError") return;
      }
    }
    downloadCsv(pending.csv, pending.name);
    setAnalysisStatus(text("analysis.save.downloaded"));
  }

  function saveAnalysisCsv() {
    setAnalysisStatus("");
    pendingAnalysisSave = { csv: buildAnalysisCsv(), name: analysisFileName() };
    orcaBridge.postMessage(
      payload("save_analysis_csv", {
        content: pendingAnalysisSave.csv,
        filename: pendingAnalysisSave.name,
        title: text("analysis.save.dialog_title"),
      }),
    );
  }

  function syncClonedInputs(source, clone) {
    const originals = source.querySelectorAll("input, select, textarea");
    const copies = clone.querySelectorAll("input, select, textarea");
    const count = Math.min(originals.length, copies.length);
    for (let index = 0; index < count; index += 1) {
      const original = originals[index];
      const copy = copies[index];
      if (copy.tagName === "SELECT") {
        copy.value = original.value;
        for (const option of copy.options) option.selected = option.value === original.value;
      } else if (copy.type === "checkbox" || copy.type === "radio") {
        copy.checked = original.checked;
        if (original.checked) copy.setAttribute("checked", "");
        else copy.removeAttribute("checked");
      } else {
        copy.value = original.value;
        copy.setAttribute("value", original.value);
      }
    }
  }

  async function blobToBase64(blob) {
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let binary = "";
    const chunk = 0x8000;
    for (let offset = 0; offset < bytes.length; offset += chunk) {
      binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
    }
    return btoa(binary);
  }

  function base64ToBlob(content, type) {
    const binary = atob(content);
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    return new Blob([bytes], { type });
  }

  function downloadPng(content, name) {
    const url = URL.createObjectURL(base64ToBlob(content, "image/png"));
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    link.style.display = "none";
    root.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  async function saveAnalysisImageInBrowser() {
    const pendingImage = pendingAnalysisImage;
    if (!pendingImage) return;
    if (typeof window.showSaveFilePicker === "function") {
      try {
        const handle = await window.showSaveFilePicker({
          suggestedName: pendingImage.name,
          types: [{ description: "PNG", accept: { "image/png": [".png"] } }],
        });
        const writable = await handle.createWritable();
        await writable.write(base64ToBlob(pendingImage.content, "image/png"));
        await writable.close();
        setAnalysisStatus(text("analysis.save.done", { name: handle.name }));
        return;
      } catch (error) {
        if (error && error.name === "AbortError") return;
      }
    }
    downloadPng(pendingImage.content, pendingImage.name);
    setAnalysisStatus(text("analysis.save.downloaded"));
  }

  async function buildAnalysisImage() {
    const step = element("step-done");
    const page = root.querySelector("main.calibration");
    if (!step || !page) throw new Error("analysis unavailable");
    const width = Math.max(720, Math.round(page.getBoundingClientRect().width || 1080));
    const wrapper = document.createElement("div");
    wrapper.className = "calibration wizard";
    wrapper.style.width = `${width}px`;
    wrapper.style.margin = "0";
    const hostStyle = getComputedStyle(root.host);
    for (const name of [
      "--surface",
      "--ink",
      "--muted",
      "--accent",
      "--accent-ink",
      "--border",
      "--page",
      "--soft",
      "--accent-soft",
      "--ok",
      "--error",
      "--warning",
      "--info",
    ]) {
      const value = hostStyle.getPropertyValue(name);
      if (value) wrapper.style.setProperty(name, value.trim());
    }
    wrapper.style.fontFamily = hostStyle.fontFamily;
    wrapper.style.fontSize = hostStyle.fontSize;
    wrapper.style.lineHeight = hostStyle.lineHeight;
    wrapper.style.color = hostStyle.color;
    wrapper.style.backgroundColor = hostStyle.backgroundColor;
    const style = document.createElement("style");
    style.textContent = [...root.querySelectorAll("style")]
      .map((node) => node.textContent)
      .join("\n");
    wrapper.append(style);
    const copy = step.cloneNode(true);
    copy.setAttribute("open", "");
    syncClonedInputs(step, copy);
    for (const selector of [
      "#analysis-reference",
      ".analysis-chart-controls",
      ".step-actions",
      "#analysis-status",
      "#analysis-file-input",
    ]) {
      for (const node of copy.querySelectorAll(selector)) node.remove();
    }
    wrapper.append(copy);
    const staging = document.createElement("div");
    staging.style.cssText = "position:fixed;left:-100000px;top:0;pointer-events:none;";
    document.body.append(staging);
    staging.append(wrapper);
    let height;
    let svg;
    try {
      height = Math.max(1, Math.ceil(wrapper.getBoundingClientRect().height));
      const markup = new XMLSerializer().serializeToString(wrapper);
      svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><foreignObject x="0" y="0" width="${width}" height="${height}">${markup}</foreignObject></svg>`;
    } finally {
      staging.remove();
    }
    const image = new Image();
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error("Could not rasterize the analysis"));
      image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
    });
    const scale = 2;
    const canvas = document.createElement("canvas");
    canvas.width = width * scale;
    canvas.height = height * scale;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas is unavailable");
    context.scale(scale, scale);
    context.drawImage(image, 0, 0, width, height);
    const blob = await new Promise((resolve, reject) =>
      canvas.toBlob(
        (value) => (value ? resolve(value) : reject(new Error("Could not encode the PNG"))),
        "image/png",
      ),
    );
    return { blob, width: canvas.width, height: canvas.height };
  }

  async function saveAnalysisImage() {
    setAnalysisStatus("");
    try {
      const { blob } = await buildAnalysisImage();
      pendingAnalysisImage = { content: await blobToBase64(blob), name: analysisImageFileName() };
      orcaBridge.postMessage(
        payload("save_analysis_image", {
          content: pendingAnalysisImage.content,
          filename: pendingAnalysisImage.name,
          title: text("analysis.image.dialog_title"),
        }),
      );
    } catch (error) {
      setAnalysisStatus(
        text("analysis.image.save.error", { error: String(error?.message || error) }),
        true,
      );
    }
  }

  function loadAnalysisCsv() {
    setAnalysisStatus("");
    orcaBridge.postMessage(
      payload("load_analysis_csv", {
        title: text("analysis.load.dialog_title"),
      }),
    );
  }

  function countUnquoted(line, symbol) {
    let count = 0;
    let quoted = false;
    for (let index = 0; index < line.length; index += 1) {
      const char = line[index];
      if (char === '"') {
        if (quoted && line[index + 1] === '"') {
          index += 1;
          continue;
        }
        quoted = !quoted;
      } else if (!quoted && char === symbol) {
        count += 1;
      }
    }
    return count;
  }

  function detectCsvDelimiter(text) {
    for (const line of String(text).split(/\r?\n/)) {
      if (!line.trim() || line.trimStart().startsWith("#")) continue;
      return countUnquoted(line, ";") > countUnquoted(line, ",") ? ";" : ",";
    }
    return ",";
  }

  function parseCsv(text) {
    const source = String(text ?? "").replace(/^\uFEFF/, "");
    const delimiter = detectCsvDelimiter(source);
    const rows = [];
    let row = [];
    let field = "";
    let quoted = false;
    for (let index = 0; index < source.length; index += 1) {
      const char = source[index];
      if (quoted) {
        if (char === '"') {
          if (source[index + 1] === '"') {
            field += '"';
            index += 1;
          } else {
            quoted = false;
          }
        } else {
          field += char;
        }
      } else if (char === '"') {
        quoted = true;
      } else if (char === delimiter) {
        row.push(field);
        field = "";
      } else if (char === "\r" || char === "\n") {
        if (char === "\r" && source[index + 1] === "\n") index += 1;
        row.push(field);
        field = "";
        rows.push(row);
        row = [];
      } else {
        field += char;
      }
    }
    if (field !== "" || row.length) {
      row.push(field);
      rows.push(row);
    }
    return rows;
  }

  function parseAnalysisCsv(text) {
    const records = parseCsv(text);
    let headerSeen = false;
    const meta = [];
    const data = [];
    for (const record of records) {
      if (!record || record.every((value) => !value.trim())) continue;
      const first = String(record[0] ?? "").trim();
      if (!headerSeen) {
        if (first.startsWith("#")) {
          meta.push(record);
          continue;
        }
        headerSeen = true;
        continue;
      }
      if (first.startsWith("#")) continue;
      data.push(record);
    }
    if (!headerSeen || !data.length) throw new Error(text("analysis.load.invalid"));
    const metadata = meta.map((record) => {
      const label = String(record[0] ?? "")
        .replace(/^#\s*/, "")
        .trim();
      return { label, lower: label.toLowerCase(), value: String(record[1] ?? "").trim() };
    });
    let reference = "";
    let length = null;
    const referenceRow = metadata.find(
      (item) =>
        !/мор|mor|mvf/.test(item.lower) &&
        /масс|mass|филамент|filament/.test(item.lower) &&
        item.value !== "",
    );
    if (referenceRow) {
      reference = referenceRow.value;
      const match = referenceRow.label.match(/(\d+(?:[.,]\d+)?)\s*(?:мм|mm)/i);
      if (match) length = Number(match[1].replace(",", "."));
    } else {
      const fallback = metadata.find(
        (item) =>
          !/мор|mor|mvf/.test(item.lower) &&
          item.value !== "" &&
          Number.isFinite(readNumber(item.value)),
      );
      if (fallback) reference = fallback.value;
    }
    const rows = data.map((record, index) => {
      if (record.length < 2) throw new Error(text("analysis.load.invalid"));
      const number = String(record[0] ?? "").trim() || String(index + 1);
      const flow = String(record[1] ?? "").trim();
      const mass = String(record[2] ?? "").trim();
      const skipText = String(record[3] ?? "")
        .trim()
        .toLowerCase();
      const skip = ["1", "true", "yes", "y", "да", "д"].includes(skipText);
      return { number, flow, mass, skip };
    });
    return { rows, reference, length };
  }

  function importAnalysisCsv(text) {
    const parsed = parseAnalysisCsv(text);
    element("analysis-reference-mass").value = parsed.reference;
    if (parsed.length != null) analysisLength = parsed.length;
    updateAnalysisReferenceLabel();
    rebuildAnalysisTable(parsed.rows);
  }

  function loadAnalysisText(source, name) {
    try {
      importAnalysisCsv(source);
      setAnalysisStatus(text("analysis.load.done", { name: name || "" }));
    } catch (error) {
      setAnalysisStatus(
        text("analysis.load.error", { error: String(error?.message || error) }),
        true,
      );
    }
  }

  function resetAnalysis() {
    element("analysis-reference-mass").value = "";
    element("analysis-chart-min").value = "88";
    element("analysis-chart-max").value = "102";
    chartMin = 88;
    chartMax = 102;
    setAnalysisStatus("");
    const printDone = stepState("print")?.dataset.state === "ok";
    if (printDone && analysisSourceRows.length) {
      rebuildAnalysisTable(analysisSourceRows.map((row) => ({ ...row })));
    } else {
      analysisSignature = "";
      rebuildAnalysisTable([{ number: 1, flow: "", mass: "", skip: false }]);
    }
  }

  function renderSamples(message) {
    renderTable(element("samples"), message.columns, message.rows, {
      omitted: message.omitted,
      requiredStep: message.required_step,
    });
    renderAnalysis(message.columns, message.rows, message.filament_per_sample_mm);
    const notes = element("calibration-notes");
    notes.textContent = message.notes.join("\n");
    notes.hidden = !message.notes.length;
    const omitted = element("omitted");
    const warnings = [...message.warnings];
    if (message.omitted) warnings.unshift(text("result.omitted", { count: message.omitted }));
    omitted.textContent = warnings.join("\n");
    omitted.hidden = !warnings.length;
    element("results").hidden = false;
    return message.requires_confirmation;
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
    if (message.type === "state" || message.type === "shared_state") {
      renderState(message);
      release();
      element("status").textContent = "";
      if (!message.values || !state) return;
      refreshPreparation();
      return;
    }
    if (message.type === "preparation") {
      setPrepared(message.prepared);
      return;
    }
    if (message.type === "analysis_saved") {
      if (message.ok) {
        setAnalysisStatus(
          text("analysis.save.done", { name: message.path || pendingAnalysisSave?.name || "" }),
        );
      } else if (message.cancelled) {
        setAnalysisStatus("");
      } else if (message.unsupported) {
        saveAnalysisCsvInBrowser().catch((error) => {
          setAnalysisStatus(
            text("analysis.save.error", { error: String(error?.message || error) }),
            true,
          );
        });
      } else {
        setAnalysisStatus(text("analysis.save.error", { error: message.error || "" }), true);
      }
      return;
    }
    if (message.type === "analysis_image_saved") {
      if (message.ok) {
        setAnalysisStatus(
          text("analysis.save.done", { name: message.path || pendingAnalysisImage?.name || "" }),
        );
      } else if (message.cancelled) {
        setAnalysisStatus("");
      } else if (message.unsupported) {
        saveAnalysisImageInBrowser().catch((error) => {
          setAnalysisStatus(
            text("analysis.image.save.error", { error: String(error?.message || error) }),
            true,
          );
        });
      } else {
        setAnalysisStatus(text("analysis.image.save.error", { error: message.error || "" }), true);
      }
      return;
    }
    if (message.type === "analysis_load") {
      if (message.ok) {
        loadAnalysisText(message.content, message.path);
      } else if (message.cancelled) {
        setAnalysisStatus("");
      } else if (message.unsupported) {
        element("analysis-file-input").click();
      } else {
        setAnalysisStatus(text("analysis.load.error", { error: message.error || "" }), true);
      }
      return;
    }
    if (message.type === "preparation_state") {
      const ownOnly = Boolean(message.plate_own_only);
      const failed = (message.plate === false && !ownOnly) || message.pipeline === false;
      const wasPrepared = prepared || Boolean(message.prepared);
      prepared = Boolean(message.prepared);
      checks.plate = Boolean(message.plate);
      checks.pipeline = Boolean(message.pipeline);
      if (failed && wasPrepared) {
        prepared = false;
        orcaBridge.postMessage(payload("reset_preparation"));
      }
      updatePreparationUi();
      return;
    }
    if (message.type === "wizard_check") {
      setCheck(message.step, message.ok, Boolean(message.plate_own_only));
      if (chain && message.check_token === chainToken) {
        release();
        if (!message.ok) {
          chain = null;
          failGenerate([message.message, message.hint].filter(Boolean).join("\n"));
          return;
        }
        if (message.step === "plate") {
          chain = "pipeline";
          request("check_pipeline", { check_token: chainToken });
          return;
        }
        if (message.step === "pipeline") {
          chain = null;
          openStep("generate");
          request("generate");
          return;
        }
      }
      return;
    }
    if (message.type === "errors") {
      const action = lastRequest;
      release();
      if (!state) return showProfileError(message);
      disarmOnError();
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
        clearSettingsWarnings();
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
        const previewWarnings = settingsWarnings(message);
        clearSettingsErrors();
        renderSettingsWarnings(previewWarnings);
        clearSettingsErrorSlot();
        setStepBadge("settings", "ok");
        return;
      }
      const needsConfirmation = renderSamples(message);
      const warnings = settingsWarnings(message);
      clearSettingsErrors();
      renderSettingsWarnings(warnings);
      clearSettingsErrorSlot();
      if (action === "generate") {
        // The wizard already showed the plan; a partial range must not stop the
        // generation the user asked for, so confirm it in one more request.
        if (needsConfirmation && message.plan_id && !autoAccepted) {
          autoAccepted = true;
          request("generate", { accepted_plan_id: message.plan_id });
        }
        return;
      }
      // Warnings are informational and must not block the calibration flow.
      setStep("settings", "ok");
      openStep("generate");
      runChecks();
      return;
    }
    if (message.type === "wizard_done") {
      release();
      setPrepared(true);
      element("generate-message").textContent = "";
      element("generate-message").hidden = true;
      setStep("generate", "ok");
      setStep("print", "idle");
      openStep("print");
      element("status").textContent = "";
      return;
    }
    if (message.type === "status") {
      release();
      element("status").textContent = [message.message, message.detail].filter(Boolean).join("\n");
      return;
    }
    if (message.type === "settings_check") {
      release();
      return;
    }
    if (message.type === "settings_event") {
      const canRefresh = !pending && !chain;
      release();
      if (canRefresh) refreshProfile();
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

  function failGenerate(message) {
    disarmOnError();
    const slot = element("generate-message");
    slot.textContent = message || "";
    slot.hidden = !message;
    setStep("generate", "error");
  }

  function startPreparation() {
    autoAccepted = false;
    chain = "plate";
    chainToken = ++checkSeq;
    element("generate-message").hidden = true;
    element("generate-message").textContent = "";
    setStep("generate", "idle");
    request("check_plate", { check_token: chainToken });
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
    for (const key of Object.keys(overrides)) delete overrides[key];
    fieldErrors.clear();
    setStep("settings", "idle");
    clearSettingsWarnings();
    for (const field of state.fields) syncField(field);
    settingsPreviewDirty = true;
    scheduleSettingsPreview();
  };
  element("settings-next").onclick = () => {
    clearTimeout(settingsPreviewTimer);
    settingsPreviewTimer = undefined;
    settingsPreviewDirty = false;
    clearSettingsWarnings();
    element("settings-error").textContent = "";
    element("settings-error").hidden = true;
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
  element("generate").onclick = startPreparation;
  function resetPrintStep() {
    setStep("print", "idle");
    animateStep(element("step-print"), false);
    const results = element("results");
    if (results) results.hidden = true;
    const samples = element("samples");
    if (samples) samples.replaceChildren();
    const notes = element("calibration-notes");
    if (notes) {
      notes.textContent = "";
      notes.hidden = true;
    }
    const omitted = element("omitted");
    if (omitted) {
      omitted.textContent = "";
      omitted.hidden = true;
    }
  }

  element("prepare-again").onclick = () => {
    resetPreparation();
    resetPrintStep();
    element("generate-message").hidden = true;
    element("generate-message").textContent = "";
    element("status").textContent = "";
    openStep("generate");
    runChecks();
  };
  element("print-done").onclick = () => {
    setStep("print", "ok");
    openStep("done");
  };
  element("reset-preparation").onclick = () => {
    orcaBridge.postMessage(payload("reset_preparation"));
  };
  element("analysis-reference-mass").addEventListener("input", updateAnalysis, { signal });
  for (const id of ["analysis-chart-min", "analysis-chart-max"]) {
    element(id).addEventListener("input", applyChartScale, { signal });
  }
  element("analysis-reset").onclick = resetAnalysis;
  element("analysis-load").onclick = loadAnalysisCsv;
  element("analysis-save-csv").onclick = saveAnalysisCsv;
  element("analysis-save-image").onclick = saveAnalysisImage;
  element("analysis-file-input").addEventListener(
    "change",
    async (event) => {
      const file = event.target.files && event.target.files[0];
      event.target.value = "";
      if (!file) return;
      try {
        loadAnalysisText(await file.text(), file.name);
      } catch (error) {
        setAnalysisStatus(
          text("analysis.load.error", { error: String(error?.message || error) }),
          true,
        );
      }
    },
    { signal },
  );
  element("check-again").onclick = runChecks;
  element("language").onchange = (event) => request("language", { language: event.target.value });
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
      void openStepExclusive(details);
      if (details.id === "step-generate") runChecks();
      if (details.id === "step-tool") checkFilamentCount();
      if (details.id === "step-done") setTimeout(renderAnalysisChart, 0);
    });
  }

  const chart = element("analysis-chart");
  if (chart && typeof ResizeObserver === "function") {
    const chartObserver = new ResizeObserver(() => renderAnalysisChart());
    chartObserver.observe(chart);
    signal.addEventListener("abort", () => chartObserver.disconnect(), { once: true });
  }

  const pollTimer = setInterval(() => {
    if (!state || document.hidden || pending || chain) return;
    orcaBridge.postMessage({ type: "preparation_state", poll: true });
  }, 1000);
  signal.addEventListener("abort", () => clearInterval(pollTimer), { once: true });

  request("refresh");
  return () => {
    lifetime.abort();
    clearTimeout(settingsPreviewTimer);
  };
}
