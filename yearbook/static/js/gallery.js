/* Memories gallery: progressive filtering, paginated loading and the lightbox. */
(function () {
  'use strict';

  var root = document.querySelector('[data-masonry]');
  var lightbox = document.querySelector('[data-lightbox]');
  if (!root || !lightbox) return;

  var reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var gsap = window.gsap;

  // ---------------------------------------------------------------------------
  // Gallery state + elements
  // ---------------------------------------------------------------------------
  var body = root.closest('.gallery-body');
  var emptyState = document.querySelector('[data-empty-state]');
  var emptyTitle = emptyState ? emptyState.querySelector('[data-empty-title]') : null;
  var emptyText = emptyState ? emptyState.querySelector('[data-empty-text]') : null;
  var resetFilterLink = emptyState ? emptyState.querySelector('[data-reset-filter]') : null;
  var statusEl = document.querySelector('[data-results-status]');
  var foot = document.querySelector('[data-gallery-foot]');
  var loadMore = document.querySelector('[data-load-more]');
  var galleryEnd = document.querySelector('[data-gallery-end]');
  var shownCount = document.querySelector('[data-shown-count]');
  var totalCount = document.querySelector('[data-total-count]');
  var visibleCount = document.querySelector('[data-visible-count]');
  var filterLinks = Array.prototype.slice.call(document.querySelectorAll('[data-filters] [data-filter]'));
  var apiUrl = root.dataset.apiUrl;

  var initialPage = parseInt(root.dataset.page, 10) || 1;
  var initialPages = parseInt(root.dataset.pages, 10) || 0;
  var state = {
    filter: root.dataset.filter || 'all',
    page: initialPage,
    pages: initialPages,
    total: parseInt(root.dataset.total, 10) || 0,
    perPage: parseInt(root.dataset.perPage, 10) || 12,
    shown: root.querySelectorAll('.memory-card').length,
    hasNext: initialPage < initialPages,
    nextPage: initialPage + 1,
    loading: false
  };

  function makeEl(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function showError(message) {
    if (!statusEl) return;
    statusEl.textContent = message + ' Refresh the page and try again.';
    statusEl.classList.add('is-error');
  }

  function clearError() {
    if (!statusEl) return;
    statusEl.textContent = '';
    statusEl.classList.remove('is-error');
  }

  function reindexCards() {
    var cards = root.querySelectorAll('.memory-card');
    for (var i = 0; i < cards.length; i += 1) cards[i].dataset.index = String(i);
  }

  function createCard(item, index) {
    var isVideo = item.media_type === 'video';
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'memory-card' + (isVideo ? ' memory-card--video' : '');
    var ds = btn.dataset;
    ds.index = String(index);
    ds.id = String(item.id);
    ds.type = item.media_type;
    ds.caption = item.caption || '';
    ds.categoryLabel = item.category_label || '';
    ds.dateLabel = item.date_label || '';
    ds.thumbUrl = item.thumb_url || '';
    ds.displayUrl = item.display_url || '';
    ds.streamUrl = item.stream_url || '';
    ds.posterUrl = item.poster_url || '';
    ds.durationLabel = item.duration_label || '';
    ds.downloadUrl = item.download_url || '';
    ds.hasThumb = item.has_thumbnail ? '1' : '0';
    btn.setAttribute('aria-label', 'Open ' + (isVideo ? 'film' : 'photograph') + (item.caption ? ': ' + item.caption : ''));

    var frame = makeEl('span', 'memory-card__frame');
    frame.style.aspectRatio = String(item.aspect_ratio || (isVideo ? 16 / 9 : 4 / 3));

    if (item.has_thumbnail) {
      var img = document.createElement('img');
      img.className = 'memory-card__img';
      img.src = item.thumb_url;
      img.alt = item.caption || ((isVideo ? 'Film' : 'Photograph') + ' from ' + item.date_label);
      img.loading = 'lazy';
      img.decoding = 'async';
      img.width = item.width || 800;
      img.height = item.height || 600;
      frame.appendChild(img);
    } else {
      var placeholder = makeEl('span', 'memory-card__placeholder');
      placeholder.setAttribute('aria-hidden', 'true');
      placeholder.innerHTML = '<svg viewBox="0 0 32 32" width="28" height="28"><path d="M6 8h20v16H6zM6 14h20M12 8v16M20 8v16" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
      placeholder.appendChild(makeEl('span', '', isVideo ? 'Film' : 'Photograph'));
      frame.appendChild(placeholder);
    }

    if (isVideo) {
      var play = makeEl('span', 'memory-card__play');
      play.setAttribute('aria-hidden', 'true');
      play.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20"><path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg>';
      frame.appendChild(play);
      if (item.duration_label) frame.appendChild(makeEl('span', 'memory-card__duration', item.duration_label));
    }
    frame.appendChild(makeEl('span', 'memory-card__view', 'View'));

    var meta = makeEl('span', 'memory-card__meta');
    meta.appendChild(makeEl('span', 'memory-card__caption', item.caption || 'Untitled frame'));
    var sub = makeEl('span', 'memory-card__sub');
    sub.appendChild(makeEl('span', '', item.date_label));
    sub.appendChild(makeEl('span', '', item.category_label));
    meta.appendChild(sub);

    btn.appendChild(frame);
    btn.appendChild(meta);
    return btn;
  }

  function animateCards(cards) {
    if (!gsap || reduced || !cards.length) return;
    gsap.from(cards, {
      y: 30,
      autoAlpha: 0,
      duration: 0.65,
      stagger: 0.045,
      ease: 'power2.out',
      clearProps: 'all'
    });
  }

  function syncSummary() {
    if (shownCount) shownCount.textContent = String(state.shown);
    if (totalCount) totalCount.textContent = String(state.total);
    if (visibleCount) visibleCount.textContent = String(state.shown);
    root.dataset.filter = state.filter;
    root.dataset.page = String(state.page);
    root.dataset.pages = String(state.pages);
    root.dataset.total = String(state.total);
    root.dataset.shown = String(state.shown);
  }

  function updateEmptyCopy() {
    if (!emptyState) return;
    if (state.filter === 'all') {
      if (emptyTitle) emptyTitle.textContent = 'This chapter is waiting for its first frame.';
      if (emptyText) emptyText.textContent = 'Photographs and films will appear here as soon as they are added in the studio.';
    } else {
      if (emptyTitle) emptyTitle.textContent = 'Nothing under this filter. Yet.';
      if (emptyText) emptyText.textContent = 'Try another filter, or step back and look at everything this chapter holds.';
    }
    if (resetFilterLink) resetFilterLink.hidden = state.filter === 'all';
  }

  function updateFilterUI() {
    filterLinks.forEach(function (link) {
      var active = link.dataset.filter === state.filter;
      link.classList.toggle('is-active', active);
      if (active) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
  }

  function setBusy(busy) {
    if (body) {
      body.classList.toggle('is-loading', busy);
      body.setAttribute('aria-busy', busy ? 'true' : 'false');
    }
  }

  function refreshTriggers() {
    if (window.ScrollTrigger) window.ScrollTrigger.refresh();
  }

  function applyResult(data, append) {
    var pagination = data.pagination;
    var startIndex = append ? root.querySelectorAll('.memory-card').length : 0;
    var fragment = document.createDocumentFragment();
    var newCards = [];

    if (!append) root.innerHTML = '';

    data.items.forEach(function (item) {
      var card = createCard(item, startIndex + newCards.length);
      fragment.appendChild(card);
      newCards.push(card);
    });
    root.appendChild(fragment);

    state.page = pagination.page;
    state.pages = pagination.pages;
    state.total = pagination.total;
    state.perPage = pagination.per_page;
    state.hasNext = pagination.has_next;
    state.nextPage = pagination.next_page || pagination.page + 1;
    state.shown = root.querySelectorAll('.memory-card').length;

    reindexCards();
    root.hidden = state.shown === 0;
    if (emptyState) emptyState.hidden = state.shown !== 0;
    if (foot) foot.hidden = state.shown === 0;
    if (loadMore) {
      loadMore.hidden = !state.hasNext;
      loadMore.setAttribute('href', state.hasNext ? '?filter=' + encodeURIComponent(state.filter) + '&page=' + state.nextPage : '#');
    }
    if (galleryEnd) galleryEnd.hidden = !(state.shown > 0 && !state.hasNext);
    syncSummary();
    updateEmptyCopy();
    animateCards(newCards);
    refreshTriggers();
  }

  function fetchPage(filter, page) {
    var url = apiUrl + '?filter=' + encodeURIComponent(filter) + '&page=' + encodeURIComponent(page);
    return fetch(url, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' }
    }).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (data) {
        if (!response.ok || !data || !data.ok) {
          throw new Error((data && data.error) || 'The memories could not be loaded.');
        }
        return data;
      });
    });
  }

  function pushHistory(filter) {
    if (!window.history || !window.history.pushState) return;
    var url = new URL(window.location.href);
    url.searchParams.delete('page');
    if (filter === 'all') url.searchParams.delete('filter');
    else url.searchParams.set('filter', filter);
    url.hash = '';
    window.history.pushState({ filter: filter }, '', url.pathname + url.search);
  }

  function loadFilter(filter, options) {
    options = options || {};
    if (state.loading) return;
    state.loading = true;
    setBusy(true);
    clearError();

    fetchPage(filter, 1).then(function (data) {
      state.filter = filter;
      applyResult(data, false);
      updateFilterUI();
      if (options.push !== false) pushHistory(filter);
      if (body && body.getBoundingClientRect().top < 0 && body.scrollIntoView) {
        body.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
      }
    }).catch(function (error) {
      showError(error.message);
    }).then(function () {
      state.loading = false;
      setBusy(false);
    });
  }

  function loadNextPage() {
    if (state.loading || !state.hasNext) return;
    state.loading = true;
    setBusy(true);
    clearError();

    fetchPage(state.filter, state.nextPage).then(function (data) {
      applyResult(data, true);
    }).catch(function (error) {
      showError(error.message);
    }).then(function () {
      state.loading = false;
      setBusy(false);
    });
  }

  // Filter chips -----------------------------------------------------------------
  filterLinks.forEach(function (link) {
    link.addEventListener('click', function (event) {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
      event.preventDefault();
      loadFilter(link.dataset.filter, { push: true });
    });
  });

  if (resetFilterLink) {
    resetFilterLink.addEventListener('click', function (event) {
      event.preventDefault();
      loadFilter('all', { push: true });
    });
  }

  if (loadMore) {
    loadMore.addEventListener('click', function (event) {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
      event.preventDefault();
      loadNextPage();
    });
  }

  window.addEventListener('popstate', function () {
    var params = new URLSearchParams(window.location.search);
    var wanted = params.get('filter') || 'all';
    var allowed = filterLinks.map(function (link) { return link.dataset.filter; });
    if (allowed.indexOf(wanted) === -1) wanted = 'all';
    if (wanted !== state.filter) loadFilter(wanted, { push: false });
  });

  // ---------------------------------------------------------------------------
  // Lightbox
  // ---------------------------------------------------------------------------
  var lb = {
    backdrop: lightbox.querySelector('.lightbox__backdrop'),
    close: lightbox.querySelector('.lightbox__bar [data-lightbox-close]'),
    closeButtons: lightbox.querySelectorAll('[data-lightbox-close]'),
    index: lightbox.querySelector('[data-lb-index]'),
    total: lightbox.querySelector('[data-lb-total]'),
    zoomBtn: lightbox.querySelector('[data-lb-zoom]'),
    download: lightbox.querySelector('[data-lb-download]'),
    prev: lightbox.querySelector('[data-lb-prev]'),
    next: lightbox.querySelector('[data-lb-next]'),
    stage: lightbox.querySelector('[data-lb-stage]'),
    figure: lightbox.querySelector('[data-lb-figure]'),
    media: lightbox.querySelector('[data-lb-media]'),
    image: lightbox.querySelector('[data-lb-image]'),
    video: lightbox.querySelector('[data-lb-video]'),
    caption: lightbox.querySelector('[data-lb-caption]'),
    date: lightbox.querySelector('[data-lb-date]'),
    category: lightbox.querySelector('[data-lb-category]')
  };

  var lbIndex = 0;
  var lastFocus = null;
  var closing = false;

  var zoomed = false;
  var panX = 0;
  var panY = 0;
  var dragging = false;
  var dragMoved = false;
  var dragStart = { x: 0, y: 0, panX: 0, panY: 0 };
  var maxPanX = 0;
  var maxPanY = 0;
  var touchStart = null;
  var preloaded = {};

  function getItems() {
    return Array.prototype.map.call(root.querySelectorAll('.memory-card'), function (card) {
      return {
        type: card.dataset.type,
        caption: card.dataset.caption || '',
        categoryLabel: card.dataset.categoryLabel || '',
        dateLabel: card.dataset.dateLabel || '',
        thumbUrl: card.dataset.thumbUrl || '',
        displayUrl: card.dataset.displayUrl || '',
        streamUrl: card.dataset.streamUrl || '',
        posterUrl: card.dataset.posterUrl || '',
        downloadUrl: card.dataset.downloadUrl || ''
      };
    });
  }

  function preloadNeighbours(items) {
    if (items.length < 2) return;
    [lbIndex - 1, lbIndex + 1].forEach(function (i) {
      var item = items[(i + items.length) % items.length];
      if (item && item.type === 'photo' && item.displayUrl && !preloaded[item.displayUrl]) {
        preloaded[item.displayUrl] = true;
        var preload = new Image();
        preload.src = item.displayUrl;
      }
    });
  }

  function stopVideo() {
    if (!lb.video) return;
    try { lb.video.pause(); } catch (e) { /* noop */ }
    lb.video.removeAttribute('src');
    lb.video.removeAttribute('poster');
    try { lb.video.load(); } catch (e) { /* noop */ }
    lb.video.hidden = true;
  }

  function applyPan() {
    if (gsap) {
      gsap.set(lb.image, { x: panX, y: panY });
    } else {
      lb.image.style.transform = 'translate(' + panX + 'px, ' + panY + 'px) scale(2)';
    }
  }

  function resetZoom(animate) {
    zoomed = false;
    panX = 0;
    panY = 0;
    dragging = false;
    if (lb.media) lb.media.classList.remove('is-zoomed');
    if (lb.image) {
      lb.image.classList.remove('is-zoomed', 'is-dragging');
      if (gsap) {
        gsap.killTweensOf(lb.image);
        if (animate && !reduced) {
          gsap.to(lb.image, { scale: 1, x: 0, y: 0, duration: 0.32, ease: 'power3.out', clearProps: 'transform' });
        } else {
          gsap.set(lb.image, { clearProps: 'transform' });
        }
      } else {
        lb.image.style.transition = animate ? 'transform .3s ease' : 'none';
        lb.image.style.transform = '';
        lb.image.style.transformOrigin = '';
        lb.image.style.transition = '';
      }
    }
    if (lb.zoomBtn) {
      lb.zoomBtn.setAttribute('aria-pressed', 'false');
      lb.zoomBtn.setAttribute('aria-label', 'Zoom photograph');
    }
  }

  function toggleZoom(event) {
    if (!lb.image || lb.image.hidden) return;
    if (zoomed) {
      resetZoom(true);
      return;
    }
    zoomed = true;
    panX = 0;
    panY = 0;
    var originX = 50;
    var originY = 50;
    var fromPointer = event && typeof event.clientX === 'number' && event.currentTarget === lb.image;
    if (fromPointer) {
      var rect = lb.image.getBoundingClientRect();
      if (rect.width && rect.height) {
        originX = Math.max(0, Math.min(100, ((event.clientX - rect.left) / rect.width) * 100));
        originY = Math.max(0, Math.min(100, ((event.clientY - rect.top) / rect.height) * 100));
      }
    }
    lb.image.style.transformOrigin = originX + '% ' + originY + '%';
    lb.media.classList.add('is-zoomed');
    lb.image.classList.add('is-zoomed');
    lb.zoomBtn.setAttribute('aria-pressed', 'true');
    lb.zoomBtn.setAttribute('aria-label', 'Zoom out of photograph');

    if (gsap) {
      gsap.to(lb.image, { scale: 2, x: 0, y: 0, duration: reduced ? 0 : 0.4, ease: 'power3.out', overwrite: true });
    } else {
      lb.image.style.transition = 'transform .35s cubic-bezier(.16, 1, .3, 1)';
      lb.image.style.transform = 'translate(0px, 0px) scale(2)';
    }
  }

  function renderLightbox(animate) {
    var items = getItems();
    var total = items.length;
    if (!total) {
      closeLightbox();
      return;
    }
    lbIndex = ((lbIndex % total) + total) % total;
    var item = items[lbIndex];

    stopVideo();
    resetZoom(false);

    lb.image.hidden = true;
    lb.video.hidden = true;

    if (item.type === 'video') {
      lb.video.hidden = false;
      if (item.posterUrl) lb.video.poster = item.posterUrl;
      lb.video.src = item.streamUrl;
      lb.video.load();
      lb.zoomBtn.hidden = true;
    } else {
      lb.image.hidden = false;
      lb.image.alt = item.caption || 'Photograph from ' + item.dateLabel;
      lb.image.src = item.displayUrl || item.thumbUrl;
      lb.zoomBtn.hidden = false;
    }

    lb.index.textContent = String(lbIndex + 1);
    lb.total.textContent = String(total);
    lb.caption.textContent = item.caption || 'Untitled frame';
    lb.date.textContent = item.dateLabel;
    lb.category.textContent = item.categoryLabel;

    // One viewer, both media types: the download button always saves the
    // original upload (photo or video), never the resized preview.
    if (lb.download) {
      if (item.downloadUrl) {
        lb.download.href = item.downloadUrl;
        lb.download.setAttribute('download', '');
        lb.download.hidden = false;
        lb.download.setAttribute(
          'aria-label',
          item.type === 'video' ? 'Download video' : 'Download photograph'
        );
        lb.download.title = item.type === 'video' ? 'Download original video' : 'Download original photograph';
      } else {
        lb.download.hidden = true;
      }
    }

    var single = total <= 1;
    lb.prev.hidden = single;
    lb.next.hidden = single;
    lb.prev.disabled = single;
    lb.next.disabled = single;
    lightbox.setAttribute('aria-label', 'Memory ' + (lbIndex + 1) + ' of ' + total);

    if (animate && gsap && !reduced) {
      gsap.fromTo(lb.media, { autoAlpha: 0.2 }, { autoAlpha: 1, duration: 0.32, ease: 'power2.out', overwrite: true, clearProps: 'opacity,visibility' });
    }
    preloadNeighbours(items);
  }

  function openLightbox(index, trigger) {
    lastFocus = trigger || document.activeElement;
    closing = false;
    lbIndex = index;
    lightbox.hidden = false;
    document.body.classList.add('lightbox-open');
    renderLightbox(false);

    if (gsap && !reduced) {
      gsap.killTweensOf(lightbox);
      gsap.killTweensOf(lb.figure);
      gsap.fromTo(lightbox, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.28, ease: 'power2.out', overwrite: true });
      gsap.fromTo(
        lb.figure,
        { y: 28, scale: 0.975, autoAlpha: 0 },
        { y: 0, scale: 1, autoAlpha: 1, duration: 0.5, ease: 'power3.out', delay: 0.04, clearProps: 'transform,opacity,visibility', overwrite: true }
      );
    }
    lb.close.focus({ preventScroll: true });
  }

  function finalizeClose() {
    closing = false;
    lightbox.hidden = true;
    document.body.classList.remove('lightbox-open');
    if (gsap) gsap.set(lightbox, { clearProps: 'opacity,visibility' });
    if (lastFocus && document.contains(lastFocus)) {
      lastFocus.focus({ preventScroll: true });
    }
    lastFocus = null;
  }

  function closeLightbox() {
    if (lightbox.hidden || closing) return;
    closing = true;
    stopVideo();
    resetZoom(false);
    if (gsap && !reduced) {
      gsap.killTweensOf(lb.figure);
      gsap.to(lightbox, {
        autoAlpha: 0,
        duration: 0.22,
        ease: 'power2.in',
        overwrite: true,
        onComplete: finalizeClose
      });
    } else {
      finalizeClose();
    }
  }

  function step(direction) {
    if (lightbox.hidden) return;
    var total = root.querySelectorAll('.memory-card').length;
    if (total <= 1) return;
    lbIndex = (lbIndex + direction + total) % total;
    renderLightbox(true);
  }

  // Gallery click delegation -----------------------------------------------------
  root.addEventListener('click', function (event) {
    var card = event.target.closest('.memory-card');
    if (!card || !root.contains(card)) return;
    var cards = Array.prototype.slice.call(root.querySelectorAll('.memory-card'));
    var index = cards.indexOf(card);
    if (index >= 0) openLightbox(index, card);
  });

  // Lightbox controls --------------------------------------------------------------
  Array.prototype.forEach.call(lb.closeButtons, function (button) {
    button.addEventListener('click', closeLightbox);
  });
  lb.prev.addEventListener('click', function () { step(-1); });
  lb.next.addEventListener('click', function () { step(1); });
  lb.zoomBtn.addEventListener('click', function (event) {
    event.stopPropagation();
    toggleZoom(null);
  });

  lb.image.addEventListener('click', function (event) {
    if (dragMoved) {
      dragMoved = false;
      return;
    }
    toggleZoom(event);
  });

  lb.image.addEventListener('pointerdown', function (event) {
    if (!zoomed || (event.pointerType === 'mouse' && event.button !== 0)) return;
    event.preventDefault();
    dragging = true;
    dragMoved = false;
    dragStart.x = event.clientX;
    dragStart.y = event.clientY;
    dragStart.panX = panX;
    dragStart.panY = panY;
    var rect = lb.image.getBoundingClientRect();
    maxPanX = rect.width / 4;
    maxPanY = rect.height / 4;
    try { lb.image.setPointerCapture(event.pointerId); } catch (e) { /* noop */ }
    lb.image.classList.add('is-dragging');
  });

  lb.image.addEventListener('pointermove', function (event) {
    if (!dragging) return;
    var dx = event.clientX - dragStart.x;
    var dy = event.clientY - dragStart.y;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) dragMoved = true;
    panX = Math.max(-maxPanX, Math.min(maxPanX, dragStart.panX + dx));
    panY = Math.max(-maxPanY, Math.min(maxPanY, dragStart.panY + dy));
    applyPan();
  });

  function endDrag(event) {
    if (!dragging) return;
    dragging = false;
    lb.image.classList.remove('is-dragging');
    try { lb.image.releasePointerCapture(event.pointerId); } catch (e) { /* noop */ }
  }
  lb.image.addEventListener('pointerup', endDrag);
  lb.image.addEventListener('pointercancel', endDrag);

  // Touch swipe between memories (only when the photo is not zoomed) ---------------
  lb.stage.addEventListener('touchstart', function (event) {
    if (event.touches.length !== 1 || zoomed) {
      touchStart = null;
      return;
    }
    var touch = event.touches[0];
    touchStart = { x: touch.clientX, y: touch.clientY, target: event.target };
  }, { passive: true });

  lb.stage.addEventListener('touchend', function (event) {
    if (!touchStart) return;
    var start = touchStart;
    touchStart = null;
    if (start.target && start.target.closest && start.target.closest('video')) return;
    var touch = event.changedTouches[0];
    var dx = touch.clientX - start.x;
    var dy = touch.clientY - start.y;
    if (Math.abs(dx) >= 52 && Math.abs(dx) > Math.abs(dy) * 1.4) {
      step(dx < 0 ? 1 : -1);
    }
  }, { passive: true });

  // Keyboard navigation + focus trap ------------------------------------------------
  function focusableInLightbox() {
    var nodes = lightbox.querySelectorAll('button:not([hidden]):not([disabled]), video[controls], [href], input, select, textarea');
    return Array.prototype.filter.call(nodes, function (el) {
      return !el.hidden && el.offsetParent !== null;
    });
  }

  document.addEventListener('keydown', function (event) {
    if (lightbox.hidden) return;
    if (document.fullscreenElement) return;

    if (event.key === 'Escape') {
      event.preventDefault();
      closeLightbox();
      return;
    }
    if (event.key === 'Tab') {
      var focusable = focusableInLightbox();
      if (!focusable.length) {
        event.preventDefault();
        lb.close.focus();
        return;
      }
      var first = focusable[0];
      var last = focusable[focusable.length - 1];
      var active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || !lightbox.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !lightbox.contains(active)) {
        event.preventDefault();
        first.focus();
      }
      return;
    }

    var tag = (event.target && event.target.tagName ? event.target.tagName : '').toLowerCase();
    if (tag === 'video' || tag === 'input' || tag === 'textarea' || tag === 'select' || (event.target && event.target.isContentEditable)) return;
    if (event.ctrlKey || event.metaKey || event.altKey) return;

    if (event.key === 'ArrowRight') {
      event.preventDefault();
      step(1);
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      step(-1);
    } else if ((event.key === 'z' || event.key === 'Z') && !lb.image.hidden) {
      event.preventDefault();
      toggleZoom(null);
    }
  });
})();
