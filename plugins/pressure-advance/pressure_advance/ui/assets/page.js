function mountPage(root, orcaBridge) {
  "use strict";
  const lifetime = new AbortController();
  const {signal} = lifetime;
  const element = id => root.getElementById(id);
  const fieldErrors = new Map();
  const editors = new Map();
  const overrides = Object.create(null);
  let state;
  let pending;
  let lastRequest;
  let autoAccepted = false;
  /* Подтверждение частичного плана отправляется не более одного раза за нажатие. */
  /* A state message arrives before the result and clears `pending`, so the
     requested action is kept separately until its own reply lands. */

  function text(key, values = {}) {
    return (state?.catalog[key] || key).replace(/\{(\w+)\}/g, (token, name) => values[name] ?? token);
  }

  function add(parent, tag, value, cssClass) {
    const child = document.createElement(tag);
    if (value != null) child.textContent = value;
    if (cssClass) child.className = cssClass;
    parent.append(child);
    return child;
  }

  // --- step badges ---------------------------------------------------------

  function stepState(step) {
    return element(`step-${step}`).querySelector(".step-state");
  }

  function setStep(step, mode) {
    stepState(step).dataset.state = mode;
    stepState(step).setAttribute("aria-label", text(`wizard.state.${mode}`));
    if (mode === "error") element(`step-${step}`).open = true;
    if (mode === "ok") element(`step-${step}`).open = false;
  }

  function openStep(step) {
    element(`step-${step}`).open = true;
  }

  function stepError(step, message) {
    const slot = element(`${step}-error`);
    if (!slot) return;
    slot.textContent = message || "";
    slot.hidden = !message;
    setStep(step, message ? "error" : "ok");
    if (message) openStep(step);
  }

  // --- form fields ---------------------------------------------------------

  function syncField(field) {
    const editor = editors.get(field.key);
    if (!editor) return;
    const own = overrides[field.key];
    const inherited = state?.values?.[field.key];
    const value = own !== undefined ? own : (inherited ? inherited[0] : field.default);
    if (field.kind === "boolean") editor.input.checked = value === true;
    else editor.input.value = value ?? "";
    const error = fieldErrors.get(field.key);
    editor.error.textContent = error || "";
  }

  function createField(parent, field) {
    const isToggle = field.kind === "boolean";
    const wrapper = add(parent, "div", undefined, "field");
    const label = add(wrapper, "label", text(`field.${field.key}`));
    label.htmlFor = field.key;
    const control = isToggle ? label : wrapper;
    const input = add(control, isToggle ? "input" : field.kind === "choice" ? "select" : "input");
    input.id = field.key;
    input.dataset.kind = field.kind;
    if (isToggle) input.type = "checkbox";
    if (field.kind === "choice") {
      const choices = [["", text("source.missing")], ...field.choices.map(key => [key, text(`choice.${field.key}.${key}`)])];
      for (const [key, labelText] of choices) {
        const option = add(input, "option", labelText);
        option.value = key;
      }
    }
    if (field.unit) add(wrapper, "small", field.unit);
    const help = add(wrapper, "small", text(`help.${field.key}`));
    const error = add(wrapper, "small", "", "field-error");
    input.setAttribute("aria-describedby", help.id || (help.id = `${field.key}-help`, help.id));
    editors.set(field.key, {input, error});
    syncField(field);

    input.addEventListener("input", () => {
      overrides[field.key] = isToggle ? input.checked : input.value;
      fieldErrors.delete(field.key);
      syncField(field);
      setStep("settings", "idle");
    });
  }

  function renderFields() {
    const test = element("test-fields");
    const extra = element("extra-fields");
    test.replaceChildren();
    extra.replaceChildren();
    editors.clear();
    const groups = new Map();
    for (const field of state.fields) {
      if (field.group === "test") {
        createField(test, field);
        continue;
      }
      if (!groups.has(field.group)) {
        const section = add(extra, "div", undefined, "extra-group");
        add(section, "h2", text(`group.${field.group}`));
        groups.set(field.group, add(section, "div", undefined, "form-grid"));
      }
      createField(groups.get(field.group), field);
    }
  }

  // --- state ---------------------------------------------------------------

  function renderState(next) {
    state = next;
    root.host.lang = next.locale;
    for (const node of root.querySelectorAll("[data-message]")) node.textContent = text(node.dataset.message);
    const methodology = element("methodology");
    if (next.methodology_url) methodology.href = next.methodology_url;
    methodology.hidden = !next.methodology_url;
    element("profile").textContent = next.profile.filter(Boolean).join(" · ");
    element("profile-filament").textContent = next.filament_name || text("view.filament_missing");
    renderToolChoice(next);
    renderFields();
    renderLanguage(next);
    if (pending) return;
    for (const step of ["settings", "tool", "plate", "pipeline", "generate"]) {
      if (stepState(step).dataset.state === "error") continue;
      setStep(step, stepState(step).dataset.state || "idle");
    }
  }

  function renderToolChoice(next) {
    const choice = element("tool-choice");
    const count = next.tool_count ?? 1;
    choice.hidden = count < 2;
    if (choice.hidden) return;
    const diameters = next.tool_diameters ?? [];
    const select = element("tool-select");
    select.replaceChildren();
    for (let index = 0; index < count; index += 1) {
      const diameter = diameters[index];
      const option = add(select, "option", diameter == null ? `T${index}` : `T${index} · ${diameter} mm`);
      option.value = String(index);
    }
    select.value = String(next.tool_index);
  }

  function renderLanguage(next) {
    const select = element("language");
    select.replaceChildren();
    for (const [key, label] of [["auto", text(next.auto_language_label)], ...next.languages.map(key => [key, key])]) {
      const option = add(select, "option", label);
      option.value = key;
    }
    select.value = next.language;
  }

  // --- requests ------------------------------------------------------------

  function payload(type, extra = {}) {
    const values = {};
    for (const [key, value] of Object.entries(overrides)) values[key] = value;
    return {type, webview_locale: navigator.language, base_revision: state?.settings_revision, overrides: values, ...extra};
  }

  function request(type, extra = {}) {
    pending = type;
    lastRequest = type;
    for (const button of root.querySelectorAll("button")) button.disabled = true;
    element("status").textContent = text("working");
    orcaBridge.postMessage(payload(type, extra));
  }

  function release() {
    pending = undefined;
    for (const button of root.querySelectorAll("button")) button.disabled = false;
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
      for (const value of values) add(row, "td", typeof value === "number" ? Number(value.toFixed(3)) : text(value));
    }
  }

  function renderSamples(message) {
    renderTable(element("samples"), message.columns, message.rows);
    const notes = element("calibration-notes");
    notes.textContent = message.notes.join("\n");
    notes.hidden = !message.notes.length;
    const omitted = element("omitted");
    const warnings = [...message.warnings];
    if (message.omitted) warnings.unshift(text("result.omitted", {count: message.omitted}));
    omitted.textContent = warnings.join("\n");
    omitted.hidden = !warnings.length;
    element("results").hidden = false;
    return message.requires_confirmation;
  }

  // --- messages ------------------------------------------------------------

  orcaBridge.onMessage(message => {
    try {
      handleMessage(message);
    } catch (error) {
      orcaBridge.postMessage({type: "js_error", detail: String((error && error.stack) || error)});
    }
  });

  function handleMessage(message) {
    if (message.type === "state" || message.type === "shared_state") {
      renderState(message);
      release();
      element("status").textContent = "";
      if (!message.values || !state) return;
      if (element("step-plate").open && stepState("plate").dataset.state !== "ok") request("check_plate");
      return;
    }
    if (message.type === "wizard_check") {
      release();
      const step = message.step;
      element(`${step}-message`).textContent = message.message || "";
      const hint = element(`${step}-hint`);
      hint.textContent = message.hint || "";
      hint.hidden = !message.hint;
      setStep(step, message.ok ? "ok" : "error");
      if (message.ok) {
        const next = step === "plate" ? "pipeline" : "generate";
        openStep(next);
        if (next === "pipeline" && stepState("pipeline").dataset.state !== "ok") request("check_pipeline");
      }
      return;
    }
    if (message.type === "errors") {
      const action = lastRequest;
      release();
      const lines = message.items.map(item => item.message);
      element("status").textContent = lines.join("\n");
      for (const item of message.items) {
        if (item.field && editors.has(item.field)) fieldErrors.set(item.field, item.message);
      }
      for (const field of state.fields) syncField(field);
      if (action === "generate") setStep("generate", "error");
      else stepError("settings", lines.join("\n"));
      return;
    }
    if (message.type === "samples") {
      const action = lastRequest;
      release();
      element("status").textContent = "";
      const needsConfirmation = renderSamples(message);
      if (action === "generate") {
        // The wizard already showed the plan; a partial range must not stop the
        // generation the user asked for, so confirm it in one more request.
        if (needsConfirmation && message.plan_id && !autoAccepted) {
          autoAccepted = true;
          request("generate", {accepted_plan_id: message.plan_id});
        }
        return;
      }
      // A partially fitting plan still means the settings are valid: show the
      // sample table and let the user continue, instead of freezing the wizard.
      setStep("settings", "ok");
      openStep("tool");
      if (needsConfirmation) element("status").textContent = text("wizard.confirm");
      return;
    }
    if (message.type === "wizard_done") {
      release();
      const hint = element("generate-message");
      hint.textContent = [message.message, message.hint].filter(Boolean).join("\n");
      hint.hidden = false;
      setStep("generate", "ok");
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
  }

  // --- actions -------------------------------------------------------------

  element("methodology").onclick = event => {
    event.preventDefault();
    orcaBridge.postMessage({type: "open_methodology"});
  };
  element("settings-defaults").onclick = () => {
    for (const key of Object.keys(overrides)) delete overrides[key];
    fieldErrors.clear();
    setStep("settings", "idle");
    for (const field of state.fields) syncField(field);
  };
  element("settings-next").onclick = () => request("inspect");
  element("tool-next").onclick = () => {
    setStep("tool", "ok");
    openStep("plate");
    request("check_plate");
  };
  element("tool-select").onchange = event => {
    request("select_tool", {tool: Number(event.target.value)});
  };
  element("plate-check").onclick = () => request("check_plate");
  element("pipeline-check").onclick = () => request("check_pipeline");
  element("generate").onclick = () => {
    autoAccepted = false;
    setStep("generate", "idle");
    request("generate");
  };
  element("language").onchange = event => request("language", {language: event.target.value});

  request("resume");
  return () => {
    lifetime.abort();
  };
}