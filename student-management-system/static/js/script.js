(function () {
  "use strict";

  // Delete confirmation: any element with data-delete-url opens the shared modal.
  var modalElement = document.getElementById("deleteModal");
  var deleteModal = new bootstrap.Modal(modalElement);
  document.addEventListener("click", function (event) {
    var trigger = event.target.closest("[data-delete-url]");
    if (!trigger) { return; }
    document.getElementById("deleteForm").action = trigger.dataset.deleteUrl;
    document.getElementById("deleteName").textContent = trigger.dataset.deleteName;
    deleteModal.show();
  });

  // Mobile sidebar.
  var sidebar = document.getElementById("sidebar");
  var backdrop = document.getElementById("sidebarBackdrop");
  function setSidebar(open) {
    sidebar.classList.toggle("open", open);
    backdrop.classList.toggle("show", open);
  }
  document.getElementById("sidebarToggle").addEventListener("click", function () {
    setSidebar(!sidebar.classList.contains("open"));
  });
  backdrop.addEventListener("click", function () { setSidebar(false); });

  // Success messages fade away; error messages stay until dismissed.
  document.querySelectorAll(".alert-success[data-autodismiss]").forEach(function (alert) {
    setTimeout(function () { bootstrap.Alert.getOrCreateInstance(alert).close(); }, 5000);
  });

  // Scroll to the first invalid field after a failed submit.
  var firstInvalid = document.querySelector(".is-invalid");
  if (firstInvalid) { firstInvalid.focus({ preventScroll: false }); }
})();
