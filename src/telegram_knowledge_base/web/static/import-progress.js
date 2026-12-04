(() => {
  const panel = document.getElementById("import-job-status");
  if (!panel) {
    return;
  }

  const statusText = document.getElementById("import-status-text");
  const progress = document.getElementById("import-progress");
  const progressText = document.getElementById("import-progress-text");
  const fileCounts = document.getElementById("import-file-counts");
  const startButton = document.querySelector("#import-start-form button");
  const cancelForm = document.getElementById("import-cancel-form");
  const formatter = new Intl.NumberFormat("ru-RU");
  const labels = {
    idle: panel.dataset.labelIdle,
    no_new_files: panel.dataset.labelNoNewFiles,
    excludedFiles: panel.dataset.labelExcludedFiles,
    queued: panel.dataset.labelQueued,
    running: panel.dataset.labelRunning,
    cancel_requested: panel.dataset.labelCancelRequested,
    completed: panel.dataset.labelCompleted,
    completed_with_errors: panel.dataset.labelCompletedWithErrors,
    cancelled: panel.dataset.labelCancelled,
    interrupted: panel.dataset.labelInterrupted,
    failed: panel.dataset.labelFailed,
  };
  const activeStatuses = new Set(["queued", "running", "cancel_requested"]);
  const units = (panel.dataset.units || "B|KiB|MiB|GiB").split("|");
  const interval = Math.max(500, Number(panel.dataset.pollInterval) || 1000);

  function formatBytes(value) {
    let amount = Math.max(0, Number(value) || 0);
    let unit = 0;
    while (amount >= 1024 && unit < units.length - 1) {
      amount /= 1024;
      unit += 1;
    }
    return `${formatter.format(Number(amount.toFixed(unit ? 1 : 0)))} ${units[unit]}`;
  }

  function fillTemplate(template, values) {
    return template.replace(/\{(\w+)\}/g, (_, key) => values[key] ?? "");
  }

  function render(state) {
    const hasNoNewFiles =
      state.status === "completed" &&
      Number(state.imported_files) === 0 &&
      Number(state.disabled_files) === 0 &&
      Number(state.error_files) === 0;
    const excludedFiles = Number(state.excluded_files) || 0;
    statusText.textContent = hasNoNewFiles
      ? excludedFiles > 0
        ? fillTemplate(labels.excludedFiles, {
            count: formatter.format(excludedFiles),
          })
        : labels.no_new_files
      : labels[state.status] || labels.failed;
    const active = activeStatuses.has(state.status);
    startButton.disabled = active;
    cancelForm.hidden = !active || state.status === "cancel_requested";

    const totalBytes = Math.max(0, Number(state.total_bytes) || 0);
    const completedBytes = Math.min(
      totalBytes,
      Math.max(0, Number(state.completed_bytes) || 0),
    );
    if (totalBytes > 0) {
      const percent = Math.floor((completedBytes / totalBytes) * 100);
      progress.hidden = false;
      progress.value = percent;
      progress.setAttribute(
        "aria-valuetext",
        fillTemplate(panel.dataset.byteTemplate, {
          completed: formatBytes(completedBytes),
          total: formatBytes(totalBytes),
          percent: formatter.format(percent),
        }),
      );
      progressText.textContent = fillTemplate(panel.dataset.byteTemplate, {
        completed: formatBytes(completedBytes),
        total: formatBytes(totalBytes),
        percent: formatter.format(percent),
      });
    } else {
      progress.hidden = true;
      progressText.textContent = "";
      progress.setAttribute("aria-valuetext", "");
    }

    fileCounts.textContent = fillTemplate(panel.dataset.countTemplate, {
      completed: formatter.format(Number(state.completed_files) || 0),
      total: formatter.format(Number(state.total_files) || 0),
      imported: formatter.format(Number(state.imported_files) || 0),
      duplicates: formatter.format(Number(state.duplicate_files) || 0),
      disabled: formatter.format(Number(state.disabled_files) || 0),
      excluded: formatter.format(excludedFiles),
      errors: formatter.format(Number(state.error_files) || 0),
      remaining: formatter.format(Number(state.remaining_files) || 0),
    });
  }

  async function poll() {
    try {
      const response = await fetch(panel.dataset.statusUrl, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error("Status request failed.");
      }
      const state = await response.json();
      render(state);
      if (activeStatuses.has(state.status)) {
        window.setTimeout(poll, interval);
      }
    } catch {
      statusText.textContent = panel.dataset.pollError;
      window.setTimeout(poll, interval * 5);
    }
  }

  if (activeStatuses.has(panel.dataset.initialStatus)) {
    window.setTimeout(poll, interval);
  }
})();
