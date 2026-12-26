// Use the workbook's inclusive absolute-error thresholds in millimetres.
const ACCURACY_DEVIATION_THRESHOLDS = [
  ["excellent", 0.101],
  ["good", 0.201],
  ["fair", 0.301],
];

function markAccuracyDeviation(node, value, nominal, describe) {
  const input =
    typeof value === "string"
      ? value
          .trim()
          .replace(",", ".")
          .replace(/(\d)_(?=\d)/g, "$1")
      : value;
  const measured = input == null || /^0[xbo]/i.test(input) ? NaN : Number(input);
  if (!Number.isFinite(measured) || measured <= 0) {
    delete node.dataset.deviation;
    node.removeAttribute("title");
    return false;
  }
  // Match inclusive workbook boundaries despite floating point subtraction.
  const difference = Math.abs(measured - nominal);
  node.dataset.deviation =
    ACCURACY_DEVIATION_THRESHOLDS.find(([, limit]) => difference <= limit + 1e-10)?.[0] || "poor";
  node.title = describe(difference);
  return true;
}

function mountPage(root, bridge) {
  // The same view is mounted in the catalog and in the native tab.
  const element = (id) => root.getElementById(id);
  const doc = root.ownerDocument;
  const locale = navigator.language || "en";
  let strings = {};
  let dimensions = [];
  let history = [];
  let run;
  let orcaCorrection;
  let note = "";
  let mounted = true;
  let draftChanged = false;
  let plan;
  const headingMessages = {
    "methodology.link": "method",
    "view.preferences": "languages",
    translation: "import_translation",
    "translation.clear": "reset_translation",
  };

  const format = (key, values = {}) =>
    (strings[key] || key).replace(/\{(\w+)\}/g, (token, name) =>
      Object.hasOwn(values, name) ? values[name] : token,
    );
  const amount = (value, digits, signDisplay = "negative") =>
    new Intl.NumberFormat(locale, {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
      signDisplay,
      useGrouping: false,
    }).format(value);
  const linear = (value) => amount(value, 2);
  const contour = (value, signed = false) => amount(value, 3, signed ? "exceptZero" : "negative");
  const percent = (value) => `${linear(100 * value)}%`;
  const date = (value) =>
    new Date(value).toLocaleString(locale, { dateStyle: "short", timeStyle: "short" });
  const profileLabel = (context) =>
    [context.printer, context.process, context.filament, context.plate].filter(Boolean).join(" · ");

  function setText(id, value) {
    element(id).textContent = value;
  }
  function showText(id, value) {
    setText(id, value);
    element(id).hidden = !value;
  }
  function send(type, values = {}) {
    showText("error", "");
    bridge.postMessage({ type, webview_locale: locale, ...values });
  }
  function sendForRun(type, values = {}) {
    if (run) send(type, { id: run.id, ...values });
  }
  function option(value, label) {
    const node = doc.createElement("option");
    node.value = value;
    node.textContent = label;
    return node;
  }
  function renderHistory() {
    const select = element("history");
    select.replaceChildren(
      option("", format("history_select")),
      ...history.map((item) =>
        option(
          item.id,
          `${date(item.created)} · ${item.profile.filament} · ${format(item.verified ? "verified" : item.calculated ? "calculated" : "draft")}`,
        ),
      ),
    );
    select.value = run?.id || "";
    element("delete-run").disabled = !run;
  }

  function resetRun() {
    run = undefined;
    orcaCorrection = undefined;
    note = "";
    plan = undefined;
    draftChanged = false;
    element("file-panel").hidden = true;
    showText("baseline", "");
    showText("summary", "");
    renderHistory();
    renderRun();
    renderPlan();
  }

  function describeDeviation(difference) {
    return format("deviation_value", { value: linear(difference) });
  }

  function renderDeviationLegend() {
    const labels = [
      ...ACCURACY_DEVIATION_THRESHOLDS.map(([level, limit]) => [level, `≤ ${amount(limit, 3)}`]),
      ["poor", `> ${amount(ACCURACY_DEVIATION_THRESHOLDS.at(-1)[1], 3)}`],
    ];
    element("deviation-legend").replaceChildren(
      ...labels.map(([level, label]) => {
        const badge = doc.createElement("li");
        badge.dataset.deviation = level;
        badge.textContent = `${label} ${format("mm")}`;
        return badge;
      }),
    );
  }

  function cells(side) {
    return Object.fromEntries(
      dimensions.map(({ code }) => {
        const field = element(`${side}-${code}`);
        return [code, field?.dataset.exact ? Number(field.dataset.exact) : field?.value || ""];
      }),
    );
  }
  function sizeInput(side, dimension, value, disabled) {
    const field = doc.createElement("input");
    field.id = `${side}-${dimension.code}`;
    field.type = "text";
    field.inputMode = "decimal";
    field.value = typeof value === "number" ? linear(value) : (value ?? "");
    if (typeof value === "number") field.dataset.exact = String(value);
    field.placeholder = linear(dimension.nominal_mm);
    field.disabled = disabled;
    field.setAttribute("aria-label", `${format(side)} ${dimension.code} (${format("mm")})`);
    const recolor = (edited = false) => {
      const valid = markAccuracyDeviation(
        field,
        field.dataset.exact || field.value,
        dimension.nominal_mm,
        describeDeviation,
      );
      if (!valid && (edited || field.value !== "")) {
        field.setAttribute("aria-invalid", "true");
        field.title = format("error.measurement", { dimension: dimension.code });
      } else {
        field.removeAttribute("aria-invalid");
      }
    };
    recolor();
    field.addEventListener("input", () => {
      delete field.dataset.exact;
      recolor(true);
    });
    if (side === "before") field.addEventListener("input", invalidateDraft);
    return field;
  }
  function invalidateDraft() {
    draftChanged = true;
    plan = undefined;
    element("verification").disabled = true;
    element("confirm").disabled = true;
    element("correction").hidden = true;
    element("optional-verification").hidden = true;
    element("plan-panel").hidden = true;
    element("result-controls").hidden = true;
    root.querySelectorAll("[data-result]").forEach((cell) => {
      cell.textContent = "—";
      delete cell.dataset.deviation;
      cell.removeAttribute("title");
    });
    for (const { code } of dimensions) element(`after-${code}`).disabled = true;
    showText("summary", "");
  }
  function renderRun(preserveInputs = false) {
    element("measurements").hidden = !run;
    element("correction").hidden = !run?.correction || draftChanged;
    if (!run) return;
    const before = preserveInputs && element("before-XWS") ? cells("before") : run.before;
    const after = preserveInputs && element("after-XWS") ? cells("after") : run.after;
    if (!preserveInputs) {
      element("goal").value = run.goal;
      element("zero-contour").checked = !run.use_contour;
    }
    const legacyContour = !run.use_contour && run.correction?.contour_mm;
    setText(
      "zero-contour-help",
      format(legacyContour ? "zero_contour_legacy" : "zero_contour_help"),
    );
    const rows = dimensions.map((dimension) => {
      const row = doc.createElement("tr");
      const heading = doc.createElement("th");
      heading.scope = "row";
      heading.textContent = dimension.code;
      const description = doc.createElement("small");
      description.textContent = format(`measure.${dimension.code}`);
      heading.append(description);
      row.append(heading);
      const nominal = dimension.nominal_mm;
      row.insertCell().textContent = linear(nominal);
      row.insertCell().append(sizeInput("before", dimension, before[dimension.code], false));
      const forecast = draftChanged ? undefined : run.predicted[dimension.code];
      const forecastCell = row.insertCell();
      forecastCell.dataset.result = "";
      forecastCell.textContent = forecast == null ? "—" : linear(forecast);
      markAccuracyDeviation(forecastCell, forecast, nominal, describeDeviation);
      row
        .insertCell()
        .append(
          sizeInput("after", dimension, after[dimension.code], !run.verification || draftChanged),
        );
      const errors = row.insertCell();
      errors.dataset.result = "";
      errors.textContent =
        run.verified && !draftChanged
          ? `${linear(run.before[dimension.code] - nominal)} → ${linear(run.after[dimension.code] - nominal)}`
          : "—";
      return row;
    });
    element("rows").replaceChildren(...rows);
    showText(
      "baseline",
      `${profileLabel(run.profile)} · ${format("baseline", { value: contour(run.baseline_contour) })}`,
    );
    element("verification").disabled = !run.correction || draftChanged;
    element("confirm").disabled = !run.verification || draftChanged;
    element("result-controls").hidden = !orcaCorrection || draftChanged;
    element("optional-verification").hidden = !orcaCorrection || run.verified || draftChanged;
    if (orcaCorrection) {
      setText("scale-x", percent(orcaCorrection.scale_x));
      setText("scale-y", percent(orcaCorrection.scale_y));
      setText("contour", `${contour(orcaCorrection.contour_mm)} ${format("mm")}`);
      let explanation = "contour_explanation";
      if (!run.use_contour)
        explanation = legacyContour ? "zero_contour_legacy" : "contour_zero_explanation";
      setText("contour-explanation", format(explanation));
      setText(
        "contour-delta",
        format("contour_breakdown", {
          baseline: contour(run.baseline_contour),
          table: contour(run.use_contour ? run.contour_delta : 0, true),
        }),
      );
    }
    const meanError = (values) =>
      dimensions.reduce(
        (total, { code, nominal_mm }) => total + Math.abs(values[code] - nominal_mm),
        0,
      ) / dimensions.length;
    showText(
      "summary",
      run.verified && !draftChanged
        ? format("summary", {
            before: linear(meanError(run.before)),
            after: linear(meanError(run.after)),
          })
        : "",
    );
  }

  function renderPlan() {
    element("plan-panel").hidden = !plan;
    if (!plan) return;
    element("apply").disabled = !plan.rows.length;
    setText(
      "plan-message",
      format(plan.stale ? "plan_stale" : "plan_count", {
        count: plan.rows.length,
        unchanged: plan.unchanged,
      }),
    );
    const descriptions = [
      ...plan.rows.map((row) =>
        format("plan_row", {
          name: row.name,
          x: percent(row.scale[0]),
          y: percent(row.scale[1]),
          old: contour(row.current_contour),
          contour: contour(row.contour),
        }),
      ),
      ...plan.skipped.map((row) =>
        format("plan_skip", {
          name: row.name,
          count: row.count,
          reason: format(`skip.${row.reason}`),
        }),
      ),
    ];
    element("plan-rows").replaceChildren(
      ...descriptions.map((value) => {
        const line = doc.createElement("li");
        line.textContent = value;
        return line;
      }),
    );
  }

  function onMessage(payload) {
    if (!mounted || !payload) return;
    if (payload.type === "state") {
      strings = payload.strings;
      history = payload.history;
      dimensions = payload.dimensions;
      root.querySelectorAll("[data-text]").forEach((node) => {
        node.textContent = format(node.dataset.text);
      });
      root.querySelectorAll("[data-message]").forEach((node) => {
        node.textContent = format(headingMessages[node.dataset.message] || node.dataset.message);
      });
      root.querySelectorAll("[data-alt]").forEach((node) => {
        node.alt = format(node.dataset.alt);
      });
      root
        .querySelectorAll("[data-aria]")
        .forEach((node) => node.setAttribute("aria-label", format(node.dataset.aria)));
      element("methodology").href = payload.methodology_url;
      element("methodology").hidden = false;
      element("clear-translations").hidden = !payload.has_translations;
      element("language").replaceChildren(
        option("auto", format("auto")),
        ...payload.languages.map((value) => option(value, format(value) || value)),
      );
      element("language").value = payload.language;
      setText("profile", profileLabel(payload.profile));
      if (payload.images)
        for (const [id, value] of Object.entries(payload.images)) element(id).src = value;
      renderDeviationLegend();
      if (run && !history.some((item) => item.id === run.id)) resetRun();
      renderHistory();
      renderRun(true);
      renderPlan();
    } else if (payload.type === "run") {
      run = payload.run;
      orcaCorrection = payload.orca_correction;
      note = payload.note;
      history = payload.history || history;
      draftChanged = false;
      plan = undefined;
      renderHistory();
      renderRun();
      renderPlan();
      showText("error", payload.correction_error || "");
    } else if (payload.type === "file") {
      setText("file-message", payload.message);
      element("file-path").value = payload.path;
      element("file-panel").hidden = false;
    } else if (payload.type === "error") {
      showText("error", payload.message);
    } else if (payload.type === "plan") {
      plan = payload;
      renderPlan();
    } else if (payload.type === "done") {
      plan = undefined;
      renderPlan();
    } else if (payload.type === "reset") {
      history = payload.history;
      resetRun();
      showText("status", payload.message);
    }
  }

  async function copy(value) {
    try {
      await navigator.clipboard.writeText(value);
      showText("status", format("copied"));
    } catch {
      // A local WebView can lack the Clipboard API. Show selectable text
      // rather than dropping the generated note or the saved file path.
      element("file-panel").hidden = false;
      setText("file-message", format("copy_manually"));
      element("file-path").value = value;
      element("file-path").select();
    }
  }

  element("methodology").addEventListener("click", (event) => {
    event.preventDefault();
    send("help");
  });
  for (const [id, type] of [
    ["add-model", "add_model"],
    ["capture", "capture"],
    ["new-run", "new"],
    ["clear-translations", "clear_translations"],
  ])
    element(id).addEventListener("click", () => send(type));
  element("delete-run").addEventListener("click", () => sendForRun("delete"));
  for (const type of ["verification", "plan", "apply"])
    element(type).addEventListener("click", () => sendForRun(type));
  element("history").addEventListener("change", (event) => {
    if (event.target.value) send("load", { id: event.target.value });
    else resetRun();
  });
  element("calculate").addEventListener("click", () =>
    sendForRun("calculate", {
      values: cells("before"),
      goal: element("goal").value,
      use_contour: !element("zero-contour").checked,
    }),
  );
  element("confirm").addEventListener("click", () =>
    sendForRun("confirm", { values: cells("after") }),
  );
  element("goal").addEventListener("change", invalidateDraft);
  element("zero-contour").addEventListener("change", invalidateDraft);
  element("copy-note").addEventListener("click", () => copy(note));
  element("copy-path").addEventListener("click", () => copy(element("file-path").value));
  element("language").addEventListener("change", (event) =>
    send("language", { language: event.target.value }),
  );
  element("translation").addEventListener("click", () => element("translation-file").click());
  element("translation-file").addEventListener("change", async (event) => {
    const file = event.target.files[0];
    if (file) send("translation", { text: await file.text() });
    event.target.value = "";
  });

  // A returning catalog tab refreshes its history and keeps typed measurements.
  const refresh = () => {
    if (!root.host.hidden) send("refresh");
  };
  window.addEventListener("focus", refresh);
  root.host.addEventListener("calculator-activated", refresh);
  const removeListener = bridge.onMessage(onMessage);
  send("ready");
  return () => {
    mounted = false;
    window.removeEventListener("focus", refresh);
    root.host.removeEventListener("calculator-activated", refresh);
    if (typeof removeListener === "function") removeListener();
  };
}
