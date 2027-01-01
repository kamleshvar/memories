/* Shared interface behaviour: password visibility, notifications, header state. */
(function () {
  'use strict';

  // Show / hide password fields ------------------------------------------------
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-toggle-password]');
    if (!button) return;
    var field = button.closest('.password-field');
    var input = field ? field.querySelector('input') : null;
    if (!input) return;
    var showing = input.type === 'text';
    input.type = showing ? 'password' : 'text';
    button.textContent = showing ? 'Show' : 'Hide';
    button.setAttribute('aria-pressed', String(!showing));
    button.setAttribute('aria-label', showing ? 'Show password' : 'Hide password');
  });

  // Flash notifications --------------------------------------------------------
  function dismissFlash(flash) {
    if (!flash || flash.classList.contains('is-leaving')) return;
    flash.classList.add('is-leaving');
    window.setTimeout(function () {
      if (flash.parentNode) flash.parentNode.removeChild(flash);
    }, 240);
  }

  document.addEventListener('click', function (event) {
    var close = event.target.closest('[data-flash-close]');
    if (!close) return;
    dismissFlash(close.closest('.flash'));
  });

  document.querySelectorAll('[data-flash-stack] .flash').forEach(function (flash, index) {
    if (flash.classList.contains('flash--success') || flash.classList.contains('flash--info')) {
      window.setTimeout(function () {
        dismissFlash(flash);
      }, 6500 + index * 400);
    }
  });

  // Header hairline once the page has moved ------------------------------------
  var header = document.querySelector('[data-site-header]');
  if (header && !document.body.classList.contains('page-home')) {
    var updateHeader = function () {
      header.classList.toggle('is-scrolled', window.scrollY > 12);
    };
    updateHeader();
    window.addEventListener('scroll', updateHeader, { passive: true });
  }
})();
