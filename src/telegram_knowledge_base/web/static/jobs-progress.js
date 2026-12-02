(() => {
  const panel = document.getElementById("knowledge-job-status");
  if (!panel) {
    return;
  }

  const message = document.getElementById("knowledge-job-message");
  const counts = document.getElementById("knowledge-job-counts");
  const progress = document.getElementById("knowledge-job-progress");
  const startButton = document.querySelector("#scheduler-run-form button");
  const cancelForm = document.getElementById("scheduler-cancel-form");
  const cancelButton = cancelForm.querySelector("button");
  const formatter = new Intl.NumberFormat("ru-RU");
  const activeStatuses = new Set(["queued", "running", "cancel_requested"]);
  const interval = Math.max(500, Number(panel.dataset.pollInterval) || 1000);

  function render(state) {
    message.textContent =
      panel.dataset[`label${state.status[0].toUpperCase()}${state.status.slice(1)}`] ||
      panel.dataset.labelFailed;
    if (state.stage) {
      const stageLabel =
        panel.dataset[`stage${state.stage[0].toUpperCase()}${state.stage.slice(1)}`] ||
        state.stage;
      message.textContent += ` Этап: ${stageLabel}.`;
    }
    const originLabel = panel.dataset[`origin${state.origin[0].toUpperCase()}${state.origin.slice(1)}`];
    if (originLabel) {
      message.textContent += ` Запуск: ${originLabel}.`;
    }
    const active = activeStatuses.has(state.status);
    startButton.disabled = active;
    cancelForm.hidden = !active;
    cancelButton.disabled = state.status === "cancel_requested";
    progress.hidden = state.status === "idle";
    const totalBytes = Number(state.total_bytes) || 0;
    const totalFiles = Number(state.total_files) || 0;
    if (totalBytes > 0) {
      progress.max = totalBytes;
      progress.value = Math.min(Number(state.completed_bytes) || 0, totalBytes);
    } else if (totalFiles > 0) {
      progress.max = totalFiles;
      progress.value = Math.min(Number(state.completed_files) || 0, totalFiles);
    } else if (
      active ||
      ["cancelled", "failed", "interrupted"].includes(state.status)
    ) {
      progress.max = 1;
      progress.removeAttribute("value");
    } else {
      progress.max = 1;
      progress.value = 1;
    }
    counts.textContent =
      `Обработано файлов ${formatter.format(Number(state.completed_files) || 0)} из ` +
      `${formatter.format(Number(state.total_files) || 0)}; байт ` +
      `${formatter.format(Number(state.completed_bytes) || 0)} из ` +
      `${formatter.format(Number(state.total_bytes) || 0)}. ` +
      `Импортировано ${formatter.format(Number(state.imported_files) || 0)}, ` +
      `исключено ${formatter.format(Number(state.excluded_files) || 0)}, ` +
      `ошибок ${formatter.format(Number(state.error_files) || 0)}, ` +
      `осталось ${formatter.format(Number(state.remaining_files) || 0)}; ` +
      `новых публикаций ${formatter.format(Number(state.new_posts) || 0)}; ` +
      `каналов обработано ${formatter.format(Number(state.sources_processed) || 0)}; ` +
      `предложений ${formatter.format(Number(state.suggestions) || 0)}; ` +
      `назначений ${formatter.format(Number(state.applied_assignments) || 0)}.`;
  }

  render({
    status: panel.dataset.initialStatus,
    stage: panel.dataset.initialStage,
    origin: panel.dataset.initialOrigin,
    total_bytes: panel.dataset.totalBytes,
    completed_bytes: panel.dataset.completedBytes,
    total_files: panel.dataset.totalFiles,
    completed_files: panel.dataset.completedFiles,
    imported_files: panel.dataset.importedFiles,
    excluded_files: panel.dataset.excludedFiles,
    error_files: panel.dataset.errorFiles,
    remaining_files: panel.dataset.remainingFiles,
    new_posts: panel.dataset.newPosts,
    sources_processed: panel.dataset.sourcesProcessed,
    suggestions: panel.dataset.suggestions,
    applied_assignments: panel.dataset.appliedAssignments,
  });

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
      message.textContent = panel.dataset.pollError;
      window.setTimeout(poll, interval * 5);
    }
  }

  if (activeStatuses.has(panel.dataset.initialStatus)) {
    window.setTimeout(poll, interval);
  }
})();
