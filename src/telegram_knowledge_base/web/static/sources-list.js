(function () {
  "use strict";

  var controls = document.getElementById("source-list-controls");
  if (!controls) {
    return;
  }
  var key = "tkb-source-list-return";
  var rows = Array.prototype.slice.call(document.querySelectorAll(".source-row"));
  var search = document.getElementById("source-search");
  var stateFilter = document.getElementById("source-state-filter");
  var count = document.getElementById("source-selection-count");
  var status = document.getElementById("source-list-status");
  var preview = document.getElementById("source-delete-form");
  var filters = controls.querySelector(".source-filter-fields");
  var notice = "";
  var saved = null;

  try {
    var raw = window.sessionStorage.getItem(key);
    window.sessionStorage.removeItem(key);
    if (raw) {
      saved = JSON.parse(raw);
    }
  } catch (error) {
    notice = "Не удалось восстановить фильтры и выбор после перехода.";
  }

  if (saved && typeof saved.search === "string" &&
      ["all", "enabled", "paused"].indexOf(saved.filter) !== -1 &&
      Array.isArray(saved.selected)) {
    search.value = saved.search;
    stateFilter.value = saved.filter;
    rows.forEach(function (row) {
      row.querySelector("input[name=source_ids]").checked =
        saved.selected.indexOf(row.dataset.sourceId) !== -1;
    });
  }

  function update() {
    var query = search.value.trim().toLocaleLowerCase("ru");
    var selected = 0;
    var hiddenSelected = 0;
    var visible = 0;
    rows.forEach(function (row) {
      var title = row.querySelector("h3").textContent.toLocaleLowerCase("ru");
      var matches = (!query || title.indexOf(query) !== -1 ||
        row.dataset.sourceId.toLocaleLowerCase("ru").indexOf(query) !== -1) &&
        (stateFilter.value === "all" || row.dataset.sourceState === stateFilter.value);
      row.hidden = !matches;
      if (matches) {
        visible += 1;
      }
      if (row.querySelector("input[name=source_ids]").checked) {
        selected += 1;
        if (!matches) {
          hiddenSelected += 1;
        }
      }
    });
    count.textContent = "Выбрано для удаления: " + selected +
      "; скрыто фильтром: " + hiddenSelected + ".";
    status.textContent = (notice ? notice + " " : "") +
      (rows.length && visible === 0 ? "Нет источников, соответствующих фильтру." : "");
  }

  function save(changedSource) {
    var selected = rows.filter(function (row) {
      return row.querySelector("input[name=source_ids]").checked;
    }).map(function (row) {
      return row.dataset.sourceId;
    });
    try {
      window.sessionStorage.setItem(key, JSON.stringify({
        search: search.value,
        filter: stateFilter.value,
        selected: selected,
        changedSource: changedSource
      }));
    } catch (error) {
      window.alert("Не удалось сохранить фильтры и выбор при переходе. После перехода проверьте их снова.");
    }
  }

  filters.hidden = false;
  count.hidden = false;
  update();
  if (saved && saved.changedSource) {
    var changed = rows.find(function (row) {
      return row.dataset.sourceId === saved.changedSource;
    });
    if (changed && changed.hidden) {
      notice = "Состояние источника изменилось, поэтому он скрыт текущим фильтром. Выбор для удаления сохранён.";
      update();
    }
  }
  search.addEventListener("input", update);
  stateFilter.addEventListener("change", update);
  rows.forEach(function (row) {
    row.querySelector("input[name=source_ids]").addEventListener("change", update);
    row.querySelector(".source-toggle").addEventListener("submit", function () {
      save(row.dataset.sourceId);
    });
  });
  preview.addEventListener("submit", function () {
    save(null);
  });

  var confirmation = document.querySelector(".source-deletion-confirmation");
  if (confirmation) {
    confirmation.querySelector("form").addEventListener("submit", function () {
      try {
        window.sessionStorage.removeItem(key);
      } catch (error) {
        window.alert("Не удалось очистить временный выбор источников.");
      }
    });
    var heading = confirmation.querySelector("#source-deletion-heading");
    heading.focus();
    heading.scrollIntoView({ block: "start" });
  }
})();
