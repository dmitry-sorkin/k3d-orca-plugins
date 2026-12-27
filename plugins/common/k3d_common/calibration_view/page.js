function mountPage(root, orcaBridge) {
  "use strict";
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const element = (id) => root.getElementById(id);
  const overrides = Object.create(null);
  const fieldErrors = new Map();
  const editors = new Map();
  const pendingDraftEdits = new Map();
  let draftErrors = {};
  let nextDraftEdit = 0;
  let state;
  let acceptedPlan;
  let requestType;
  let settingsCheckTimer;
  let pendingSettingsRevision;
  let dismissedSettingsRevision;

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

  function options(select, choices, selected) {
    select.replaceChildren();
    for (const [key, label] of choices) {
      const option = add(select, "option", label);
      option.value = key;
    }
    select.value = selected;
  }

  function status(message, isError = false) {
    const output = element("status");
    output.textContent = message;
    output.classList.toggle("status-error", isError);
  }

  function clearValidation() {
    acceptedPlan = undefined;
    element("generate").textContent = text("generate");
    element("results").hidden = true;
    fieldErrors.clear();
    for (const key of editors.keys()) syncFieldError(key);
    status("");
  }

  function useDraft(draft, errors) {
    for (const key of Object.keys(overrides)) delete overrides[key];
    for (const field of state.fields) {
      if (Object.hasOwn(draft, field.key))
        overrides[field.key] = { kind: field.kind, value: draft[field.key] };
    }
    pendingDraftEdits.clear();
    draftErrors = { ...errors };
  }

  function shareFieldEdit(key, value) {
    const editID = ++nextDraftEdit;
    pendingDraftEdits.set(key, editID);
    delete draftErrors[key];
    orcaBridge.postMessage({ type: "edit_draft", key, value, edit_id: editID });
  }

  function scheduleSettingsCheck() {
    if (!state || root.host.hidden) return;
    clearTimeout(settingsCheckTimer);
    settingsCheckTimer = setTimeout(() => {
      if (!requestType && !document.hidden && !root.host.hidden) {
        orcaBridge.postMessage({ type: "check_settings", base_revision: state.settings_revision });
      }
    }, 200);
  }

  function showSettingsCheck(message) {
    if (!state || message.base_revision !== state.settings_revision) return;
    pendingSettingsRevision =
      message.revision === state.settings_revision ? undefined : message.revision;
    if (message.requires_refresh) {
      enableControls();
      status("");
    }
    element("settings-notice").hidden =
      !pendingSettingsRevision ||
      (!message.requires_refresh && pendingSettingsRevision === dismissedSettingsRevision);
  }

  function request(type, extra = {}) {
    if (signal.aborted || requestType) return;
    requestType = type;
    for (const control of root.querySelectorAll("button, select, input, textarea"))
      control.disabled = true;
    status(state ? text("working") : "…");
    const validOverrides = {};
    for (const [key, entry] of Object.entries(overrides)) {
      if (entry.kind === "polygon" || entry.kind === "polygons") {
        try {
          validOverrides[key] = JSON.parse(entry.value);
        } catch {
          validOverrides[key] = entry.value;
        }
      } else {
        validOverrides[key] = entry.value;
      }
    }
    orcaBridge.postMessage({
      type,
      webview_locale: navigator.language,
      base_revision: state?.settings_revision,
      overrides: validOverrides,
      ...extra,
    });
  }

  function enableControls() {
    requestType = undefined;
    for (const control of root.querySelectorAll("button, select, input, textarea"))
      control.disabled = false;
    syncReset();
  }

  function syncReset() {
    element("reset").disabled = Boolean(requestType) || Object.keys(overrides).length === 0;
  }

  function syncField(field) {
    const { input, sourceKind, sourceKey, restore } = editors.get(field.key);
    const manual = overrides[field.key];
    const inherited = state.values[field.key];
    const value = manual ? manual.value : (inherited?.[0] ?? field.default);
    const origin = manual
      ? "manual"
      : inherited
        ? "orca"
        : field.default != null
          ? "default"
          : "missing";
    if (field.kind === "boolean") input.checked = value === true;
    else if ((field.kind === "polygon" || field.kind === "polygons") && value != null && !manual) {
      input.value = JSON.stringify(value);
    } else input.value = value ?? "";

    sourceKind.textContent = text("source." + origin);
    sourceKind.dataset.origin = origin;
    sourceKey.textContent = origin === "orca" ? inherited[1] : "";
    sourceKey.hidden = !sourceKey.textContent;
    restore.hidden = !manual;
    syncFieldError(field.key);
  }

  function syncFieldError(key) {
    const { input, error } = editors.get(key);
    const draftError = draftErrors[key];
    error.textContent =
      fieldErrors.get(key) || (draftError ? text(draftError.key, draftError.values) : "");
    if (error.textContent) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  }

  function createField(parent, field) {
    const isLong = ["code", "polygon", "polygons"].includes(field.kind);
    const isToggle = field.kind === "boolean";
    const wrapper = add(parent, "div", undefined, isLong ? "field field-wide" : "field");
    const label = add(wrapper, "label", undefined, isToggle ? "toggle-label" : undefined);
    label.htmlFor = field.key;
    const control = isToggle
      ? label
      : add(wrapper, "div", undefined, field.unit ? "control has-unit" : "control");
    const input = add(control, isLong ? "textarea" : field.kind === "choice" ? "select" : "input");
    add(label, "span", text("field." + field.key));
    input.id = field.key;
    input.dataset.kind = field.kind;
    if (isToggle) input.type = "checkbox";
    if (field.kind === "number" || field.kind === "integer") input.inputMode = "decimal";
    if (field.kind === "choice") {
      const prefix = field.key === "firmware" ? "firmware." : "choice." + field.key + ".";
      options(
        input,
        [["", text("source.missing")], ...field.choices.map((key) => [key, text(prefix + key)])],
        "",
      );
    }

    const help = add(wrapper, "small", text("help." + field.key));
    help.id = field.key + "-help";
    const provenance = add(wrapper, "div", undefined, "source");
    const sourceKind = add(provenance, "span", undefined, "source-kind");
    const sourceKey = add(provenance, "code", undefined, "source-key");
    const restore = add(provenance, "button", text("restore"), "button button-quiet");
    restore.type = "button";
    const error = add(wrapper, "small", "", "field-error");
    error.id = field.key + "-error";
    const descriptions = [help.id, error.id];
    if (field.unit) {
      const unit = add(control, "span", field.unit, "unit");
      unit.id = field.key + "-unit";
      descriptions.unshift(unit.id);
    }
    if (field.key === "start_flow_mm3_s" || field.key === "end_flow_mm3_s") {
      descriptions.push("flow-guidance");
    }
    input.setAttribute("aria-describedby", descriptions.join(" "));
    editors.set(field.key, { wrapper, input, sourceKind, sourceKey, restore, error });
    syncField(field);

    input.addEventListener("input", () => {
      overrides[field.key] = { kind: field.kind, value: isToggle ? input.checked : input.value };
      shareFieldEdit(field.key, overrides[field.key].value);
      clearValidation();
      syncField(field);
      syncVisibility();
      syncReset();
    });
    restore.addEventListener("click", () => {
      delete overrides[field.key];
      shareFieldEdit(field.key, null);
      clearValidation();
      syncField(field);
      syncVisibility();
      syncReset();
      input.focus();
    });
  }

  function syncVisibility() {
    for (const field of state.fields) {
      editors.get(field.key).wrapper.hidden = field.when.some(([key, allowed]) => {
        const input = editors.get(key).input;
        const value = input.type === "checkbox" ? input.checked : input.value;
        return !allowed.includes(value);
      });
    }
  }

  function renderFields(fields) {
    const form = element("form");
    // A profile refresh rebuilds the editor controls. Keep the user's open groups.
    const expanded = new Set(
      [...form.querySelectorAll("details[open]")].map((group) => group.dataset.group),
    );
    form.replaceChildren();
    editors.clear();
    const groups = new Map([["test", []]]);
    for (const field of fields) {
      if (!groups.has(field.group)) groups.set(field.group, []);
      groups.get(field.group).push(field);
    }

    for (const [key, groupFields] of groups) {
      const isTest = key === "test";
      const group = add(
        form,
        isTest ? "section" : "details",
        undefined,
        isTest ? "panel test-panel" : "panel advanced",
      );
      const groupTitle = add(
        group,
        isTest ? "h2" : "summary",
        text("group." + key),
        isTest ? "panel-heading" : undefined,
      );
      if (isTest) {
        groupTitle.id = "test-heading";
        group.setAttribute("aria-labelledby", groupTitle.id);
      } else {
        group.dataset.group = key;
        group.open = expanded.has(key);
      }
      const grid = add(group, "div", undefined, isTest ? "form-grid test-grid" : "form-grid");
      for (const field of groupFields) {
        createField(grid, field);
        if (field.key === state.guidance_field) {
          const guidance = add(grid, "p", text("view.flow_guidance"), "flow-guidance");
          guidance.id = "flow-guidance";
        }
      }
    }
  }

  function renderFilamentChoice(next) {
    // A single-filament project keeps the profile card compact.
    const names = next.filament_names ?? [];
    const count = next.filament_count ?? (names.length || 1);
    const multiple = count > 1;
    for (const control of root.querySelectorAll(".filament-only")) control.hidden = !multiple;
    for (const control of root.querySelectorAll(".profile-single-filament"))
      control.hidden = multiple;
    if (!multiple) return;
    const tools = next.filament_tools ?? [];
    const choices = Array.from({ length: count }, (_, index) => [
      String(index),
      `T${tools[index] ?? index} - ${names[index] || text("filament")}`,
    ]);
    options(element("filament-select"), choices, String(next.filament_index ?? 0));
  }

  function renderState(next) {
    state = next;
    root.host.lang = next.locale;
    useDraft(next.draft ?? {}, next.draft_errors);
    pendingSettingsRevision = dismissedSettingsRevision = undefined;
    element("settings-notice").hidden = true;
    for (const label of root.querySelectorAll("[data-message]"))
      label.textContent = text(label.dataset.message);
    const methodology = element("methodology");
    if (next.methodology_url) methodology.href = next.methodology_url;
    else methodology.removeAttribute("href");
    methodology.hidden = !next.methodology_url;
    element("profile").textContent = next.profile.filter(Boolean).join(" · ");
    options(
      element("language"),
      [
        ["auto", text(next.auto_language_label)],
        ...next.languages.map((key) => [key, { ru: "Русский", en: "English" }[key] || key]),
      ],
      next.language,
    );
    element("profile-filament").textContent = next.filament_name || text("view.filament_missing");
    element("profile-material-note").hidden = !next.multiple_filaments;
    renderFilamentChoice(next);
    element("clear-translations").hidden = !next.has_translations;
    renderFields(next.fields);
    syncVisibility();
    syncReset();
  }

  function renderTable(table, columns, rows) {
    table.replaceChildren();
    const header = add(add(table, "thead"), "tr");
    for (const field of columns) add(header, "th", text("result." + field)).scope = "col";
    const body = add(table, "tbody");
    for (const values of rows) {
      const row = add(body, "tr");
      for (const value of values)
        add(row, "td", typeof value === "number" ? Number(value.toFixed(3)) : text(value));
    }
  }

  function renderSamples(message) {
    renderTable(element("samples"), message.columns, message.rows);
    element("secondary-results").hidden = !message.secondary;
    if (message.secondary) {
      renderTable(element("secondary-samples"), message.secondary.columns, message.secondary.rows);
    }
    const notes = element("calibration-notes");
    notes.textContent = message.notes.join("\n");
    notes.hidden = !message.notes.length;
    element("results").hidden = false;
    const omitted = element("omitted");
    const warnings = [...message.warnings];
    if (message.omitted) warnings.unshift(text("result.omitted", { count: message.omitted }));
    omitted.hidden = !warnings.length;
    omitted.textContent = warnings.join("\n");
    element("generate").textContent = message.omitted ? text("generate.partial") : text("generate");
    acceptedPlan = message.requires_confirmation ? message.plan_id : undefined;
  }

  orcaBridge.onMessage((message) => {
    if (message.type === "state") {
      renderState(message);
      if (!["inspect", "generate"].includes(requestType)) {
        enableControls();
        status(message.translation_loaded ? text("translation.ok") : "");
      } else {
        for (const control of root.querySelectorAll("button, select, input, textarea"))
          control.disabled = true;
      }
    } else if (message.type === "shared_state") {
      clearValidation();
      renderState(message);
      enableControls();
    } else if (message.type === "draft" && state) {
      useDraft(message.draft, message.draft_errors);
      clearValidation();
      for (const field of state.fields) syncField(field);
      syncVisibility();
      syncReset();
    } else if (message.type === "draft_validation") {
      if (
        !pendingDraftEdits.has(message.field) ||
        pendingDraftEdits.get(message.field) !== message.edit_id
      )
        return;
      pendingDraftEdits.delete(message.field);
      if (message.error) draftErrors[message.field] = message.error;
      syncFieldError(message.field);
    } else if (message.type === "settings_event") {
      scheduleSettingsCheck();
    } else if (message.type === "settings_check") {
      showSettingsCheck(message);
    } else if (message.type === "errors") {
      clearValidation();
      let firstInvalid;
      for (const item of message.items) {
        const editor = editors.get(item.field);
        if (editor) {
          fieldErrors.set(item.field, item.message);
          syncFieldError(item.field);
          const section = editor.input.closest("details");
          if (section) section.open = true;
          firstInvalid ??= editor.input;
        }
      }
      status(message.items.map((item) => item.message).join("\n"), true);
      enableControls();
      // A rejected filament choice must not stay in the selector.
      if (state) renderFilamentChoice(state);
      firstInvalid?.focus();
    } else if (message.type === "samples") {
      status("");
      renderSamples(message);
      if (requestType === "inspect" || message.requires_confirmation) {
        element("results").scrollIntoView({ block: "nearest" });
      }
      enableControls();
    } else if (message.type === "status") {
      status([message.message, message.detail].filter(Boolean).join("\n"));
      enableControls();
    }
  });

  element("methodology").onclick = (event) => {
    event.preventDefault();
    orcaBridge.postMessage({ type: "open_methodology" });
  };
  element("inspect").onclick = () => {
    clearValidation();
    request("inspect");
  };
  element("generate").onclick = () => {
    const plan = acceptedPlan;
    clearValidation();
    request("generate", { accepted_plan_id: plan });
  };
  element("refresh").onclick = () => {
    clearValidation();
    request("refresh");
  };
  element("settings-update").onclick = element("refresh").onclick;
  element("settings-later").onclick = () => {
    dismissedSettingsRevision = pendingSettingsRevision;
    element("settings-notice").hidden = true;
  };
  element("reset").onclick = () => {
    useDraft({}, {});
    orcaBridge.postMessage({ type: "clear_draft" });
    clearValidation();
    for (const field of state.fields) syncField(field);
    syncVisibility();
    syncReset();
  };
  element("language").onchange = (event) => {
    clearValidation();
    request("language", { language: event.target.value });
  };
  element("filament-select").onchange = (event) => {
    clearValidation();
    request("select_filament", { filament: Number(event.target.value) });
  };
  element("clear-translations").onclick = () => {
    clearValidation();
    request("clear_translations");
  };
  element("translation").onclick = () => element("translation-file").click();
  element("translation-file").onchange = async (event) => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      if (file.size > 128000) throw new Error();
      clearValidation();
      request("translation", {
        text: new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()),
      });
    } catch {
      if (!signal.aborted) status(text("error.translation"), true);
    }
  };
  window.addEventListener("focus", scheduleSettingsCheck, { signal });
  document.addEventListener("visibilitychange", scheduleSettingsCheck, { signal });
  // Some Orca builds leave the native tab button focused when showing a page.
  root.host.addEventListener("pointerenter", scheduleSettingsCheck, { signal });
  root.host.addEventListener("calculator-activated", scheduleSettingsCheck, { signal });
  request("resume");
  return () => {
    lifetime.abort();
    clearTimeout(settingsCheckTimer);
  };
}
