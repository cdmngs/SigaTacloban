import { requestJson } from "../api/client.js?v=2026-12-15-10-40";
import { loadChartJs, chartBaseOptions, chartColors, describeChart } from "../charts/theme.js?v=2026-12-15-10-40";
import { openModal, openConfirm, openOverlay } from "../ui/overlays.js?v=2026-12-15-10-40";
import { iconSvg } from "../ui/icons.js?v=2026-12-15-10-40";
import { divergingBarMarkup } from "../ui/diverging-bar.js?v=2026-12-15-10-40";
import { createEmptyState } from "../ui/empty-state.js?v=2026-12-15-10-40";
import { escapeHtml } from "../utils/dom.js?v=2026-12-15-10-40";
import {
  featureSetLegend,
  featureImportanceRows,
  formatMetricDifference,
  metricVerdict,
  modelVersionBaselineLabel,
  paginateRows,
  splitLimitations,
  splitReadinessReason,
} from "../utils/ml-format.js?v=2026-12-15-10-40";
import {
  fetchMlBacktest,
  fetchMlModelInfo,
  mlReportImageUrl,
} from "../api/models.js?v=2026-12-15-10-40";

const styles = [
  "phase3-pages.css",
  "incidents.css",
  "ui-notice.css",
  "ui-code.css",
  "ui-diverging-bar.css",
  "ml-evaluation.css",
];
const evaluationNotice = "Evaluation only. Not validated for operational use.";
const evaluationMetrics = [
  { key: "f1_macro", label: "F1 (macro)" },
  { key: "accuracy", label: "Accuracy" },
  { key: "precision_macro", label: "Precision (macro)" },
  { key: "recall_macro", label: "Recall (macro)" },
];
let selectedEvaluationDatasetId = null;
let selectedEvaluationMetric = "f1_macro";
const activeEvaluationPolls = new Set();

function ensureStyles() {
  for (const file of styles) {
    const id = `phase3-${file}`;
    if (document.getElementById(id)) continue;
    const link = document.createElement("link");
    link.id = id;
    link.rel = "stylesheet";
    link.href = `assets/css/${file}?v=${file === "ml-evaluation.css" ? "2026-12-14-23-45" : "2026-12-12-11-07"}`;
    document.head.append(link);
  }
}

async function fetchEvaluationWorkbench() {
  const [datasetsPayload, modelsPayload, jobsPayload] = await Promise.all([
    requestJson("/ml/evaluation/datasets"),
    requestJson("/ml/evaluation/models"),
    requestJson("/ml/evaluation/training"),
  ]);
  const datasets = datasetsPayload.items || [];
  const selectedDataset = datasets.find(
    (dataset) => String(dataset.id) === String(selectedEvaluationDatasetId),
  ) || datasets[0] || null;
  selectedEvaluationDatasetId = selectedDataset?.id ?? null;
  const dataset = selectedDataset
    ? await requestJson(`/ml/evaluation/datasets/${encodeURIComponent(selectedDataset.id)}`)
    : null;
  return {
    datasets,
    dataset,
    models: modelsPayload.items || [],
    jobs: jobsPayload.items || [],
    error: null,
  };
}

function evaluationNumber(value, digits = 3) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits) : "—";
}

function evaluationStatusLabel(status) {
  return ({
    queued: "Queued",
    running: "Running",
    completed: "Completed",
    failed: "Failed",
  })[status] || "Not trained yet";
}

function evaluationProfileMarkup(dataset) {
  if (!dataset?.profile?.length) {
    return '<p class="mleval-evaluation-muted">No column profile is available.</p>';
  }
  return `<div class="incident-table-scroll mleval-evaluation-table-scroll">
    <table class="incident-table mleval-evaluation-profile-table" aria-label="Dataset column profile">
      <thead><tr><th scope="col">Column</th><th scope="col">Type</th><th scope="col">Missing</th><th scope="col">Unique</th></tr></thead>
      <tbody>${dataset.profile.map((column) => `<tr>
        <td data-label="Column">${escapeHtml(column.name)}${dataset.mock_field_candidates?.includes(column.name) ? ' <span class="mleval-evaluation-mock-tag">Mock field</span>' : ""}</td>
        <td data-label="Type">${escapeHtml(column.type)}</td>
        <td data-label="Missing">${evaluationNumber(column.missing_percent, 2)}%</td>
        <td data-label="Unique">${Number(column.unique_count) || 0}</td>
      </tr>`).join("")}</tbody>
    </table>
  </div>`;
}

function evaluationPreparationMarkup(dataset) {
  if (!dataset) {
    return `<div class="mleval-evaluation-empty" role="status">
      <strong>No dataset uploaded</strong>
      <span>Upload a CSV to profile its columns and choose a target and features.</span>
    </div>`;
  }
  const report = dataset.preparation_report || {};
  const classBalance = report.class_balance || [];
  const rejectedRows = report.rejected_rows || [];
  const rejectedCounts = report.rejected_by_reason || {};
  const classBalanceMarkup = classBalance.length
    ? `<ul class="mleval-evaluation-class-balance">${classBalance.map((item) => `<li><span>${escapeHtml(item.class)}</span><strong>${Number(item.count) || 0}</strong><small>${evaluationNumber(item.percent, 2)}%</small></li>`).join("")}</ul>`
    : '<p class="mleval-evaluation-muted">Prepare the selected columns to calculate class balance.</p>';
  const rejectedMarkup = Object.keys(rejectedCounts).length
    ? `<ul class="mleval-evaluation-rejected">${Object.entries(rejectedCounts).map(([reason, count]) => `<li><span>${escapeHtml(reason)}</span><strong>${Number(count) || 0}</strong></li>`).join("")}</ul>`
    : '<p class="mleval-evaluation-muted">No rejected rows reported.</p>';
  const examples = rejectedRows.length
    ? `<details class="mleval-evaluation-rejected-details"><summary>Rejected row examples (${rejectedRows.length})</summary><ul>${rejectedRows.slice(0, 10).map((row) => `<li>Record ${Number(row.row) || "—"}: ${escapeHtml(row.reason)}</li>`).join("")}</ul></details>`
    : "";
  const failure = report.status === "failed"
    ? `<div class="ui-notice mleval-evaluation-inline-error" role="alert"><span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">${escapeHtml(report.error || "Dataset preparation failed.")}</p></div>`
    : "";
  const mockWarning = dataset.mock_warning
    ? `<div class="ui-notice mleval-evaluation-mock-warning" role="note"><span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">${escapeHtml(dataset.warning_message)} These results must not be interpreted as operational evidence.</p></div>`
    : "";
  return `<div class="mleval-evaluation-dataset-summary">
    <span><small>Rows</small><strong>${Number(dataset.row_count) || 0}</strong></span>
    <span><small>Columns</small><strong>${Number(dataset.column_count) || 0}</strong></span>
    <span><small>Prepared rows</small><strong>${Number(report.prepared_rows) || 0}</strong></span>
    <span><small>Rejected rows</small><strong>${Number(report.rejected_row_count) || 0}</strong></span>
  </div>
  ${mockWarning}${failure}
  <div class="mleval-evaluation-report-grid">
    <section><h4>Class balance</h4>${classBalanceMarkup}</section>
    <section><h4>Rejected rows</h4>${rejectedMarkup}${examples}</section>
  </div>
  ${report.missing_value_rule ? `<p class="mleval-evaluation-rule"><b>Cleaning rule:</b> ${escapeHtml(report.missing_value_rule)}</p>` : ""}
  <details class="mleval-evaluation-profile">
    <summary>Column profile</summary>
    ${evaluationProfileMarkup(dataset)}
  </details>`;
}

function evaluationColumnControls(dataset) {
  if (!dataset) return "";
  const selectedFeatures = new Set(dataset.feature_columns || []);
  const candidates = dataset.mock_field_candidates || [];
  return `<div class="mleval-evaluation-selection">
    <label class="mleval-evaluation-field">
      <span>Target column</span>
      <select class="ui-form-control" data-evaluation-target aria-label="Target column">
        <option value="">Choose a target</option>
        ${dataset.profile.map((column) => `<option value="${escapeHtml(column.name)}"${dataset.target_column === column.name ? " selected" : ""}>${escapeHtml(column.name)}${candidates.includes(column.name) ? " · mock field" : ""}</option>`).join("")}
      </select>
    </label>
    <fieldset class="mleval-evaluation-features">
      <legend>Feature columns</legend>
      <div>${dataset.profile.map((column, index) => `<label class="mleval-evaluation-feature">
        <input type="checkbox" value="${escapeHtml(column.name)}" data-evaluation-feature${selectedFeatures.has(column.name) ? " checked" : ""}>
        <span>${escapeHtml(column.name)}${candidates.includes(column.name) ? ' <small>mock</small>' : ""}</span>
      </label>`).join("")}</div>
    </fieldset>
    <div class="ui-notice mleval-evaluation-selection-warning" role="note" hidden></div>
    <div class="mleval-evaluation-form-actions">
      <button type="button" class="button button-secondary mleval-evaluation-prepare">Prepare dataset</button>
      <span class="mleval-evaluation-form-error" role="alert" hidden></span>
    </div>
  </div>`;
}

function evaluationMatrixMarkup(model) {
  if (!model?.confusion_matrix?.length || !model?.class_labels?.length) {
    return `<div class="mleval-evaluation-empty" role="status">
      <strong>No data yet</strong>
      <span>A confusion matrix appears after training a candidate model.</span>
    </div>`;
  }
  const labels = model.class_labels;
  const matrix = model.confusion_matrix;
  return `<div class="incident-table-scroll mleval-evaluation-matrix-scroll">
    <table class="mleval-evaluation-matrix" aria-label="Confusion matrix for ${escapeHtml(model.name)}">
      <caption>Rows are actual classes; columns are predicted classes.</caption>
      <thead><tr><th scope="col">Actual / predicted</th>${labels.map((label) => `<th scope="col">${escapeHtml(label)}</th>`).join("")}</tr></thead>
      <tbody>${matrix.map((row, actual) => `<tr><th scope="row">${escapeHtml(labels[actual] ?? `Class ${actual + 1}`)}</th>${row.map((value, predicted) => `<td class="${actual === predicted ? "matrix-correct" : "matrix-error"}">${Number(value) || 0}</td>`).join("")}</tr>`).join("")}</tbody>
    </table>
  </div>`;
}

function evaluationModelCards(models) {
  if (!models.length) {
    return `<div class="mleval-evaluation-empty" role="status">
      <strong>No candidate models</strong>
      <span>Prepare a dataset and start training to compare candidate models.</span>
    </div>`;
  }
  return `<div class="mleval-evaluation-model-list">${models.map((model) => `<article class="mleval-evaluation-model-card">
    <header><div><h4>${escapeHtml(model.name)}</h4><small>${escapeHtml(model.version)}</small></div>${model.is_selected ? '<span class="ui-neutral-pill">Selected</span>' : ""}</header>
    <p class="mleval-evaluation-model-metrics">Accuracy ${evaluationNumber(model.metrics?.accuracy)} · Precision ${evaluationNumber(model.metrics?.precision_macro)} · Recall ${evaluationNumber(model.metrics?.recall_macro)} · F1 ${evaluationNumber(model.metrics?.f1_macro)}</p>
    ${model.mock_warning ? `<div class="ui-notice mleval-evaluation-mock-warning" role="note"><span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">Uses documented mock/synthetic field(s): ${escapeHtml(model.mock_fields.join(", "))}.</p></div>` : ""}
    <p class="mleval-evaluation-model-notice">${evaluationNotice}</p>
    <div class="mleval-evaluation-model-actions">
      <button type="button" class="button button-secondary button-sm" data-select-evaluation-model="${escapeHtml(model.id)}"${model.is_selected ? " disabled" : ""}>Select</button>
      <button type="button" class="button button-secondary button-sm mleval-evaluation-delete" data-delete-evaluation-model="${escapeHtml(model.id)}" aria-label="Delete ${escapeHtml(model.name)}">${iconSvg("trash", 14)}Delete</button>
    </div>
  </article>`).join("")}</div>`;
}

function evaluationWorkbenchMarkup(state) {
  if (state.error) {
    return `<div class="mleval-evaluation-workbench"><div class="ui-notice mleval-evaluation-inline-error" role="alert"><span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">Dataset evaluation could not be loaded: ${escapeHtml(state.error.message || "Check the server and migration status.")}</p><button type="button" class="button button-secondary button-sm" data-retry-evaluation>Retry</button></div></div>`;
  }
  const { datasets, dataset, models, jobs } = state;
  const datasetModels = dataset
    ? models.filter((model) => String(model.dataset_id) === String(dataset.id))
    : [];
  const selectedModel = datasetModels.find((model) => model.is_selected) || null;
  const datasetJob = dataset
    ? jobs.find((job) => String(job.dataset_id) === String(dataset.id))
    : null;
  const displayJobStatus = datasetJob?.status || (datasetModels.length ? "completed" : null);
  const jobRunning = ["queued", "running"].includes(datasetJob?.status);
  const retrainReady = Boolean(
    dataset
      && selectedModel
      && String(selectedModel.dataset_id) === String(dataset.id)
      && !jobRunning,
  );
  return `<div class="mleval-evaluation-workbench">
    <div class="mleval-evaluation-toolbar">
      <label class="mleval-evaluation-field">
        <span>Dataset</span>
        <select class="ui-form-control" data-evaluation-dataset aria-label="Evaluation dataset"${datasets.length ? "" : " disabled"}>
          ${datasets.length
            ? datasets.map((item) => `<option value="${escapeHtml(item.id)}"${String(item.id) === String(dataset?.id) ? " selected" : ""}>${escapeHtml(item.filename)} · ${Number(item.row_count) || 0} rows</option>`).join("")
            : '<option value="">No datasets uploaded</option>'}
        </select>
      </label>
      <div class="mleval-evaluation-actions">
        <button type="button" class="button button-secondary mleval-evaluation-upload">${iconSvg("file", 16)}Upload dataset</button>
      </div>
    </div>
    ${dataset ? `<div class="mleval-evaluation-columns">
      <section><h3>Dataset preparation</h3>${evaluationPreparationMarkup(dataset)}</section>
      <section><h3>Choose target and features</h3>
        ${evaluationColumnControls(dataset)}
      </section>
    </div>` : evaluationPreparationMarkup(null)}
    <div class="mleval-evaluation-training">
      <div><h3>Candidate model training</h3><span class="ui-neutral-pill" data-evaluation-job-status>${evaluationStatusLabel(displayJobStatus)}</span></div>
      <p class="mleval-evaluation-model-notice">${evaluationNotice}</p>
      ${datasetJob?.error ? `<p class="mleval-evaluation-job-error" role="alert">${escapeHtml(datasetJob.error)}</p>` : ""}
      ${datasetJob?.results?.failed_models?.length ? `<p class="mleval-evaluation-job-error" role="status">${datasetJob.results.failed_models.length} candidate model(s) could not be trained.</p>` : ""}
      <div class="mleval-evaluation-form-actions">
        <button type="button" class="button button-primary mleval-evaluation-train"${!dataset || dataset.status !== "prepared" || jobRunning ? " disabled" : ""}>Start training</button>
        <button type="button" class="button button-secondary mleval-evaluation-retrain" title="${retrainReady ? "Retrain the selected model with its saved seed." : "Select the dataset and a selected model before retraining."}"${retrainReady ? "" : " disabled"}>Retrain selected model</button>
        <span class="mleval-evaluation-training-error" role="alert" hidden></span>
      </div>
    </div>
    <div class="mleval-evaluation-output-grid">
      <section class="mleval-evaluation-output-card">
        <header><div><h3>Confusion matrix</h3><p>${selectedModel ? escapeHtml(selectedModel.name) : "Selected model"}</p></div></header>
        ${selectedModel ? `<p class="mleval-evaluation-model-notice">${evaluationNotice}</p>` : ""}
        ${evaluationMatrixMarkup(selectedModel)}
      </section>
      <section class="mleval-evaluation-output-card">
        <header><div><h3>Candidate models</h3><p>Test-set metrics · macro averages</p></div>
          <label class="mleval-evaluation-metric-field">Metric
            <select class="ui-form-control" data-evaluation-metric aria-label="Candidate model metric"${datasetModels.length ? "" : " disabled"}>
              ${evaluationMetrics.map((metric) => `<option value="${metric.key}"${selectedEvaluationMetric === metric.key ? " selected" : ""}>${metric.label}</option>`).join("")}
            </select>
          </label>
        </header>
        ${datasetModels.length
          ? `<p class="mleval-evaluation-model-notice">${evaluationNotice}</p><div class="mleval-evaluation-chart-wrap"><canvas class="mleval-evaluation-chart" role="img"></canvas></div>`
          : '<div class="mleval-evaluation-empty" role="status"><strong>No data yet</strong><span>Candidate model scores will appear after training.</span></div>'}
        <p class="mleval-evaluation-chart-error" role="alert" hidden></p>
      </section>
    </div>
    <section class="mleval-evaluation-candidates"><header><div><h3>Trained candidate models</h3><p>Metrics are calculated on the stratified test split.</p></div></header>${evaluationModelCards(datasetModels)}</section>
    <p class="mleval-evaluation-footnote">Datasets and candidate models are shared with users who have the existing analyst/admin model-evaluation permission.</p>
  </div>`;
}

async function drawEvaluationChart(container, models) {
  const canvas = container.querySelector(".mleval-evaluation-chart");
  if (!canvas || !models.length) return;
  try {
    const Chart = await loadChartJs();
    if (!canvas.isConnected) return;
    canvas.chartInstance?.destroy?.();
    const values = models.map((model) => Number(model.metrics?.[selectedEvaluationMetric]) || 0);
    const bestValue = Math.max(...values);
    const bestIndex = values.findIndex((value) => value === bestValue);
    const labels = models.map((model) => model.name);
    const metric = evaluationMetrics.find((item) => item.key === selectedEvaluationMetric);
    canvas.setAttribute(
      "aria-label",
      `${metric?.label || "Metric"} by candidate model: ${models.map((model) => `${model.name} ${evaluationNumber(model.metrics?.[selectedEvaluationMetric])}`).join(", ")}`,
    );
    canvas.chartInstance = new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [{
          data: values,
          backgroundColor: values.map((_, index) => index === bestIndex ? chartColors.brandAccent : chartColors.grid),
          borderWidth: 0,
          borderRadius: 4,
        }],
      },
      options: {
        ...chartBaseOptions,
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          ...chartBaseOptions.plugins,
          legend: { display: false },
          tooltip: {
            ...chartBaseOptions.plugins?.tooltip,
            callbacks: {
              label: (context) => `${metric?.label || "Score"}: ${evaluationNumber(context.parsed.y)}`,
            },
          },
        },
        scales: {
          x: {
            ...chartBaseOptions.scales.x,
            grid: { display: false },
            border: { display: false },
            ticks: { ...chartBaseOptions.scales.x.ticks, autoSkip: false, maxRotation: 25, minRotation: 0 },
          },
          y: {
            ...chartBaseOptions.scales.y,
            beginAtZero: true,
            max: 1,
            grid: { display: false },
            border: { display: false },
            ticks: { ...chartBaseOptions.scales.y.ticks, stepSize: 0.2, callback: (value) => Number(value).toFixed(1) },
          },
        },
      },
    });
  } catch (error) {
    const errorNode = container.querySelector(".mleval-evaluation-chart-error");
    if (errorNode) {
      errorNode.hidden = false;
      errorNode.textContent = error.message || "Candidate model chart could not be loaded.";
    }
  }
}

function updateMockSelectionWarning(container, dataset) {
  const warning = container.querySelector(".mleval-evaluation-selection-warning");
  const prepareButton = container.querySelector(".mleval-evaluation-prepare");
  if (!warning || !prepareButton || !dataset) return;
  const target = container.querySelector("[data-evaluation-target]")?.value || "";
  const features = [...container.querySelectorAll("[data-evaluation-feature]:checked")]
    .map((input) => input.value);
  const selected = [...new Set([target, ...features].filter(Boolean))];
  const flagged = (dataset.mock_field_candidates || []).filter(
    (column) => selected.includes(column),
  );
  const valid = Boolean(target && features.length && !features.includes(target));
  prepareButton.disabled = !valid;
  if (flagged.length) {
    warning.innerHTML = `<span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">Selected mock/synthetic field(s): ${escapeHtml(flagged.join(", "))}. A warning will be saved with the dataset and every resulting model.</p>`;
    warning.hidden = false;
  } else {
    warning.hidden = true;
    warning.textContent = "";
  }
}

async function openEvaluationUploadModal(main, user) {
  const content = document.createElement("div");
  content.className = "incident-import-content";
  content.innerHTML = `
    <div class="incident-import-dropzone" role="group" tabindex="0" aria-label="Choose a CSV file or drop it here">
      <input class="sr-only" type="file" accept=".csv,text/csv" aria-label="Choose a CSV dataset">
      <span class="incident-import-drop-icon">${iconSvg("file", 22)}</span>
      <b>Choose a CSV file or drop it here</b>
      <small class="incident-import-limit">CSV only</small>
      <small class="incident-import-size-limit">Maximum size: 10 MB</small>
    </div>
    <div class="incident-import-file" hidden>
      <span class="incident-import-file-icon">${iconSvg("file", 16)}</span>
      <div><b class="incident-import-file-name"></b><small class="incident-import-file-size"></small></div>
      <button type="button" class="button button-secondary button-sm incident-import-remove">Remove</button>
    </div>
    <div class="incident-import-error" role="alert" hidden></div>
    <div class="incident-import-progress" role="status" hidden><span class="skeleton"></span><small>Uploading CSV…</small></div>`;
  const footer = document.createElement("footer");
  footer.className = "dialog-actions modal-fixed-footer incident-import-actions";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Cancel</button><button type="button" class="button button-primary incident-import-upload" disabled>Upload dataset</button>';
  let selectedFile = null;
  let uploading = false;
  const close = openModal({
    title: "Upload dataset",
    subtitle: "Upload a UTF-8 CSV, then choose its target and feature columns.",
    content,
    footer,
    canClose: () => !uploading,
  });
  document.querySelector(".modal-panel:last-child")?.classList.add("incident-import-modal");
  const fileInput = content.querySelector('input[type="file"]');
  const dropzone = content.querySelector(".incident-import-dropzone");
  const fileRow = content.querySelector(".incident-import-file");
  const error = content.querySelector(".incident-import-error");
  const uploadButton = footer.querySelector(".incident-import-upload");
  const progress = content.querySelector(".incident-import-progress");
  const setError = (message) => {
    error.textContent = message;
    error.hidden = !message;
  };
  const chooseFile = (file) => {
    selectedFile = file || null;
    setError("");
    if (!selectedFile) {
      fileRow.hidden = true;
      uploadButton.disabled = true;
      return;
    }
    if (!selectedFile.name.toLowerCase().endsWith(".csv")) {
      selectedFile = null;
      fileRow.hidden = true;
      uploadButton.disabled = true;
      setError("Only CSV files are accepted.");
      return;
    }
    if (selectedFile.size > 10 * 1024 * 1024) {
      selectedFile = null;
      fileRow.hidden = true;
      uploadButton.disabled = true;
      setError("CSV files must be 10 MB or smaller.");
      return;
    }
    content.querySelector(".incident-import-file-name").textContent = selectedFile.name;
    content.querySelector(".incident-import-file-size").textContent = `${(selectedFile.size / (1024 * 1024)).toFixed(2)} MB`;
    fileRow.hidden = false;
    uploadButton.disabled = false;
  };
  fileInput.addEventListener("change", () => chooseFile(fileInput.files?.[0]));
  dropzone.addEventListener("click", (event) => {
    if (event.target !== fileInput && !event.target.closest(".incident-import-remove")) fileInput.click();
  });
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      fileInput.click();
    }
  });
  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("is-dragging");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("is-dragging"));
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("is-dragging");
    chooseFile(event.dataTransfer.files?.[0]);
  });
  content.querySelector(".incident-import-remove").addEventListener("click", () => {
    selectedFile = null;
    fileInput.value = "";
    fileRow.hidden = true;
    uploadButton.disabled = true;
    setError("");
  });
  uploadButton.addEventListener("click", async () => {
    if (!selectedFile || uploading) return;
    uploading = true;
    uploadButton.disabled = true;
    uploadButton.textContent = "Uploading…";
    progress.hidden = false;
    setError("");
    try {
      const form = new FormData();
      form.append("file", selectedFile, selectedFile.name);
      const result = await requestJson("/ml/evaluation/datasets", {
        method: "POST",
        body: form,
        timeout: 30000,
      });
      selectedEvaluationDatasetId = result.id;
      await load(main, user);
      close();
    } catch (uploadError) {
      progress.hidden = true;
      setError(uploadError.message || "The dataset could not be uploaded.");
      uploadButton.textContent = "Upload dataset";
    } finally {
      uploading = false;
    }
  });
}

function bindEvaluationWorkbench(main, user, state) {
  const container = main.querySelector(".mleval-evaluation-workbench");
  if (!container || state.error) {
    container?.querySelector("[data-retry-evaluation]")?.addEventListener("click", () => void load(main, user));
    return;
  }
  const dataset = state.dataset;
  const datasetModels = dataset
    ? state.models.filter((model) => String(model.dataset_id) === String(dataset.id))
    : [];
  container.querySelector(".mleval-evaluation-upload")?.addEventListener(
    "click",
    () => void openEvaluationUploadModal(main, user),
  );
  container.querySelector("[data-evaluation-dataset]")?.addEventListener("change", (event) => {
    selectedEvaluationDatasetId = event.target.value;
    void load(main, user);
  });
  if (dataset) {
    updateMockSelectionWarning(container, dataset);
    container.querySelector("[data-evaluation-target]")?.addEventListener(
      "change",
      () => updateMockSelectionWarning(container, dataset),
    );
    container.querySelectorAll("[data-evaluation-feature]").forEach((input) => {
      input.addEventListener("change", () => updateMockSelectionWarning(container, dataset));
    });
    container.querySelector(".mleval-evaluation-prepare")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const errorNode = container.querySelector(".mleval-evaluation-form-error");
      const target = container.querySelector("[data-evaluation-target]").value;
      const features = [...container.querySelectorAll("[data-evaluation-feature]:checked")]
        .map((input) => input.value);
      button.disabled = true;
      button.textContent = "Preparing…";
      errorNode.hidden = true;
      try {
        await requestJson(`/ml/evaluation/datasets/${encodeURIComponent(dataset.id)}/prepare`, {
          method: "POST",
          body: JSON.stringify({ target_column: target, feature_columns: features }),
        });
        await load(main, user);
      } catch (error) {
        errorNode.textContent = error.message || "The dataset could not be prepared.";
        errorNode.hidden = false;
        button.textContent = "Prepare dataset";
        updateMockSelectionWarning(container, dataset);
      }
    });
  }
  const startTraining = async (path, button, errorNode) => {
    button.disabled = true;
    button.textContent = "Starting…";
    errorNode.hidden = true;
    try {
      const job = await requestJson(path, {
        method: "POST",
        body: JSON.stringify({ seed: 42 }),
      });
      await load(main, user);
      void pollEvaluationJob(main, user, job.id);
    } catch (error) {
      errorNode.textContent = error.message || "Training could not be started.";
      errorNode.hidden = false;
      button.disabled = false;
      button.textContent = path.includes("/retrain") ? "Retrain selected model" : "Start training";
    }
  };
  const trainingError = container.querySelector(".mleval-evaluation-training-error");
  container.querySelector(".mleval-evaluation-train")?.addEventListener("click", (event) => {
    if (!dataset) return;
    void startTraining(
      `/ml/evaluation/datasets/${encodeURIComponent(dataset.id)}/train`,
      event.currentTarget,
      trainingError,
    );
  });
  container.querySelector(".mleval-evaluation-retrain")?.addEventListener("click", (event) => {
    if (!datasetModels.find((model) => model.is_selected)) return;
    const selected = datasetModels.find((model) => model.is_selected);
    void startTraining(
      `/ml/evaluation/models/${encodeURIComponent(selected.id)}/retrain`,
      event.currentTarget,
      trainingError,
    );
  });
  container.querySelector("[data-evaluation-metric]")?.addEventListener("change", (event) => {
    selectedEvaluationMetric = event.target.value;
    void drawEvaluationChart(container, datasetModels);
  });
  container.querySelectorAll("[data-select-evaluation-model]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      try {
        await requestJson(`/ml/evaluation/models/${encodeURIComponent(button.dataset.selectEvaluationModel)}/select`, {
          method: "POST",
          body: "{}",
        });
        await load(main, user);
      } catch (error) {
        button.disabled = false;
        document.dispatchEvent(new CustomEvent("app:toast", {
          detail: { message: error.message || "The model could not be selected.", type: "error" },
        }));
      }
    });
  });
  container.querySelectorAll("[data-delete-evaluation-model]").forEach((button) => {
    button.addEventListener("click", () => openConfirm({
      title: "Delete evaluation model?",
      message: "The stored evaluation artifact and its metrics will be deleted.",
      confirmLabel: "Delete model",
      onConfirm: async () => {
        try {
          await requestJson(`/ml/evaluation/models/${encodeURIComponent(button.dataset.deleteEvaluationModel)}`, {
            method: "DELETE",
          });
          await load(main, user);
        } catch (error) {
          document.dispatchEvent(new CustomEvent("app:toast", {
            detail: { message: error.message || "The model could not be deleted.", type: "error" },
          }));
        }
      },
    }));
  });
  void drawEvaluationChart(container, datasetModels);
  const activeJob = state.jobs.find(
    (job) => String(job.dataset_id) === String(dataset?.id) && ["queued", "running"].includes(job.status),
  );
  if (activeJob) void pollEvaluationJob(main, user, activeJob.id);
}

async function pollEvaluationJob(main, user, jobId) {
  const id = String(jobId);
  if (activeEvaluationPolls.has(id)) return;
  activeEvaluationPolls.add(id);
  try {
    while (main.isConnected && document.body.dataset.page === "ml-evaluation") {
      const job = await requestJson(`/ml/evaluation/training/${encodeURIComponent(id)}`);
      const statusNode = main.querySelector("[data-evaluation-job-status]");
      if (statusNode) statusNode.textContent = evaluationStatusLabel(job.status);
      if (job.status === "completed" || job.status === "failed") {
        await load(main, user);
        return;
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1000));
    }
  } catch (error) {
    const errorNode = main.querySelector(".mleval-evaluation-training-error");
    if (errorNode) {
      errorNode.textContent = error.message || "Training status could not be refreshed.";
      errorNode.hidden = false;
    }
  } finally {
    activeEvaluationPolls.delete(id);
  }
}

const targetLabels = {
  barangay_risk: "Barangay risk",
  severity: "Severity",
  response_time: "Response time",
  weather_analysis: "Weather analysis",
};

function fmt(value, digits = 2) {
  if (value == null || value === "" || (typeof value === "string" && value.toLowerCase().startsWith("not computable"))) return "—";
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(digits).replace(/^-/, "−") : "—";
}

function fmtSigned(value, digits = 2) {
  return fmt(value, digits).replace(/^-/, "−");
}

function tableValue(value) {
  return value === "—" ? '<span class="mleval-dash">—</span>' : escapeHtml(String(value));
}

function readinessProgress(target) {
  const gate = target.gate || {};
  let current = 0;
  let required = 0;
  if (gate.positive_barangay_months || gate.positive_barangay_period_events) {
    current = target.current.positive_barangay_months ?? target.current.positive_barangay_period_events;
    required = gate.positive_barangay_months ?? gate.positive_barangay_period_events;
  } else if (gate.rows_per_modelled_class) {
    required = gate.rows_per_modelled_class;
    const values = Object.values(target.current || {}).map(Number).filter(Number.isFinite);
    current = values.length ? Math.min(...values) : 0;
  } else if (gate.non_mock_rows) {
    current = target.current.non_mock_rows;
    required = gate.non_mock_rows;
  } else if (gate.incidents_with_coordinates_and_dates) {
    current = target.current.incidents_with_coordinates_and_dates;
    required = gate.incidents_with_coordinates_and_dates;
  }
  const percent = required ? Math.min(100, (current / required) * 100) : 0;
  return { current, required, percent };
}

function statusKind(status) {
  const normalized = String(status || "").trim().toLowerCase();
  if ([
    "completed",
    "passed",
    "approved",
    "better than baseline",
    "beats baseline",
  ].includes(normalized)) return "success";
  if (["failed", "worse than baseline"].includes(normalized)) return "danger";
  if (normalized === "warning" || normalized === "warnings") return "warning";
  return "neutral";
}

function statusPill(status) {
  const label = String(status || "Unknown");
  const displayLabel = label.toLowerCase() === "no better than baseline"
    ? "Does not beat baseline"
    : `${label.charAt(0).toUpperCase()}${label.slice(1).toLowerCase()}`;
  return `<span class="ui-neutral-pill mleval-status-pill is-${statusKind(displayLabel)}"><i aria-hidden="true"></i>${escapeHtml(displayLabel)}</span>`;
}

function formatPageDate(value, includeTime = false) {
  if (!value) return "—";
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return "—";
  const dateParts = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "Asia/Manila",
  }).formatToParts(date);
  const datePart = (type) => dateParts.find((part) => part.type === type)?.value || "";
  const dateText = `${datePart("day")} ${datePart("month")} ${datePart("year")}`;
  if (!includeTime) return dateText;
  const timeText = new Intl.DateTimeFormat("en-PH", {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
    timeZone: "Asia/Manila",
  }).format(date);
  return `${dateText}, ${timeText}`;
}

function formatMode(value) {
  if (!value) return "—";
  return String(value).charAt(0).toUpperCase() + String(value).slice(1).toLowerCase();
}

function emptyStateMarkup(title, detail, icon = "info") {
  return `<div class="mleval-empty-state">${createEmptyState(title, detail, icon).outerHTML}</div>`;
}

function errorStateMarkup(title, message, retry = false) {
  return `<div class="mleval-error-state" role="alert"><span class="mleval-error-icon" aria-hidden="true">${iconSvg("alert", 16)}</span><div><strong>${escapeHtml(title)}</strong><p>${escapeHtml(message)}</p></div>${retry ? '<button type="button" class="button button-primary" data-retry>Retry</button>' : ""}</div>`;
}

function readinessCard(key, target) {
  const progress = readinessProgress(target);
  const displayCount = (value) => value == null || value === "" || !Number.isFinite(Number(value))
    ? tableValue("—")
    : escapeHtml(String(value));
  const displayPercent = Number.isFinite(progress.percent) ? progress.percent : 0;
  const reasons = splitReadinessReason(target.reason);
  const reason = reasons.length
    ? `${reasons.join("; ").replace(/[.;]+$/, "")}.`
    : "Readiness requirement unavailable.";
  return `<article class="surface-card ml-readiness-card">
    <div class="ml-readiness-heading mleval-readiness-heading"><strong class="mleval-readiness-gate-name">${escapeHtml(targetLabels[key])}</strong>${statusPill(target.passed ? "Passed" : "Locked")}</div>
    <div class="ml-readiness-progress mleval-readiness-progress">
      <strong>${displayCount(progress.current)} <span>/ ${displayCount(progress.required)}</span></strong>
      <div class="dna-track" role="progressbar" aria-label="${escapeHtml(targetLabels[key])} readiness" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${displayPercent}"><i class="${target.passed ? "is-passed" : ""}" style="width:${displayPercent}%"></i></div>
    </div>
    <p class="mleval-readiness-reason">${escapeHtml(reason)}</p>
  </article>`;
}

async function fetchReadiness() {
  return requestJson("/ml/readiness");
}

async function fetchRuns() {
  return requestJson("/ml/runs");
}

async function fetchVersions() {
  return requestJson("/ml/versions");
}

async function approveVersion(id, acknowledgeNotBeatingBaseline = false) {
  return requestJson(`/ml/versions/${encodeURIComponent(id)}/approve`, {
    method: "POST",
    body: JSON.stringify({
      acknowledge_not_beating_baseline: acknowledgeNotBeatingBaseline,
    }),
  });
}

async function retireVersion(id) {
  return requestJson(`/ml/versions/${encodeURIComponent(id)}/retire`, { method: "POST", body: "{}" });
}

function showError(main, retry, error) {
  const message = error?.payload?.error?.message
    || (error?.status === 503 ? "ML tables are not migrated; run scripts/migrate.py" : "ML workbench data could not be loaded.");
  main.innerHTML = `<div class="phase3-page ml-page">${errorStateMarkup("Unable to load ML evaluation", message, true)}</div>`;
  main.querySelector("[data-retry]").addEventListener("click", retry);
}

function summaryRow(run) {
  const rowCounts = run.row_counts || {};
  const testRows = rowCounts.test || {};
  const rows = testRows.rows ?? rowCounts.rows ?? rowCounts.incidents ?? "—";
  const positives = testRows.positive_count;
  const formattedRows = Number.isFinite(Number(rows)) ? Number(rows).toLocaleString("en-US") : String(rows);
  const formattedPositives = positives == null
    ? "Test set"
    : Number.isFinite(Number(positives))
      ? `${Number(positives).toLocaleString("en-US")} positives`
      : String(positives);
  const card = run.model_card || {};
  const training = card.training_date_range || {};
  const test = card.test_set || {};
  const dataWindow = training.target_month_start
    ? `Train ${String(training.target_month_start).slice(0, 4)}–${String(training.target_month_end || "2023").slice(0, 4)}, test ${String(test.target_month_start || "2024").slice(0, 4)}–${String(test.target_month_end || "2025").slice(0, 4)}`
    : run.params?.window
      ? `${run.params.window} days`
      : "Not recorded";
  return `<div class="ml-run-summary" aria-label="Run summary">
    <article class="mleval-summary-tile trend-kpi"><small>Target</small><strong>${escapeHtml(targetLabels[run.target] || run.target)}</strong></article>
    <article class="mleval-summary-tile trend-kpi"><small>Mode</small><strong>${escapeHtml(formatMode(run.mode))}</strong></article>
    <article class="mleval-summary-tile trend-kpi"><small>Test rows</small><strong>${tableValue(formattedRows)}</strong><span>${escapeHtml(formattedPositives)}</span></article>
    <article class="mleval-summary-tile trend-kpi"><small>Data window</small><strong>${escapeHtml(dataWindow)}</strong></article>
  </div>`;
}

function metricLabel(key) {
  const knownLabels = {
    pr_auc: "PR-AUC",
    roc_auc: "ROC AUC",
    average_precision: "Average precision",
    brier_score: "Brier score",
    top_5_precision_per_month: "Top-5 precision per month",
    top_5_recall_per_month: "Top-5 recall per month",
    top_10_precision_per_month: "Top-10 precision per month",
    top_10_recall_per_month: "Top-10 recall per month",
    top_5_percent_precision: "Top 5% precision",
    top_5_percent_recall: "Top 5% recall",
    balanced_accuracy: "Balanced accuracy",
    macro_f1: "Macro F1",
    mae: "MAE",
    rmse: "RMSE",
    temp_max: "Maximum temperature",
    humidity_mean: "Mean humidity",
    precipitation_sum: "Precipitation",
    wind_max: "Maximum wind",
    conditions_count: "Conditions met",
  };
  if (knownLabels[key]) return knownLabels[key];
  const words = String(key).replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function metricReason(value) {
  if (typeof value === "string" && /^not computable\b/i.test(value)) {
    return value.replace(/^not computable\s*:?\s*/i, "").trim() || "The metric could not be computed.";
  }
  if (value && typeof value === "object" && typeof value.reason === "string") {
    return value.reason.trim();
  }
  return "";
}

function numericValue(value) {
  if (value == null || value === "" || metricReason(value)) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function formatConfidenceInterval(value) {
  if (!Array.isArray(value) || value.length < 2) return "—";
  const lower = numericValue(value[0]);
  const upper = numericValue(value[1]);
  return lower == null || upper == null ? "—" : `${fmtSigned(lower, 4)} to ${fmtSigned(upper, 4)}`;
}

function metricStatusBanner(reason) {
  if (!reason) return "";
  const cleanReason = reason.replace(/[.!?]+$/, "");
  return `<div class="mleval-metrics-status" role="status">${iconSvg("info", 14)}<span>Metrics not computable: ${escapeHtml(cleanReason)}.</span></div>`;
}

function baselineMetricValue(baseline, key) {
  let value = null;
  for (const set of Object.values(baseline)) {
    if (set && typeof set === "object" && key in set) value = set[key];
  }
  return value;
}

function metricDifference(run, metrics, key, modelValue, baselineValue) {
  const model = numericValue(modelValue);
  const baseline = numericValue(baselineValue);
  if (model == null || baseline == null) return "—";
  const isErrorMetric = run.target === "response_time" && ["mae", "rmse"].includes(key);
  const difference = isErrorMetric ? baseline - model : model - baseline;
  const interval = key === "mae" ? metrics.mae_ci95_baseline_minus_model : metrics[`${key}_ci95`];
  const formattedInterval = formatConfidenceInterval(interval);
  return formattedInterval === "—"
    ? fmtSigned(difference, 4)
    : `${fmtSigned(difference, 4)} (${formattedInterval})`;
}

function metricsTable(run) {
  const metrics = run.metrics?.summary || run.metrics || {};
  if (run.target === "weather_analysis") {
    const entries = ["temp_max", "humidity_mean", "precipitation_sum", "wind_max", "conditions_count"];
    const rows = entries.map((key) => {
      const item = metrics[key];
      if (!item) return "";
      const ci = formatConfidenceInterval(item.ci95);
      const name = item.name || metricLabel(key);
      return `<tr><td data-label="Measure"><b>${escapeHtml(name)}</b><small>${escapeHtml(key)}</small></td><td class="numeric-cell" data-label="Incident mean">${tableValue(fmt(item.incident_mean))}</td><td class="numeric-cell" data-label="Control mean">${tableValue(fmt(item.control_mean))}</td><td class="numeric-cell" data-label="Difference">${tableValue(fmt(item.difference))}</td><td class="numeric-cell" data-label="95% CI">${tableValue(ci)}</td><td class="numeric-cell" data-label="p-value">${tableValue(fmt(item.permutation_p_value))}</td><td data-label="Verdict">${statusPill(item.verdict || "No detectable difference")}</td></tr>`;
    }).join("");
    const reason = entries.map((key) => {
      const item = metrics[key];
      return item && (metricReason(item.incident_mean) || metricReason(item.control_mean) || metricReason(item.difference));
    }).find(Boolean);
    return `${metricStatusBanner(reason)}<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table ml-metrics-table mleval-metrics-table mleval-weather-measures-table"><caption>Weather analysis measures</caption><thead><tr><th scope="col">Measure</th><th scope="col" class="numeric-cell">Incident mean</th><th scope="col" class="numeric-cell">Control mean</th><th scope="col" class="numeric-cell">Difference</th><th scope="col" class="numeric-cell">95% CI</th><th scope="col" class="numeric-cell">p-value</th><th scope="col">Verdict</th></tr></thead><tbody>${rows || '<tr><td colspan="7"><span class="mleval-dash">—</span></td></tr>'}</tbody></table></div>`;
  }
  if (Array.isArray(metrics)) {
    const selectedModel = run.params?.selected_model;
    const selected = metrics.find(
      (row) => row.model === selectedModel,
    ) || metrics.find((row) => row.model !== "baseline");
    const baseline = metrics.find((row) => row.model === "baseline");
    const entries = [
      "pr_auc",
      "roc_auc",
      "brier_score",
      "top_5_precision_per_month",
      "top_5_recall_per_month",
      "top_10_precision_per_month",
      "top_10_recall_per_month",
    ];
    const rows = entries.map((key) => {
      const model = numericValue(selected?.[key]);
      const baselineNumber = numericValue(baseline?.[key]);
      const lowerIsBetter = key === "brier_score";
      const difference = model == null || baselineNumber == null
        ? "—"
        : lowerIsBetter
          ? baselineNumber - model
          : model - baselineNumber;
      const paired = run.model_card?.paired_bootstrap;
      const interval = key === "pr_auc"
        ? paired
          ? [paired.ci95_low, paired.ci95_high]
          : null
        : null;
      const verdict = metricVerdict(model, baselineNumber, {
        lowerIsBetter,
        interval,
      });
      const differenceText = formatMetricDifference(
        difference === "—" ? null : difference,
        interval,
        4,
      );
      return `<tr><td data-label="Metric"><b title="${escapeHtml(key)}">${escapeHtml(metricLabel(key))}</b></td><td class="numeric-cell" data-label="Model">${tableValue(model == null ? "—" : fmt(model, 4))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(baselineNumber == null ? "—" : fmt(baselineNumber, 4))}</td><td class="numeric-cell" data-label="Difference (95% CI)">${tableValue(differenceText)}</td><td data-label="Verdict"><div class="mleval-verdict">${statusPill(verdict)}</div></td></tr>`;
    }).join("");
    return `<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table ml-metrics-table mleval-metrics-table mleval-standard-metrics-table"><thead><tr><th scope="col">Metric</th><th scope="col" class="numeric-cell">Model</th><th scope="col" class="numeric-cell">Baseline</th><th scope="col" class="numeric-cell">Difference (95% CI)</th><th scope="col">Verdict</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  const baseline = run.baseline_metrics || {};
  const entries = Object.entries(metrics).filter(([key]) => key !== "confusion_matrix"
    && key !== "per_class_counts"
    && !key.startsWith("test_")
    && !key.endsWith("_ci95_baseline_minus_model")
    && !key.endsWith("_ci95"));
  const reason = entries.map(([, value]) => metricReason(value)).find(Boolean);
  const rows = entries.map(([key, value]) => {
    const baselineValue = baselineMetricValue(baseline, key);
    const reasonForRow = metricReason(value) || metricReason(baselineValue);
    const model = numericValue(value);
    const baselineNumber = numericValue(baselineValue);
    const verdict = reasonForRow || model == null || baselineNumber == null
      ? "Not computable"
      : (run.beats_baseline ?? run.metrics?.beats_baseline ?? run.model_card?.beats_baseline) === true
        ? "Beats baseline"
        : "No better than baseline";
    const detail = reasonForRow || (verdict === "Not computable"
      ? "Baseline comparison is not available."
      : "Compared with the baseline.");
    return `<tr><td data-label="Metric"><b>${escapeHtml(metricLabel(key))}</b><small>${escapeHtml(key)}</small></td><td class="numeric-cell" data-label="Model">${tableValue(model == null ? "—" : fmt(model))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(baselineNumber == null ? "—" : fmt(baselineNumber))}</td><td class="numeric-cell" data-label="Difference (95% CI)">${tableValue(metricDifference(run, metrics, key, value, baselineValue))}</td><td data-label="Verdict"><div class="mleval-verdict">${statusPill(verdict)}<small>${escapeHtml(detail)}</small></div></td></tr>`;
  }).join("");
  return `${metricStatusBanner(reason)}<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table ml-metrics-table mleval-metrics-table mleval-standard-metrics-table"><caption>Experiment metrics</caption><thead><tr><th scope="col">Metric</th><th scope="col" class="numeric-cell">Model</th><th scope="col" class="numeric-cell">Baseline</th><th scope="col" class="numeric-cell">Difference (95% CI)</th><th scope="col">Verdict</th></tr></thead><tbody>${rows || '<tr><td colspan="5"><span class="mleval-dash">—</span></td></tr>'}</tbody></table></div>`;
}

function featureImportance(run) {
  const items = run.feature_importance;
  if (Array.isArray(items)) {
    const selectedModel = run.params?.selected_model || "random_forest";
    const entries = featureImportanceRows(items, selectedModel, 15);
    if (!entries.length) {
      return emptyStateMarkup(
        "No test permutation importance",
        "The selected model's test permutation importance is unavailable.",
        "chart",
      );
    }
    const max = Math.max(...entries.map((row) => Math.abs(row.value)), Number.EPSILON);
    return `<div class="ml-feature-list">${entries.map((row) => {
      const value = fmtSigned(row.value, 4);
      return `<div class="ml-component-row mleval-feature-row"><code class="mleval-feature-label" title="${escapeHtml(row.feature)}">${escapeHtml(row.feature)}</code>${divergingBarMarkup(row.value, max, { ariaLabel: `${row.feature} importance ${row.value}` })}<b>${row.value > 0 ? "+" : ""}${value} ± ${fmt(row.std, 4)}</b></div>`;
    }).join("")}</div>`;
  }
  const objectItems = items || {};
  const entries = Object.entries(objectItems);
  if (!entries.length) {
    return emptyStateMarkup(
      "No feature importance",
      "Not available for this run.",
      "chart",
    );
  }
  const max = Math.max(...entries.map(([, value]) => Math.abs(Number(value) || 0)), Number.EPSILON);
  return `<div class="ml-feature-list">${entries.map(([label, value]) => {
    const number = Number(value) || 0;
    return `<div class="ml-component-row mleval-feature-row"><code class="mleval-feature-label" title="${escapeHtml(label)}">${escapeHtml(label)}</code>${divergingBarMarkup(number, max, { ariaLabel: `${label} importance ${number}` })}<b>${number > 0 ? "+" : ""}${fmtSigned(number, 4)}</b></div>`;
  }).join("")}</div>`;
}

async function weatherChart(run) {
  const canvas = document.querySelector(".ml-weather-chart");
  if (!canvas) return;
  const summary = run.metrics?.summary;
  if (!summary) return;
  const names = ["Temperature", "Humidity", "Rain", "Wind"];
  const keys = ["temp_max", "humidity_mean", "precipitation_sum", "wind_max"];
  const incident = keys.map((key) => summary[key]?.incident_mean ?? 0);
  const control = keys.map((key) => summary[key]?.control_mean ?? 0);
  const Chart = await loadChartJs();
  canvas.chartInstance?.destroy?.();
  const chart = new Chart(canvas, {
    type: "bar",
    data: { labels: names, datasets: [{ label: "Incident days", data: incident, backgroundColor: chartColors.brandAccent, borderRadius: 4 }, { label: "Control days", data: control, backgroundColor: chartColors.grid, borderRadius: 4 }] },
    options: { ...chartBaseOptions, responsive: true, maintainAspectRatio: false, scales: { x: { ...chartBaseOptions.scales.x, grid: { display: false } }, y: { ...chartBaseOptions.scales.y, beginAtZero: true, ticks: { ...chartBaseOptions.scales.y.ticks, precision: 0 } } } },
  });
  canvas.chartInstance = chart;
  describeChart(canvas, "Incident-day versus control-day means", names.map((name, index) => `${name}: incident ${incident[index]}, control ${control[index]}`).join("; "));
}

function confusionMatrix(run) {
  const matrix = run.metrics?.confusion_matrix;
  if (!Array.isArray(matrix)) {
    return emptyStateMarkup("No confusion matrix", "Not available until a metric can be computed.", "chart");
  }
  return `<div class="ml-confusion" role="table" aria-label="Confusion matrix">${matrix.map((row, actual) => row.map((value, predicted) => `<span class="${actual === predicted ? "matrix-correct" : "matrix-error"}" role="cell"><b>${value}</b><small>Actual ${actual + 1} / Predicted ${predicted + 1}</small></span>`).join("")).join("")}</div>`;
}

function perIncidentTable(run) {
  const rows = run.metrics?.per_incident || [];
  if (!rows.length) return '<p class="ranking-subtext">No per-incident weather rows are available.</p>';
  let page = 1;
  let pageSize = 10;
  const paint = (container) => {
    const pages = Math.max(1, Math.ceil(rows.length / pageSize));
    page = Math.min(page, pages);
    const slice = rows.slice((page - 1) * pageSize, page * pageSize);
    container.innerHTML = `<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table mleval-metrics-table mleval-per-incident-table"><caption>Weather-linked incident rows</caption><thead><tr><th scope="col">Incident</th><th scope="col">Barangay</th><th scope="col">Date</th><th scope="col" class="numeric-cell">Temp °C</th><th scope="col" class="numeric-cell">Humidity %</th><th scope="col" class="numeric-cell">Rain mm</th><th scope="col" class="numeric-cell">Wind km/h</th><th scope="col">Conditions</th></tr></thead><tbody>${slice.map((row) => `<tr><td data-label="Incident"><b>${escapeHtml(row.incident_id || "—")}</b></td><td data-label="Barangay">${escapeHtml(row.barangay || "—")}</td><td data-label="Date">${escapeHtml(formatPageDate(row.date))}</td><td class="numeric-cell" data-label="Temp °C">${tableValue(fmt(row.temp_max))}</td><td class="numeric-cell" data-label="Humidity %">${tableValue(fmt(row.humidity_mean))}</td><td class="numeric-cell" data-label="Rain mm">${tableValue(fmt(row.precipitation_sum))}</td><td class="numeric-cell" data-label="Wind km/h">${tableValue(fmt(row.wind_max))}</td><td data-label="Conditions">${tableValue(Array.isArray(row.conditions_met) ? row.conditions_met.join(", ") || "None" : "—")}</td></tr>`).join("")}</tbody></table></div><footer class="incident-pagination"><small>Showing ${(page - 1) * pageSize + 1}-${Math.min(page * pageSize, rows.length)} of ${rows.length}</small><label>Rows <select class="incident-page-size ui-form-control" aria-label="Rows per page">${[10,25,50].map((size) => `<option value="${size}" ${size === pageSize ? "selected" : ""}>${size}</option>`).join("")}</select></label><div><button type="button" class="button button-secondary mleval-page-button" data-page="${Math.max(1, page - 1)}" aria-label="Previous page" title="${page <= 1 ? "No previous page" : "Previous page"}" ${page <= 1 ? "disabled" : ""}>${iconSvg("chevronLeft", 14)}</button><span>Page ${page} of ${pages}</span><button type="button" class="button button-secondary mleval-page-button" data-page="${Math.min(pages, page + 1)}" aria-label="Next page" title="${page >= pages ? "No next page" : "Next page"}" ${page >= pages ? "disabled" : ""}>${iconSvg("chevronRight", 14)}</button></div></footer>`;
    container.querySelector(".incident-page-size")?.addEventListener("change", (event) => { pageSize = Number(event.target.value); page = 1; paint(container); });
    container.querySelectorAll("[data-page]").forEach((button) => button.addEventListener("click", () => { page = Number(button.dataset.page); paint(container); }));
  };
  const container = document.createElement("div");
  container.className = "ml-weather-table";
  paint(container);
  return container;
}

function renderRunResults(main, run, approvedVersion) {
  const content = main.querySelector(".ml-results-content");
  const featureLayout = main.querySelector(".mleval-feature-layout");
  const featureContent = main.querySelector(".mleval-feature-content");
  const permutationContent = main.querySelector(".mleval-permutation-content");
  if (!run) {
    content.innerHTML = emptyStateMarkup("No run selected", "Choose a run from history or start an experiment.", "chart");
    featureLayout.hidden = true;
    return;
  }
  const hasConfusionMatrix = Array.isArray(run.metrics?.confusion_matrix);
  const hasPairedImage =
    approvedVersion
    && String(approvedVersion.run_id) === String(run.id)
    && run.model_card?.feature_list;
  content.innerHTML = `<div class="ui-notice mleval-evaluation-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">${evaluationNotice}</p></div>${summaryRow(run)}${metricsTable(run)}
    ${hasConfusionMatrix ? `<section class="mleval-analysis-group" aria-labelledby="mleval-matrix-title">
        <h3 id="mleval-matrix-title">Classification results</h3>
        ${confusionMatrix(run)}
      </section>` : ""}
    ${run.target === "weather_analysis" ? `<section class="mleval-analysis-group ml-weather-section" aria-labelledby="mleval-weather-title"><h3 id="mleval-weather-title">Incident vs control</h3><p class="ranking-subtext">n=${run.row_counts?.incidents ?? run.row_counts?.incident_days ?? 20}; low statistical power</p><div class="ml-weather-chart-wrap"><canvas class="ml-weather-chart" role="img" aria-label="Incident-day versus control-day means"></canvas></div></section>` : ""}
    ${run.target === "weather_analysis" ? '<section class="mleval-analysis-group" aria-labelledby="mleval-incident-table-title"><h3 id="mleval-incident-table-title">Weather-linked incident rows</h3><div class="mleval-per-incident-host"></div></section>' : ""}`;
  if (run.target === "weather_analysis") {
    const table = perIncidentTable(run);
    content.querySelector(".mleval-per-incident-host").replaceWith(table);
  }
  featureLayout.hidden = false;
  featureContent.innerHTML = featureImportance(run);
  permutationContent.innerHTML = hasPairedImage
    ? `<figure class="mleval-permutation-figure"><div class="mleval-permutation-frame">
        <span class="mleval-image-skeleton" aria-hidden="true"></span>
        <img src="${mlReportImageUrl("feature_importance.png")}" alt="Permutation importance for the selected model">
        <span class="mleval-image-unavailable">Image not available</span>
      </div></figure>`
    : emptyStateMarkup("No permutation importance image", "Not available for the selected run.", "chart");
  const imageFrame = permutationContent.querySelector(".mleval-permutation-frame");
  const image = imageFrame?.querySelector("img");
  if (image && imageFrame) {
    const markLoaded = () => imageFrame.classList.add("is-loaded");
    const markFailed = () => {
      imageFrame.classList.add("is-failed");
      const reportImageLink = main.querySelector(".mleval-report-image-link");
      if (reportImageLink) {
        reportImageLink.classList.add("is-failed");
        reportImageLink.setAttribute("aria-label", "Permutation importance image not available. View test-set feature importance.");
        reportImageLink.innerHTML = `<span aria-hidden="true">${iconSvg("chart", 18)}</span><strong>Image not available</strong><small>View test-set feature importance</small>`;
      }
    };
    image.addEventListener("load", markLoaded, { once: true });
    image.addEventListener("error", markFailed, { once: true });
    if (image.complete) {
      if (image.naturalWidth) markLoaded();
      else markFailed();
    }
  }
  if (run.target === "weather_analysis") void weatherChart(run);
}

function improvementModelCardMarkup(version) {
  const card = version.model_card || {};
  const sections = version.model_card_sections || {};
  const metrics = version.run_metrics || [];
  const selected = metrics.find((row) => row.model === card.best_model);
  const baseline = metrics.find((row) => row.model === "baseline");
  const ci = (row, key) => {
    const low = row?.[`${key}_ci95_low`];
    const high = row?.[`${key}_ci95_high`];
    return low == null || high == null
      ? "—"
      : `${fmt(low, 4)}–${fmt(high, 4)}`;
  };
  const paired = card.paired_bootstrap || {};
  const split = card.training_date_range || {};
  const test = card.test_set || {};
  const limitations = splitLimitations(
    card.known_limitations?.join(" - ")
      || sections.limitations
      || "",
  );
  const acknowledgment = card.approval_acknowledgment || "";
  const featureChips = (card.feature_list || [])
    .map((feature) => `<li><code>${escapeHtml(feature)}</code></li>`)
    .join("");
  return `<div class="mleval-model-card-content">
    <span class="eyebrow">MODEL CARD</span>
    ${acknowledgment
      ? `<div class="ui-notice mleval-model-card-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">${escapeHtml(acknowledgment)}</p></div>`
      : ""}
    <dl>
    <dt>Purpose</dt><dd>Predicts the probability that a barangay has at least one recorded fire incident in the next calendar month.</dd>
    <dt>Data source and provenance</dt><dd>${escapeHtml(sections.data_source_and_provenance || "BFP-source incident data; unknown, unresolved, inferred, and mock/provenance-marked labels are excluded.")}</dd>
    <dt>Features used</dt><dd><ul class="mleval-feature-chips">${featureChips || "<li>—</li>"}</ul></dd>
    <dt>Split</dt><dd>${escapeHtml(`Train ${split.target_month_start || "2017-01"}–${split.target_month_end || "2023-12"}; rolling-origin CV target years 2019–2023; test ${test.target_month_start || "2024-01"}–${test.target_month_end || "2025-12"}`)}</dd>
    <dt>Calibration</dt><dd>${escapeHtml(card.selected_calibration_method || "—")} · ${escapeHtml(card.selected_class_weight || "—")} class weighting</dd>
    <dt>Test metrics vs baseline</dt><dd><div class="incident-table-scroll mleval-table-scroll"><table class="incident-table ml-model-card-metrics"><thead><tr><th scope="col">Metric</th><th scope="col">Selected model</th><th scope="col">Baseline</th></tr></thead><tbody>
      <tr><td data-label="Metric">PR-AUC (95% CI)</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.pr_auc, 4))} (${tableValue(ci(selected, "pr_auc"))})</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.pr_auc, 4))} (${tableValue(ci(baseline, "pr_auc"))})</td></tr>
      <tr><td data-label="Metric">ROC-AUC (95% CI)</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.roc_auc, 4))} (${tableValue(ci(selected, "roc_auc"))})</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.roc_auc, 4))} (${tableValue(ci(baseline, "roc_auc"))})</td></tr>
      <tr><td data-label="Metric">Brier</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.brier_score, 4))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.brier_score, 4))}</td></tr>
    </tbody></table></div></dd>
    <dt>Paired bootstrap difference</dt><dd>${escapeHtml(`PR-AUC difference ${fmt(paired.difference, 4)}; 95% CI ${fmt(paired.ci95_low, 4)}–${fmt(paired.ci95_high, 4)}; excludes zero: ${paired.ci95_excludes_zero === true ? "yes" : "no"}`)}</dd>
    <dt>Limitations</dt><dd><ul class="mleval-model-card-limitations">${limitations.map((item) => `<li>${escapeHtml(item)}</li>`).join("") || "<li>Approximately 1% positive rate; recorded-incident bias; city-level weather; small test set.</li>"}</ul></dd>
    <dt>Intended use</dt><dd>Academic decision support only; not an operational fire forecast.</dd>
    <dt>Academic acknowledgment</dt><dd>${escapeHtml(acknowledgment || "—")}</dd>
    </dl>
  </div>`;
}

function modelCardModal(version) {
  const card = version.model_card || {};
  const content = document.createElement("div");
  content.className = "ml-model-card";
  content.innerHTML = `<div class="ui-notice mleval-model-card-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">${evaluationNotice}</p></div>${card.feature_list
    ? improvementModelCardMarkup(version)
    : `<dl>
    <dt>Purpose</dt><dd>${escapeHtml(card.purpose || "Experimental model evaluation")}</dd>
    <dt>Target</dt><dd>${escapeHtml(card.target || "—")}</dd>
    <dt>Data used</dt><dd>${escapeHtml(JSON.stringify(card.row_counts || {}))}</dd>
    <dt>Features used</dt><dd>${escapeHtml((card.features_used || []).join(", ") || "—")}</dd>
    <dt>Features excluded</dt><dd>${escapeHtml((card.features_excluded || []).join(", ") || "None")}</dd>
    <dt>Split</dt><dd>${escapeHtml(card.split || "—")}</dd>
    <dt>Metrics versus baseline</dt><dd>${escapeHtml(JSON.stringify(card.metrics || {}))}<br>${escapeHtml(JSON.stringify(card.baseline_metrics || {}))}</dd>
    <dt>Limitations</dt><dd>${escapeHtml((card.known_limitations || []).join("; ") || "—")}</dd>
    <dt>Evaluation date</dt><dd>${escapeHtml(formatPageDate(card.evaluation_date))}</dd>
  </dl>`}`;
  const footer = document.createElement("footer");
  footer.className = "dialog-actions";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Done</button>';
  openModal({
    title: "Model card",
    subtitle: version.version,
    subtitle: "Model card",
    content,
    footer,
    initialFocus: ".modal-panel",
  });
}

function approvalModal(version, main, user) {
  const card = version.model_card || {};
  const metrics = Array.isArray(card.metrics) ? card.metrics : [];
  const selected = metrics.find((row) => row.model === card.best_model);
  const baseline = metrics.find((row) => row.model === "baseline");
  const content = document.createElement("div");
  content.className = "ml-approval-dialog";
  content.innerHTML = `<p>This model does not outperform the historical-rate baseline.</p>
    <table class="incident-table ml-approval-metrics"><thead><tr><th scope="col">Metric</th><th scope="col">Selected model</th><th scope="col">Baseline</th></tr></thead><tbody>
      <tr><td data-label="Metric">PR-AUC</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.pr_auc, 4))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.pr_auc, 4))}</td></tr>
      <tr><td data-label="Metric">ROC-AUC</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.roc_auc, 4))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.roc_auc, 4))}</td></tr>
      <tr><td data-label="Metric">Brier</td><td class="numeric-cell" data-label="Selected model">${tableValue(fmt(selected?.brier_score, 4))}</td><td class="numeric-cell" data-label="Baseline">${tableValue(fmt(baseline?.brier_score, 4))}</td></tr>
    </tbody></table>
    <label class="ml-approval-checkbox"><input type="checkbox" id="ml-academic-ack"><span>I acknowledge this model does not outperform the baseline and is approved for academic demonstration only</span></label>
    <p class="ml-approval-error" role="alert" hidden></p>`;
  const footer = document.createElement("footer");
  footer.className = "dialog-actions";
  footer.innerHTML = '<button type="button" class="button button-secondary overlay-cancel">Cancel</button><button type="button" class="button button-primary" data-approve-academic>Approve</button>';
  const close = openOverlay({
    title: "Approve academic-demonstration model?",
    subtitle: "This approval is allowed only with explicit acknowledgment.",
    kind: "confirm",
    content,
    footer,
    initialFocus: "#ml-academic-ack",
  });
  footer.querySelector("[data-approve-academic]").addEventListener("click", async () => {
    const acknowledged = content.querySelector("#ml-academic-ack").checked;
    if (!acknowledged) {
      document.dispatchEvent(new CustomEvent("app:toast", {
        detail: { message: "Tick the acknowledgment checkbox to approve.", type: "error" },
      }));
      return;
    }
    try {
      await approveVersion(version.id, true);
      close();
      await load(main, user);
    } catch (error) {
      const errorElement = content.querySelector(".ml-approval-error");
      errorElement.hidden = false;
      errorElement.textContent =
        error?.payload?.error?.message
        || error.message
        || "The model version could not be approved.";
      document.dispatchEvent(new CustomEvent("app:toast", {
        detail: {
          message: errorElement.textContent,
          type: "error",
        },
      }));
    }
  });
}

function renderVersions(main, user, versions) {
  const content = main.querySelector(".ml-versions-content");
  if (!versions.length) {
    content.innerHTML = emptyStateMarkup("No model versions yet", "Full runs unlock when data readiness passes.", "layers");
    return;
  }
  content.innerHTML = `<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table mleval-metrics-table mleval-version-table" aria-label="Available model versions"><thead><tr><th scope="col">Version</th><th scope="col">Target</th><th scope="col">Mode</th><th scope="col">Status</th><th scope="col">Run date</th><th scope="col">Baseline</th><th scope="col">Actions</th></tr></thead><tbody>${versions.map((version) => {
    const card = version.model_card || {};
    const acknowledgment = card.approval_acknowledgment;
    const baselineLabel = modelVersionBaselineLabel(card);
    const secondaryActions = `${user.role === "admin" && version.status === "draft" ? `<button type="button" data-approve="${escapeHtml(version.id)}">Approve</button>` : ""}${user.role === "admin" && version.status !== "retired" ? `<button type="button" data-retire="${escapeHtml(version.id)}">Retire</button>` : ""}`;
    return `<tr><td data-label="Version"><span class="mleval-version-name" title="${escapeHtml(version.version)}">${escapeHtml(version.version)}</span>${acknowledgment ? `<small class="mleval-version-ack">${escapeHtml(acknowledgment)}</small>` : ""}</td><td data-label="Target">${escapeHtml(targetLabels[version.target] || "—")}</td><td data-label="Mode">${escapeHtml(formatMode(version.mode))}</td><td data-label="Status">${statusPill(version.status)}</td><td data-label="Run date">${escapeHtml(formatPageDate(version.run_created_at || version.created_at, true))}</td><td data-label="Baseline">${baselineLabel === "—" ? tableValue(baselineLabel) : statusPill(baselineLabel)}</td><td data-label="Actions"><div class="mleval-version-actions"><button type="button" class="button button-secondary mleval-view-model-card" data-view-card="${escapeHtml(version.id)}" aria-label="View model card for ${escapeHtml(version.version)}">View model card</button>${secondaryActions ? `<details class="mleval-more-actions"><summary aria-label="Actions for ${escapeHtml(version.version)}" aria-haspopup="menu">${iconSvg("more", 16)}</summary><div class="mleval-more-menu" role="group" aria-label="More actions for ${escapeHtml(version.version)}">${secondaryActions}</div></details>` : ""}</div></td></tr>`;
  }).join("")}</tbody></table></div>`;
  content.querySelectorAll("[data-view-card]").forEach((button) => button.addEventListener("click", () => modelCardModal(versions.find((item) => item.id === button.dataset.viewCard))));
  content.querySelectorAll("[data-approve]").forEach((button) => button.addEventListener("click", () => {
    const version = versions.find((item) => item.id === button.dataset.approve);
    if (version?.model_card?.beats_baseline === false) {
      approvalModal(version, main, user);
      return;
    }
    openConfirm({
      title: "Approve model version?",
      message: "Approved output will appear in the Risk Map as academic decision-support output.",
      confirmLabel: "Approve",
      onConfirm: async () => {
        try { await approveVersion(button.dataset.approve); await load(main, user); }
        catch (error) { document.dispatchEvent(new CustomEvent("app:toast", { detail: { message: error.message, type: "error" } })); }
      },
    });
  }));
  content.querySelectorAll("[data-retire]").forEach((button) => button.addEventListener("click", () => openConfirm({
    title: "Retire model version?",
    message: "This model version will no longer be usable as an approved output.",
    confirmLabel: "Retire",
    onConfirm: async () => {
      try { await retireVersion(button.dataset.retire); await load(main, user); }
      catch (error) { document.dispatchEvent(new CustomEvent("app:toast", { detail: { message: error.message, type: "error" } })); }
    },
  })));
}

function runHistoryMarkup(runs, page = 1, pageSize = 10, selectedRunId = null) {
  if (!runs.length) {
    return emptyStateMarkup("No runs yet", "Run an experiment to see it here.", "activity");
  }
  const paged = paginateRows(runs, page, pageSize);
  const rows = paged.rows.map((run) => {
    const target = targetLabels[run.target] || formatMode(run.target);
    const mode = formatMode(run.mode);
    const date = formatPageDate(run.created_at, true);
    const errorCaption = run.error
      ? `<small class="mleval-history-error">${escapeHtml(run.error)}</small>`
      : "";
    const selected = String(selectedRunId) === String(run.id);
    return `<tr class="mleval-history-row${selected ? " is-selected" : ""}" data-run-id="${escapeHtml(run.id)}" role="row" tabindex="0" aria-selected="${selected}">
      <td data-label="Target">${escapeHtml(target)}</td>
      <td data-label="Mode">${escapeHtml(mode)}</td>
      <td data-label="Status">${statusPill(run.status)}${String(run.status).toLowerCase() === "failed" ? errorCaption : ""}</td>
      <td data-label="Date"><time datetime="${escapeHtml(run.created_at || "")}">${escapeHtml(date)}</time></td>
      <td data-label="Actions"><button type="button" class="ui-text-link mleval-history-view" data-view-results="${escapeHtml(run.id)}" aria-label="View results for ${escapeHtml(target)} run on ${escapeHtml(date)}">View results</button></td>
    </tr>`;
  }).join("");
  const first = (paged.page - 1) * paged.pageSize + 1;
  const last = Math.min(paged.page * paged.pageSize, runs.length);
  return `<div class="incident-table-scroll mleval-table-scroll"><table class="incident-table mleval-metrics-table mleval-history-table" aria-label="Run history"><caption>Run history</caption><thead><tr><th scope="col">Target</th><th scope="col">Mode</th><th scope="col">Status</th><th scope="col">Date</th><th scope="col">Actions</th></tr></thead><tbody>${rows}</tbody></table></div><footer class="incident-pagination mleval-history-pagination"><small>Showing ${first}-${last} of ${runs.length}</small><label>Rows <select class="incident-page-size ui-form-control" aria-label="Rows per page">${[10,25,50].map((size) => `<option value="${size}"${size === paged.pageSize ? " selected" : ""}>${size}</option>`).join("")}</select></label><div><button type="button" class="button button-secondary mleval-page-button" data-history-page="${Math.max(1, paged.page - 1)}" aria-label="Previous page" title="${paged.page <= 1 ? "No previous page" : "Previous page"}"${paged.page <= 1 ? " disabled" : ""}>${iconSvg("chevronLeft", 14)}</button><span>Page ${paged.page} of ${paged.pages}</span><button type="button" class="button button-secondary mleval-page-button" data-history-page="${Math.min(paged.pages, paged.page + 1)}" aria-label="Next page" title="${paged.page >= paged.pages ? "No next page" : "Next page"}"${paged.page >= paged.pages ? " disabled" : ""}>${iconSvg("chevronRight", 14)}</button></div></footer>`;
}

function setSelectedRun(main, runId) {
  main.querySelectorAll("[data-run-id]").forEach((row) => {
    const selected = String(row.dataset.runId) === String(runId);
    row.setAttribute("aria-selected", String(selected));
    row.classList.toggle("is-selected", selected);
  });
}

function readinessStatsMarkup(readiness) {
  const bins = readiness.barangay_incident_bins || {};
  const incidents = Number(readiness.row_count) || 0;
  const barangaysWithIncidents = (Number(bins["1"]) || 0) + (Number(bins["2+"]) || 0);
  const barangayTotal = Object.values(bins).reduce((sum, value) => sum + (Number(value) || 0), 0);
  const dateRange = `${formatPageDate(readiness.date_range?.start)} to ${formatPageDate(readiness.date_range?.end)}`;
  return `<div class="mleval-readiness-stats" aria-label="Dataset summary">
    <article class="mleval-summary-tile trend-kpi"><small>Incidents</small><strong>${incidents} ${incidents === 1 ? "incident" : "incidents"}</strong><span>BFP-source records</span></article>
    <article class="mleval-summary-tile trend-kpi"><small>Date range</small><strong>${escapeHtml(dateRange)}</strong><span>Incident reporting window</span></article>
    <article class="mleval-summary-tile trend-kpi"><small>Barangays covered</small><strong>${barangaysWithIncidents} of ${barangayTotal} barangays</strong><span>Official barangay list</span></article>
  </div>`;
}

function modelEvaluationMarkup(modelInfo, backtest) {
  if (!modelInfo) {
    return `<section class="surface-card mleval-model-evaluation-section" aria-labelledby="ml-model-evaluation-title">
      <header class="mleval-section-heading"><div><h2 id="ml-model-evaluation-title">Model evaluation</h2><p>Run 13 evaluation</p></div></header>
      ${emptyStateMarkup("No model evaluation available", "A model version is required.", "chart")}
    </section>`;
  }
  const metrics = modelInfo.metrics_table || [];
  const cv = modelInfo.cv_summary || [];
  const card = modelInfo.model_card || {};
  const sections = modelInfo.model_card_sections || {};
  const legend = featureSetLegend(metrics);
  const bestValues = {
    pr_auc: Math.max(...metrics.map((row) => numericValue(row.pr_auc)).filter((value) => value != null), Number.NEGATIVE_INFINITY),
    roc_auc: Math.max(...metrics.map((row) => numericValue(row.roc_auc)).filter((value) => value != null), Number.NEGATIVE_INFINITY),
    brier_score: Math.min(...metrics.map((row) => numericValue(row.brier_score)).filter((value) => value != null), Number.POSITIVE_INFINITY),
  };
  const metricCell = (value, best, label) => {
    const number = numericValue(value);
    const content = number == null ? "—" : fmt(number, 4);
    return `<td class="numeric-cell" data-label="${label}">${number != null && number === best ? `<strong class="mleval-best-value">${content}</strong>` : tableValue(content)}</td>`;
  };
  const metricRows = metrics.map((row) => {
    const isBaseline = String(row.model || "").toLowerCase().includes("baseline");
    const ciLow = numericValue(row.pr_auc_ci95_low);
    const ciHigh = numericValue(row.pr_auc_ci95_high);
    const interval = ciLow == null || ciHigh == null
      ? "—"
      : `${fmtSigned(ciLow, 4)}–${fmtSigned(ciHigh, 4)}`;
    return `<tr${isBaseline ? ' class="is-baseline"' : ""}><td data-label="Model">${escapeHtml(row.model)}</td><td data-label="Feature set">${escapeHtml(row.feature_set || "—")}</td>${metricCell(row.pr_auc, bestValues.pr_auc, "PR-AUC")}<td class="numeric-cell" data-label="PR-AUC 95% CI">${tableValue(interval)}</td>${metricCell(row.roc_auc, bestValues.roc_auc, "ROC-AUC")}${metricCell(row.brier_score, bestValues.brier_score, "Brier")}</tr>`;
  }).join("");
  const cvRows = cv.map((row) => `<tr><td data-label="Model">${escapeHtml(row.model)}</td><td data-label="Feature set">${escapeHtml(row.feature_set || "—")}</td><td class="numeric-cell" data-label="Mean PR-AUC">${tableValue(fmt(row.mean_calibrated_pr_auc, 4))}</td><td class="numeric-cell" data-label="Std">${tableValue(fmt(row.std_calibrated_pr_auc, 4))}</td><td class="numeric-cell" data-label="Mean Brier">${tableValue(fmt(row.mean_calibrated_brier, 4))}</td></tr>`).join("");
  const months = backtest?.months || [];
  const monthOptions = months.map((month) => `<option value="${escapeHtml(month.target_month)}">${escapeHtml(month.target_month)}</option>`).join("");
  const selectedMonth = months[0]?.target_month;
  const rateDisplay = (value) => {
    if (value == null || value === "") return tableValue("—");
    const formatted = fmt(Number(value) * 100, 2);
    return formatted === "—" ? tableValue(formatted) : `${formatted}%`;
  };
  const hitCountDisplay = (value) => value == null || value === ""
    ? tableValue("—")
    : escapeHtml(String(value));
  const backtestRows = (month) => {
    const item = months.find((row) => row.target_month === month);
    if (!item) return "";
    return `<div class="mleval-backtest-month"><section class="mleval-backtest-list"><h3>Predicted top 10</h3>${item.predicted_top_10.length ? `<ol>${item.predicted_top_10.map((row) => `<li><span>Brgy. ${escapeHtml(String(row.barangay_id))}</span><strong>${tableValue(fmt(row.probability, 4))}</strong></li>`).join("")}</ol>` : "<p>No predictions available</p>"}</section><section class="mleval-backtest-list"><h3>Actual incidents</h3>${item.actual_incident_barangays.length ? `<ul>${item.actual_incident_barangays.map((id) => `<li>Brgy. ${escapeHtml(String(id))}</li>`).join("")}</ul>` : "<p>None</p>"}<small>Model hits: ${hitCountDisplay(item.model_hit_count)} · Baseline hits: ${hitCountDisplay(item.baseline_hit_count)}</small></section></div>`;
  };
  const limitations = splitLimitations(
    card.known_limitations?.join(" - ") || sections.limitations || "",
  );
  const backtestMarkup = backtest
    ? `<div class="mleval-backtest-overall"><span class="mleval-summary-tile trend-kpi"><small>Model hit rate</small><strong>${rateDisplay(backtest.overall.model_hit_rate)}</strong></span><span class="mleval-summary-tile trend-kpi"><small>Baseline hit rate</small><strong>${rateDisplay(backtest.overall.baseline_hit_rate)}</strong></span></div>${months.length ? `<label class="mleval-backtest-month-label">Month <select class="mleval-backtest-month-select ui-form-control" aria-label="Month">${monthOptions}</select></label><div class="mleval-backtest-content">${backtestRows(selectedMonth)}</div>` : `<div class="mleval-backtest-content">${emptyStateMarkup("No backtest months available", "No monthly results are available.", "chart")}</div>`}`
    : `<div class="ui-notice mleval-backtest-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">No approved model predictions have been generated.</p></div>`;
  return `<div class="mleval-model-evaluation">
    <section class="surface-card mleval-model-evaluation-section" aria-labelledby="ml-model-evaluation-title">
      <header class="mleval-section-heading"><div><h2 id="ml-model-evaluation-title">Model evaluation</h2><p>Run 13 evaluation</p></div></header>
      <div class="ui-notice mleval-evaluation-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">${evaluationNotice} Academic decision-support model. It does not outperform a historical-rate baseline.</p></div>
      <h3 class="mleval-table-subheading">Test metrics vs baseline</h3>
      <div class="incident-table-scroll mleval-table-scroll"><table class="incident-table mleval-metrics-table mleval-evaluation-table" aria-label="Test metrics versus baseline"><caption>Test metrics versus baseline</caption><thead><tr><th scope="col">Model</th><th scope="col">Feature set</th><th scope="col" class="numeric-cell">PR-AUC</th><th scope="col" class="numeric-cell">PR-AUC 95% CI</th><th scope="col" class="numeric-cell">ROC-AUC</th><th scope="col" class="numeric-cell">Brier</th></tr></thead><tbody>${metricRows || '<tr><td colspan="6">No test metrics available.</td></tr>'}</tbody></table></div>
      ${legend.length ? `<p class="mleval-feature-set-legend">${legend.map((item) => `<span><b>${escapeHtml(item.featureSet)}</b> ${escapeHtml(item.description)}</span>`).join(" · ")}</p>` : ""}
      <h3 class="mleval-table-subheading">Rolling-origin CV</h3>
      <div class="incident-table-scroll mleval-table-scroll"><table class="incident-table mleval-metrics-table mleval-evaluation-table mleval-cv-table" aria-label="Rolling-origin cross-validation"><caption>Rolling-origin cross-validation</caption><thead><tr><th scope="col">Model</th><th scope="col">Feature set</th><th scope="col" class="numeric-cell">Mean PR-AUC</th><th scope="col" class="numeric-cell">Std</th><th scope="col" class="numeric-cell">Mean Brier</th></tr></thead><tbody>${cvRows || '<tr><td colspan="5">No cross-validation summary available.</td></tr>'}</tbody></table></div>
    </section>
    <section class="surface-card mleval-report-images-card" aria-labelledby="mleval-report-images-title">
      <header class="mleval-section-heading"><div><h2 id="mleval-report-images-title">Report images</h2><p>Model diagnostics</p></div></header>
      <div class="mleval-report-images"><figure><img src="${mlReportImageUrl("pr_curves.png")}" alt="Precision-recall curves"><figcaption>Precision-recall curves</figcaption></figure><figure><img src="${mlReportImageUrl("calibration.png")}" alt="Calibration plot"><figcaption>Calibration</figcaption></figure><a class="mleval-report-image-link" href="#mleval-permutation-title"><span>Permutation importance</span><small>View test-set feature importance</small></a></div>
    </section>
    <section class="surface-card mleval-backtest-card" aria-labelledby="mleval-backtest-title">
      <header class="mleval-section-heading"><div><h2 id="mleval-backtest-title">Backtest</h2><p>Top-10 monthly backtest</p></div></header>
      <div class="ui-notice mleval-evaluation-notice" role="note"><span class="ui-notice__icon">${iconSvg("info", 14)}</span><p class="ui-notice__content">${evaluationNotice}</p></div>
      ${backtestMarkup}
    </section>
    <section class="surface-card mleval-limitations-card" aria-labelledby="mleval-limitations-title">
      <header class="mleval-section-heading"><div><h2 id="mleval-limitations-title">Limitations</h2><p>Model limitations</p></div></header>
      <ul class="mleval-limitations-list">${limitations.map((item) => `<li>${escapeHtml(item)}</li>`).join("") || "<li>See the model card for limitations.</li>"}</ul>
    </section>
  </div>`;
}

async function load(main, user) {
  window.__mlWorkbenchUser = user;
  ensureStyles();
  main.querySelector(".mleval-evaluation-chart")?.chartInstance?.destroy?.();
  main.innerHTML = `<div class="phase3-page ml-page phase3-loading"><div class="skeleton phase3-title-skeleton"></div><div class="model-skeleton-grid">${Array.from({ length: 4 }, () => '<div class="skeleton"></div>').join("")}</div><div class="model-skeleton-panels"><div class="skeleton"></div><div class="skeleton"></div></div></div>`;
  try {
    const [readiness, runsPayload, versionsPayload, modelInfoResponse, backtest, evaluationState] = await Promise.all([
      fetchReadiness(),
      fetchRuns(),
      fetchVersions(),
      fetchMlModelInfo().catch(() => null),
      fetchMlBacktest().catch(() => null),
      fetchEvaluationWorkbench().catch((error) => ({
        datasets: [],
        dataset: null,
        models: [],
        jobs: [],
        error,
      })),
    ]);
    const versions = versionsPayload.items || [];
    const approvedVersion = versions.find(
      (version) => version.status === "approved",
    );
    const modelInfo = modelInfoResponse || (approvedVersion
      ? {
          model_card: approvedVersion.model_card,
          model_card_sections: approvedVersion.model_card_sections,
          metrics_table: approvedVersion.metrics_table,
          cv_summary: approvedVersion.cv_summary,
          feature_importance: approvedVersion.feature_importance,
          report_images: approvedVersion.report_images,
        }
      : null);
    render(main, user, readiness, runsPayload.items || [], versions, modelInfo, backtest, evaluationState);
  } catch (error) {
    showError(main, () => load(main, user), error);
  }
}

function render(main, user, readiness, runs, versions, modelInfo, backtest, evaluationState) {
  const targets = readiness.targets || {};
  main.innerHTML = `<div class="phase3-page ml-page mleval-page">
    <header class="phase3-heading mleval-page-heading"><div><span class="eyebrow">Model workbench</span><h1>ML evaluation</h1><p>Experimental tools to test what historical and weather data can and cannot predict.</p></div><a class="button button-secondary mleval-model-versions-link" href="#ml-versions-title">Model versions</a></header>
    <section class="surface-card ml-readiness-section" aria-labelledby="ml-readiness-title">
      <header class="mleval-section-heading"><div><h2 id="ml-readiness-title">Data readiness</h2><p>Target readiness</p></div></header>
      <div class="ui-notice mleval-provenance-notice" role="note"><span class="ui-notice__icon">${iconSvg("alert", 14)}</span><p class="ui-notice__content">Synthetic or unverified incident fields are excluded from readiness counts and training.</p></div>
      ${readinessStatsMarkup(readiness)}
      <div class="ml-readiness-grid">${Object.entries(targets).map(([key, target]) => readinessCard(key, target)).join("")}</div>
    </section>
    <section class="surface-card ml-run-section mleval-training-runs-card mleval-dataset-evaluation-card" aria-labelledby="ml-run-title">
      <header class="mleval-section-heading"><div><h2 id="ml-run-title">Dataset evaluation</h2><p>Prepare an uploaded CSV and compare isolated candidate models</p></div></header>
      ${evaluationWorkbenchMarkup(evaluationState)}
    </section>
    <section class="surface-card ml-results-section" aria-labelledby="ml-results-title">
      <header class="mleval-section-heading"><div><h2 id="ml-results-title">Run results</h2><p>Latest or selected run</p></div></header>
      <div class="ml-results-content">${emptyStateMarkup("No run selected", "Choose a run from history or start an experiment.", "chart")}</div>
    </section>
    <div class="mleval-feature-layout" hidden>
      <section class="surface-card mleval-feature-card" aria-labelledby="mleval-feature-title">
        <header class="mleval-section-heading"><div><h2 id="mleval-feature-title">Feature importance</h2><p>Decrease in test PR-AUC after permuting each feature</p></div></header>
        <div class="mleval-feature-content"></div>
      </section>
      <section class="surface-card mleval-permutation-card" aria-labelledby="mleval-permutation-title">
        <header class="mleval-section-heading"><div><h2 id="mleval-permutation-title">Permutation importance</h2><p>Test set, random forest</p></div></header>
        <div class="mleval-permutation-content"></div>
      </section>
    </div>
    ${modelEvaluationMarkup(modelInfo, backtest)}
    <section class="surface-card ml-versions-section" aria-labelledby="ml-versions-title">
      <header class="mleval-section-heading"><div><h2 id="ml-versions-title">Model versions</h2><p>Available versions</p></div></header>
      <div class="ml-versions-content"></div>
    </section>
    <section class="surface-card ml-run-history mleval-history-section" aria-labelledby="mleval-history-title">
      <header class="mleval-section-heading"><div><h2 id="mleval-history-title">Run history</h2><p>Recent runs</p></div></header>
      <div class="mleval-history-content"></div>
    </section>
  </div>`;

  bindEvaluationWorkbench(main, user, evaluationState);
  main.querySelectorAll(".mleval-report-images figure img").forEach((image) => {
    const markUnavailable = () => {
      const fallback = document.createElement("div");
      fallback.className = "mleval-image-fallback";
      fallback.setAttribute("role", "img");
      fallback.setAttribute("aria-label", `${image.alt}: image not available`);
      fallback.innerHTML = `<span aria-hidden="true">${iconSvg("chart", 18)}</span><strong>Image not available</strong><small>The report image could not be loaded.</small>`;
      image.replaceWith(fallback);
    };
    image.addEventListener("error", markUnavailable, { once: true });
    if (image.complete && !image.naturalWidth) markUnavailable();
  });
  renderVersions(main, user, versions);
  const backtestSelect = main.querySelector(".mleval-backtest-month-select");
  backtestSelect?.addEventListener("change", () => {
    const selected = backtest?.months?.find(
      (month) => month.target_month === backtestSelect.value,
    );
    if (!selected) return;
    const content = main.querySelector(".mleval-backtest-content");
    content.innerHTML = `<div class="mleval-backtest-month"><section class="mleval-backtest-list"><h3>Predicted top 10</h3><ol>${selected.predicted_top_10.map((row) => `<li><span>Brgy. ${escapeHtml(String(row.barangay_id))}</span><strong>${fmt(row.probability, 4)}</strong></li>`).join("")}</ol></section><section class="mleval-backtest-list"><h3>Actual incidents</h3>${selected.actual_incident_barangays.length ? `<ul>${selected.actual_incident_barangays.map((id) => `<li>Brgy. ${escapeHtml(String(id))}</li>`).join("")}</ul>` : "<p>None</p>"}<small>Model hits: ${selected.model_hit_count} · Baseline hits: ${selected.baseline_hit_count}</small></section></div>`;
  });

  const approvedVersion = versions.find(
    (version) => version.status === "approved",
  );
  let historyPage = 1;
  let historyPageSize = 10;
  let selectedRunId = null;
  const selectRun = async (runId) => {
    selectedRunId = String(runId);
    paintRunHistory();
    try {
      const run = await requestJson(`/ml/runs/${encodeURIComponent(runId)}`);
      renderRunResults(main, run, approvedVersion);
      setSelectedRun(main, run.id);
    } catch (error) {
      main.querySelector(".ml-results-content").innerHTML = errorStateMarkup("Unable to load run results", error.message);
      main.querySelector(".mleval-feature-layout").hidden = true;
    }
  };
  const paintRunHistory = () => {
    const container = main.querySelector(".mleval-history-content");
    container.innerHTML = runHistoryMarkup(
      runs,
      historyPage,
      historyPageSize,
      selectedRunId,
    );
    container.querySelectorAll("[data-run-id]").forEach((row) => {
      row.addEventListener("click", (event) => {
        if (event.target.closest("[data-view-results]")) return;
        void selectRun(row.dataset.runId);
      });
      row.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        void selectRun(row.dataset.runId);
      });
    });
    container.querySelectorAll("[data-view-results]").forEach((button) => {
      button.addEventListener("click", () => {
        void selectRun(button.dataset.viewResults);
      });
    });
    container.querySelectorAll("[data-history-page]").forEach((button) => {
      button.addEventListener("click", () => {
        historyPage = Number(button.dataset.historyPage);
        paintRunHistory();
      });
    });
    container.querySelector(".incident-page-size")?.addEventListener(
      "change",
      (event) => {
        historyPageSize = Number(event.target.value);
        historyPage = 1;
        paintRunHistory();
      },
    );
  };
  paintRunHistory();
  if (runs.length) {
    const latest = runs.find(
      (run) => String(run.id) === String(approvedVersion?.run_id),
    ) || runs[0];
    selectedRunId = String(latest.id);
    paintRunHistory();
    void selectRun(latest.id);
  }
}

export async function mount(main, user) {
  if (!["admin", "analyst"].includes(user?.role)) {
    showError(main, () => load(main, user));
    return;
  }
  await load(main, user);
}
