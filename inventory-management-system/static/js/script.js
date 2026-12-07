(function () {
  'use strict';

  // Mobile sidebar
  var sidebar = document.getElementById('sidebar');
  var backdrop = document.querySelector('.sidebar-backdrop');
  var toggle = document.querySelector('[data-sidebar-toggle]');
  function setSidebar(open) {
    sidebar.classList.toggle('open', open);
    backdrop.classList.toggle('show', open);
    toggle.setAttribute('aria-expanded', String(open));
  }
  if (toggle) {
    toggle.addEventListener('click', function () { setSidebar(!sidebar.classList.contains('open')); });
    backdrop.addEventListener('click', function () { setSidebar(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') setSidebar(false); });
  }

  // Toasts
  document.querySelectorAll('.toast').forEach(function (el) {
    new bootstrap.Toast(el, { delay: el.classList.contains('toast-danger') ? 9000 : 5500 }).show();
  });

  // Filters that apply as soon as a select changes
  document.querySelectorAll('select[data-autosubmit]').forEach(function (select) {
    select.addEventListener('change', function () { select.form.submit(); });
  });

  // Prevent double submits of POST forms
  document.querySelectorAll('form[method="post"]').forEach(function (form) {
    form.addEventListener('submit', function () {
      setTimeout(function () {
        form.querySelectorAll('button[type="submit"]').forEach(function (b) { b.disabled = true; });
      }, 0);
    });
  });

  // Shared delete/confirm dialog
  var confirmModal = document.getElementById('confirmModal');
  if (confirmModal) {
    confirmModal.addEventListener('show.bs.modal', function (event) {
      var button = event.relatedTarget;
      if (!button) return;
      document.getElementById('confirmForm').action = button.dataset.action;
      document.getElementById('confirmTitle').textContent = button.dataset.title || 'Confirm';
      document.getElementById('confirmMessage').textContent = button.dataset.message || '';
      document.getElementById('confirmSubmit').textContent = button.dataset.confirmLabel || 'Confirm';
    });
    confirmModal.addEventListener('hidden.bs.modal', function () {
      document.querySelectorAll('#confirmForm button[type="submit"]').forEach(function (b) { b.disabled = false; });
    });
  }

  // Category add/edit dialog
  var categoryModal = document.getElementById('categoryModal');
  if (categoryModal) {
    var categoryForm = document.getElementById('categoryForm');
    categoryModal.addEventListener('show.bs.modal', function (event) {
      var button = event.relatedTarget;
      var editing = button && button.dataset.editUrl;
      categoryForm.action = editing ? button.dataset.editUrl : button.dataset.addUrl;
      document.getElementById('categoryModalTitle').textContent = editing ? 'Edit category' : 'Add category';
      document.getElementById('categorySubmit').textContent = editing ? 'Save changes' : 'Save category';
      document.getElementById('category_name').value = editing ? button.dataset.name : '';
      document.getElementById('category_description').value = editing ? button.dataset.description : '';
      categoryForm.querySelectorAll('button[type="submit"]').forEach(function (b) { b.disabled = false; });
    });
    categoryModal.addEventListener('shown.bs.modal', function () { document.getElementById('category_name').focus(); });
  }

  // Stock forms: live preview of the effect of a transaction
  var stockForm = document.getElementById('stock-form');
  if (stockForm) {
    var mode = stockForm.dataset.mode;
    var product = stockForm.querySelector('#product_id');
    var qty = stockForm.querySelector('#quantity') || stockForm.querySelector('#new_quantity');
    var price = stockForm.querySelector('#unit_price');
    var supplier = stockForm.querySelector('#supplier_id');
    var slots = {};
    document.querySelectorAll('[data-preview]').forEach(function (el) { slots[el.dataset.preview] = el; });
    var fmt = function (n) { return Number(n).toLocaleString('en-IN'); };
    var statusLabel = function (stock, min) { return stock === 0 ? 'Out of stock' : (stock <= min ? 'Low stock' : 'In stock'); };
    function selected() {
      var o = product.options[product.selectedIndex];
      if (!o || !o.value) return null;
      return { stock: +o.dataset.stock, min: +o.dataset.min, max: o.dataset.max === '' ? null : +o.dataset.max,
               unit: o.dataset.unit, cost: +o.dataset.cost, supplier: o.dataset.supplier };
    }
    function set(name, text) { if (slots[name]) slots[name].textContent = text; }
    function refresh() {
      var p = selected();
      if (!p) { ['stock', 'after', 'cost', 'status', 'diff'].forEach(function (k) { set(k, '—'); }); return; }
      var q = parseInt(qty.value, 10);
      var valid = !isNaN(q) && q >= (mode === 'adjust' ? 0 : 1);
      set('stock', fmt(p.stock) + ' ' + p.unit);
      var after = null, note = '';
      if (mode === 'in' && valid) after = p.stock + q;
      if (mode === 'out' && valid) {
        after = p.stock - q;
        if (after < 0) { note = 'Only ' + fmt(p.stock) + ' available. Reduce the quantity.'; after = null; }
      }
      if (mode === 'adjust' && valid) { after = q; set('diff', (q - p.stock > 0 ? '+' : '') + fmt(q - p.stock)); }
      if (mode === 'adjust' && !valid) set('diff', '—');
      set('after', after === null ? '—' : fmt(after) + ' ' + p.unit);
      set('status', after === null ? '—' : statusLabel(after, p.min));
      if (mode === 'in') {
        var unit = price ? parseFloat(price.value) : NaN;
        if (after !== null && !isNaN(unit)) set('cost', (Math.round((p.stock * p.cost + q * unit) / after * 100) / 100).toFixed(2));
        else set('cost', p.cost.toFixed(2) + ' (current)');
        if (after !== null && p.max !== null && after > p.max) note = 'This will exceed the maximum level of ' + fmt(p.max) + '.';
      }
      if (mode === 'out') qty.max = p.stock;
      set('note', note || (mode === 'adjust' ? 'Compare with the physical count before saving.' : ''));
    }
    product.addEventListener('change', function () {
      var p = selected();
      if (p && price) price.value = p.cost.toFixed(2);
      if (p && supplier && !supplier.value) supplier.value = p.supplier;
      refresh();
    });
    [qty, price].forEach(function (el) { if (el) el.addEventListener('input', refresh); });
    var initial = selected();
    if (initial && price && !price.value) price.value = initial.cost.toFixed(2);
    if (initial && supplier && !supplier.value) supplier.value = initial.supplier;
    refresh();
  }

  // Dashboard charts
  if (window.Chart) {
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.color = '#475569';
    var flow = document.getElementById('flowChart');
    if (flow) {
      var f = JSON.parse(flow.dataset.chart);
      new Chart(flow, {
        type: 'bar',
        data: { labels: f.labels, datasets: [
          { label: 'Stock in', data: f.stock_in, backgroundColor: '#0e7c86', borderRadius: 3 },
          { label: 'Stock out', data: f.stock_out, backgroundColor: '#18274a', borderRadius: 3 }] },
        options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: 'bottom' } },
                   scales: { y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: '#eef2f6' } }, x: { grid: { display: false } } } }
      });
    }
    var cat = document.getElementById('categoryChart');
    if (cat) {
      var c = JSON.parse(cat.dataset.chart);
      var currency = cat.dataset.currency || '';
      new Chart(cat, {
        type: 'doughnut',
        data: { labels: c.labels, datasets: [{ data: c.values, borderWidth: 2, borderColor: '#fff',
                backgroundColor: ['#18274a', '#0e7c86', '#64748b', '#3b82a0', '#2f4b7c', '#7fb3b8', '#a3b3c6', '#c7d0dc'] }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: '60%',
                   plugins: { legend: { position: 'right', labels: { boxWidth: 12 } },
                              tooltip: { callbacks: { label: function (ctx) {
                                return ' ' + ctx.label + ': ' + currency + ctx.parsed.toLocaleString('en-IN') +
                                       ' (' + c.units[ctx.dataIndex].toLocaleString('en-IN') + ' units)'; } } } } }
      });
    }
  }
})();
