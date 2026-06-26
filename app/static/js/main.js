/* UTILITY360 — main.js
   Handles: sidebar toggle, alert dismissal, modal helpers */

/* ── Global CSRF helper ──────────────────────────────────────────────────────
   Reads the token from <meta name="csrf-token"> set by base.html.
   All fetch POSTs should call getCsrfToken() and pass it as X-CSRFToken.
   We also patch fetch globally so every POST/PUT/PATCH/DELETE automatically
   carries the header — no changes needed in individual JS files.           */
window.getCsrfToken = function () {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute('content') : '';
};

(function patchFetchWithCsrf() {
  const _fetch = window.fetch;
  window.fetch = function (url, opts) {
    opts = opts || {};
    const method = (opts.method || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      opts.headers = opts.headers || {};
      // Support both plain objects and Headers instances
      if (opts.headers instanceof Headers) {
        if (!opts.headers.has('X-CSRFToken')) {
          opts.headers.set('X-CSRFToken', getCsrfToken());
        }
      } else {
        if (!opts.headers['X-CSRFToken'] && !opts.headers['x-csrftoken']) {
          opts.headers['X-CSRFToken'] = getCsrfToken();
        }
      }
    }
    return _fetch.call(this, url, opts);
  };
})();

document.addEventListener('DOMContentLoaded', function () {

  /*  Sidebar toggle (mobile) */
  const sidebar        = document.getElementById('sidebar');
  const sidebarToggle  = document.getElementById('sidebarToggle');
  const sidebarOverlay = document.getElementById('sidebarOverlay');

  function openSidebar() {
    if (sidebar)        sidebar.classList.add('open');
    if (sidebarOverlay) sidebarOverlay.classList.add('active');
  }

  function closeSidebar() {
    if (sidebar)        sidebar.classList.remove('open');
    if (sidebarOverlay) sidebarOverlay.classList.remove('active');
  }

  if (sidebarToggle)  sidebarToggle.addEventListener('click', openSidebar);
  if (sidebarOverlay) sidebarOverlay.addEventListener('click', closeSidebar);

  /* Flash / alert close buttons  */
  document.querySelectorAll('.alert .close-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var alert = btn.closest('.alert');
      if (alert) {
        alert.style.opacity = '0';
        alert.style.transform = 'translateY(-6px)';
        setTimeout(function () { alert.remove(); }, 300);
      }
    });
  });

  /* Auto-dismiss flash alerts after 5 seconds */
  document.querySelectorAll('.alert').forEach(function (alert) {
    setTimeout(function () {
      if (alert && alert.parentNode) {
        alert.style.opacity = '0';
        alert.style.transform = 'translateY(-6px)';
        setTimeout(function () { if (alert.parentNode) alert.remove(); }, 300);
      }
    }, 5000);
  });

  /* ── Modal helpers ── */

  function openModal(id) {
    var modal = document.getElementById(id);
    if (!modal) return;
    modal.classList.add('open');
    document.body.classList.add('modal-open');
  }

  function closeModal(modal) {
    if (!modal) return;
    modal.classList.remove('open');
    document.body.classList.remove('modal-open');
  }

  /* Open: data-modal="modal-id"  (primary pattern used in templates) */
  document.addEventListener('click', function (e) {
    var trigger = e.target.closest('[data-modal]');
    if (trigger) {
      e.preventDefault();
      openModal(trigger.getAttribute('data-modal'));
    }
  });

  /* Also support legacy data-modal-open="modal-id" */
  document.addEventListener('click', function (e) {
    var trigger = e.target.closest('[data-modal-open]');
    if (trigger) {
      e.preventDefault();
      openModal(trigger.getAttribute('data-modal-open'));
    }
  });

  /* Close: .modal-close button (inside the modal) */
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('.modal-close');
    if (btn) {
      var modal = btn.closest('.modal-overlay');
      closeModal(modal);
    }
  });

  /* Close: clicking the overlay backdrop (outside .modal-box) */
  document.addEventListener('click', function (e) {
    if (e.target.classList.contains('modal-overlay')) {
      closeModal(e.target);
    }
  });

  /* Escape key closes any open modal */
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      document.querySelectorAll('.modal-overlay.open').forEach(function (m) {
        closeModal(m);
      });
    }
  });

  /* data-confirm – intercept submit/click and show browser confirm dialog */
  document.addEventListener('click', function (e) {
    var btn = e.target.closest('[data-confirm]');
    if (!btn) return;
    var msg = btn.getAttribute('data-confirm') || 'Are you sure?';
    if (!window.confirm(msg)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  }, true);

  /* filterTable helper used by search bars */
  window.filterTable = function (inputId, tableId) {
    var q     = document.getElementById(inputId).value.toLowerCase();
    var tbody = document.querySelector('#' + tableId + ' tbody');
    if (!tbody) return;
    tbody.querySelectorAll('tr').forEach(function (row) {
      row.style.display = row.textContent.toLowerCase().includes(q) ? '' : 'none';
    });
  };

});
