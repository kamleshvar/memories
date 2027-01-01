/* The photo reel: a slow, pausable Ken Burns slideshow with a film strip.
   No dependencies. Autoplay only runs while the reel is on screen, stops in
   background tabs, and is off by default when reduced motion is requested. */
(function () {
  'use strict';

  var roots = document.querySelectorAll('[data-reel]');
  if (!roots.length) return;

  var reduced = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  function pad2(value) {
    return value < 10 ? '0' + value : String(value);
  }

  Array.prototype.forEach.call(roots, function (root) {
    var slides = Array.prototype.slice.call(root.querySelectorAll('[data-reel-slide]'));
    if (!slides.length) return;

    var thumbs = Array.prototype.slice.call(root.querySelectorAll('[data-reel-thumb]'));
    var strip = root.querySelector('[data-reel-strip]');
    var stage = root.querySelector('.reel__stage');
    var currentEl = root.querySelector('[data-reel-current]');
    var captionEl = root.querySelector('[data-reel-caption]');
    var groupEl = root.querySelector('[data-reel-group]');
    var dateEl = root.querySelector('[data-reel-date]');
    var openEl = root.querySelector('[data-reel-open]');
    var openLabelEl = root.querySelector('[data-reel-open-label]');
    var progressEl = root.querySelector('[data-reel-progress]');
    var toggleBtn = root.querySelector('[data-reel-toggle]');
    var prevBtn = root.querySelector('[data-reel-prev]');
    var nextBtn = root.querySelector('[data-reel-next]');

    var interval = parseInt(root.getAttribute('data-reel-interval'), 10);
    if (!interval || interval < 1500) interval = 5200;

    var single = slides.length < 2;
    var index = 0;
    var elapsed = 0;
    var playing = !reduced && !single;
    var visible = true;
    var lastTick = 0;

    function updateProgress() {
      if (!progressEl) return;
      var ratio = single ? 0 : Math.min(1, elapsed / interval);
      progressEl.style.transform = 'scaleX(' + ratio.toFixed(4) + ')';
    }

    function updateControls() {
      root.setAttribute('data-reel-playing', playing ? 'true' : 'false');
      root.classList.toggle('is-paused', !playing);
      if (toggleBtn) {
        toggleBtn.setAttribute('aria-label', playing ? 'Pause slideshow' : 'Play slideshow');
      }
    }

    function centerThumb() {
      if (!strip || !thumbs[index]) return;
      if (strip.scrollWidth <= strip.clientWidth + 4) return;
      var thumb = thumbs[index];
      var left = thumb.offsetLeft - (strip.clientWidth - thumb.offsetWidth) / 2;
      left = Math.max(0, left);
      if (typeof strip.scrollTo === 'function') {
        strip.scrollTo({ left: left, behavior: reduced ? 'auto' : 'smooth' });
      } else {
        strip.scrollLeft = left;
      }
    }

    function render(resetProgress) {
      slides.forEach(function (slide, i) {
        var active = i === index;
        slide.classList.toggle('is-active', active);
        slide.setAttribute('aria-hidden', active ? 'false' : 'true');
        slide.tabIndex = active ? 0 : -1;
      });
      thumbs.forEach(function (thumb, i) {
        var active = i === index;
        thumb.classList.toggle('is-active', active);
        if (active) {
          thumb.setAttribute('aria-current', 'true');
        } else {
          thumb.removeAttribute('aria-current');
        }
      });

      var slide = slides[index];
      var data = slide.dataset;
      if (currentEl) currentEl.textContent = pad2(index + 1);
      if (captionEl) captionEl.textContent = data.caption || 'Untitled frame';
      if (groupEl) groupEl.textContent = data.group || '';
      if (dateEl) dateEl.textContent = data.date || '';
      if (openEl && data.href) openEl.href = data.href;
      if (openLabelEl) openLabelEl.textContent = data.openLabel || 'Open chapter';

      if (resetProgress) elapsed = 0;
      updateProgress();
      centerThumb();
    }

    function goTo(target) {
      var count = slides.length;
      var next = ((target % count) + count) % count;
      if (next === index) return;
      index = next;
      render(true);
    }

    function next() { goTo(index + 1); }
    function prev() { goTo(index - 1); }

    function setPlaying(value) {
      playing = single ? false : !!value;
      lastTick = 0;
      updateControls();
    }

    render(false);
    updateControls();

    if (single) {
      if (prevBtn) prevBtn.hidden = true;
      if (nextBtn) nextBtn.hidden = true;
      if (toggleBtn) toggleBtn.hidden = true;
      if (progressEl && progressEl.parentNode) progressEl.parentNode.hidden = true;
    }

    if (prevBtn) prevBtn.addEventListener('click', function () { prev(); });
    if (nextBtn) nextBtn.addEventListener('click', function () { next(); });
    if (toggleBtn) toggleBtn.addEventListener('click', function () { setPlaying(!playing); });

    thumbs.forEach(function (thumb) {
      thumb.addEventListener('click', function () {
        var target = parseInt(thumb.getAttribute('data-index'), 10);
        if (!isNaN(target)) goTo(target);
      });
    });

    // Arrow keys work whenever focus is anywhere inside the reel.
    root.addEventListener('keydown', function (event) {
      if (single) return;
      if (event.key === 'ArrowLeft') {
        event.preventDefault();
        prev();
      } else if (event.key === 'ArrowRight') {
        event.preventDefault();
        next();
      }
    });

    // Horizontal swipe on touch screens.
    if (stage) {
      var startX = null;
      var startY = null;
      stage.addEventListener('touchstart', function (event) {
        if (event.touches.length !== 1) return;
        startX = event.touches[0].clientX;
        startY = event.touches[0].clientY;
      }, { passive: true });
      stage.addEventListener('touchend', function (event) {
        if (startX === null || !event.changedTouches.length) return;
        var dx = event.changedTouches[0].clientX - startX;
        var dy = event.changedTouches[0].clientY - startY;
        startX = null;
        startY = null;
        if (!single && Math.abs(dx) > 42 && Math.abs(dx) > Math.abs(dy) * 1.4) {
          if (dx < 0) next(); else prev();
        }
      }, { passive: true });
    }

    // Advance only while the reel is meaningfully on screen.
    if ('IntersectionObserver' in window) {
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          visible = entry.isIntersecting && entry.intersectionRatio >= 0.35;
        });
        if (!visible) lastTick = 0;
      }, { threshold: [0, 0.35, 0.6] });
      observer.observe(root);
    }

    if (single) return;

    function tick(timestamp) {
      if (playing && visible && !document.hidden) {
        if (!lastTick) lastTick = timestamp;
        elapsed += Math.min(timestamp - lastTick, 250);
        lastTick = timestamp;
        if (elapsed >= interval) {
          goTo(index + 1);
        } else {
          updateProgress();
        }
      } else {
        lastTick = 0;
      }
      window.requestAnimationFrame(tick);
    }

    window.requestAnimationFrame(tick);
  });
})();
