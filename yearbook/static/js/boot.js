(function () {
  var root = document.documentElement;
  root.classList.remove('no-js');
  root.classList.add('js');
  // If the main animation bundle never initialises, reveal content anyway.
  window.setTimeout(function () {
    if (!root.classList.contains('twl-ready')) {
      root.classList.add('twl-ready');
    }
  }, 1800);
})();
