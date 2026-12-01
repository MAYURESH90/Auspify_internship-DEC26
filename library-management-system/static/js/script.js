/* Shelfmark – small progressive-enhancement layer. All data rules are enforced server-side. */
(function () {
  'use strict';

  // ---- Toast notifications -------------------------------------------------
  document.querySelectorAll('.toast').forEach(function (el) {
    bootstrap.Toast.getOrCreateInstance(el).show();
  });

  // ---- Mobile sidebar --------------------------------------------------------
  var sidebar = document.getElementById('sidebar');
  var scrim = document.getElementById('scrim');
  var toggle = document.getElementById('sidebar-toggle');
  function setSidebar(open) {
    sidebar.classList.toggle('open', open);
    scrim.classList.toggle('show', open);
    if (toggle) { toggle.setAttribute('aria-expanded', String(open)); }
  }
  if (toggle) { toggle.addEventListener('click', function () { setSidebar(!sidebar.classList.contains('open')); }); }
  if (scrim) { scrim.addEventListener('click', function () { setSidebar(false); }); }
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { setSidebar(false); } });

  // ---- Confirmation dialog for destructive forms (form[data-confirm]) -------
  var modalEl = document.getElementById('confirmModal');
  var pendingForm = null;
  var modal = modalEl ? new bootstrap.Modal(modalEl) : null;
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!(form instanceof HTMLFormElement)) { return; }
    if (form.dataset.confirm && modal) {
      e.preventDefault();
      pendingForm = form;
      document.getElementById('confirmTitle').textContent = form.dataset.confirmTitle || 'Please confirm';
      document.getElementById('confirmMessage').textContent = form.dataset.confirm;
      document.getElementById('confirmAccept').textContent = form.dataset.confirmButton || 'Confirm';
      modal.show();
      return;
    }
    // Guard against double submission of ordinary forms.
    if (form.dataset.submitting) { e.preventDefault(); return; }
    form.dataset.submitting = '1';
    setTimeout(function () {
      form.querySelectorAll('button[type=submit]').forEach(function (b) { b.disabled = true; });
    }, 0);
  });
  var accept = document.getElementById('confirmAccept');
  if (accept) {
    accept.addEventListener('click', function () {
      if (pendingForm) { var f = pendingForm; pendingForm = null; modal.hide(); f.submit(); }
    });
  }
  window.addEventListener('pageshow', function () {
    document.querySelectorAll('form[data-submitting]').forEach(function (f) {
      delete f.dataset.submitting;
      f.querySelectorAll('button[type=submit]').forEach(function (b) { b.disabled = false; });
    });
  });

  // ---- Filter selects submit their form when changed -----------------------
  document.querySelectorAll('select[data-autosubmit]').forEach(function (sel) {
    sel.addEventListener('change', function () { sel.form.submit(); });
  });

  // ---- Add-book form: available quantity mirrors total ----------------------
  var total = document.getElementById('total_quantity');
  var available = document.getElementById('available_quantity');
  if (total && available) {
    var sync = function () { available.value = total.value; };
    total.addEventListener('input', sync);
    sync();
  }

  // ---- Issue-book form --------------------------------------------------------
  var issueForm = document.getElementById('issue-form');
  if (issueForm) {
    var memberSel = document.getElementById('member_id');
    var bookSel = document.getElementById('book_id');
    var issueDate = document.getElementById('issue_date');
    var dueDate = document.getElementById('due_date');

    function opt(sel) { return sel.options[sel.selectedIndex]; }
    function setText(id, text) { document.getElementById(id).textContent = text || '—'; }

    function refreshMember() {
      var o = opt(memberSel);
      var has = o && o.value;
      document.getElementById('member_code_display').value = has ? o.value : '';
      document.getElementById('member_name_display').value = has ? o.dataset.name : '';
      setText('sum_member', has ? o.dataset.name + ' (' + o.value + ')' : '');
      setText('sum_loans', has ? o.dataset.loans + ' active' : '');
    }
    function refreshBook() {
      var o = opt(bookSel);
      var has = o && o.value;
      document.getElementById('book_code_display').value = has ? o.value : '';
      document.getElementById('book_title_display').value = has ? o.dataset.title : '';
      setText('sum_book', has ? o.dataset.title : '');
      setText('sum_author', has ? o.dataset.author : '');
      setText('sum_shelf', has ? o.dataset.shelf : '');
      setText('sum_available', has ? o.dataset.available + ' of ' + o.dataset.total + ' copies' : '');
    }
    memberSel.addEventListener('change', refreshMember);
    bookSel.addEventListener('change', refreshBook);

    // Type-to-filter above each select.
    document.querySelectorAll('[data-filter-for]').forEach(function (input) {
      var sel = document.getElementById(input.dataset.filterFor);
      input.addEventListener('input', function () {
        var term = input.value.trim().toLowerCase();
        Array.prototype.forEach.call(sel.options, function (o) {
          if (!o.value) { return; }
          var show = !term || o.textContent.toLowerCase().indexOf(term) !== -1;
          o.hidden = !show;
          o.disabled = !show;
        });
      });
    });

    // Due-date shortcuts (+7, +14 ... days from the issue date).
    document.querySelectorAll('[data-due-days]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var base = issueDate.value ? new Date(issueDate.value + 'T00:00:00') : new Date();
        base.setDate(base.getDate() + parseInt(btn.dataset.dueDays, 10));
        var m = String(base.getMonth() + 1).padStart(2, '0');
        var d = String(base.getDate()).padStart(2, '0');
        dueDate.value = base.getFullYear() + '-' + m + '-' + d;
      });
    });
    issueDate.addEventListener('change', function () { dueDate.min = issueDate.value; });

    refreshMember();
    refreshBook();
  }
})();
