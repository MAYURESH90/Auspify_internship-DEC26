(function () {
  "use strict";

  // Sidebar toggle on small screens.
  document.querySelectorAll("[data-sidebar-toggle]").forEach(function (el) {
    el.addEventListener("click", function () { document.body.classList.toggle("sidebar-open"); });
  });

  // Client-side validation (the server validates again).
  document.querySelectorAll("form.needs-validation").forEach(function (form) {
    form.setAttribute("novalidate", "");
    form.addEventListener("submit", function (event) {
      if (!form.checkValidity()) {
        event.preventDefault();
        event.stopPropagation();
        var firstInvalid = form.querySelector(":invalid");
        if (firstInvalid) { firstInvalid.focus(); }
      }
      form.classList.add("was-validated");
    });
    form.querySelectorAll(".is-invalid").forEach(function (field) {
      field.addEventListener("input", function () { field.classList.remove("is-invalid"); });
    });
  });

  // Confirmation dialog for destructive actions.
  var modalElement = document.getElementById("confirmModal");
  var pendingForm = null;
  var modal = modalElement && window.bootstrap ? new window.bootstrap.Modal(modalElement) : null;
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!modal) {
        if (!window.confirm(form.dataset.confirm)) { event.preventDefault(); }
        return;
      }
      event.preventDefault();
      pendingForm = form;
      modalElement.querySelector("[data-confirm-title]").textContent = form.dataset.confirmTitle || "Please confirm";
      modalElement.querySelector("[data-confirm-message]").textContent = form.dataset.confirm;
      modalElement.querySelector("[data-confirm-accept]").textContent = form.dataset.confirmLabel || "Confirm";
      modal.show();
    });
  });
  if (modalElement) {
    modalElement.querySelector("[data-confirm-accept]").addEventListener("click", function () {
      if (pendingForm) { modal.hide(); pendingForm.submit(); }
    });
  }

  // Success and info notifications close themselves.
  document.querySelectorAll(".alert[data-autodismiss]").forEach(function (alert) {
    window.setTimeout(function () {
      if (window.bootstrap) { window.bootstrap.Alert.getOrCreateInstance(alert).close(); } else { alert.remove(); }
    }, 6000);
  });

  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.addEventListener("click", function () { window.print(); });
  });

  // Dashboard charts, drawn from JSON calculated by the server from database records.
  var dataElement = document.getElementById("chart-data");
  if (dataElement && window.Chart) {
    var data = JSON.parse(dataElement.textContent);
    var departmentCanvas = document.getElementById("departmentChart");
    if (departmentCanvas && data.departments.counts.some(function (n) { return n > 0; })) {
      departmentCanvas.parentElement.style.height = Math.max(240, data.departments.labels.length * 38) + "px";
      new window.Chart(departmentCanvas, {
        type: "bar",
        data: { labels: data.departments.labels,
                datasets: [{ label: "Employees", data: data.departments.counts, backgroundColor: "#1a3560", maxBarThickness: 26 }] },
        options: { indexAxis: "y", responsive: true, maintainAspectRatio: false,
                   plugins: { legend: { display: false } },
                   scales: { x: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: "#eef1f5" } },
                             y: { grid: { display: false } } } }
      });
    }
    var statusCanvas = document.getElementById("statusChart");
    if (statusCanvas && data.statuses.counts.some(function (n) { return n > 0; })) {
      var colours = { "Active": "#2e9d5f", "Inactive": "#8592a6", "On Leave": "#d9a03a", "Resigned": "#c24a4a" };
      new window.Chart(statusCanvas, {
        type: "doughnut",
        data: { labels: data.statuses.labels,
                datasets: [{ data: data.statuses.counts, borderWidth: 2,
                             backgroundColor: data.statuses.labels.map(function (l) { return colours[l]; }) }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "62%",
                   plugins: { legend: { position: "bottom" } } }
      });
    }
  }
})();
