/* Studio behaviour: navigation, confirmations, form previews and uploads. */
(function () {
  'use strict';

  // ---------------------------------------------------------------------------
  // Mobile navigation
  // ---------------------------------------------------------------------------
  var side = document.querySelector('[data-admin-side]');
  var sideToggle = document.querySelector('[data-admin-toggle]');
  if (side && sideToggle) {
    sideToggle.addEventListener('click', function () {
      var open = side.classList.toggle('is-open');
      sideToggle.setAttribute('aria-expanded', String(open));
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && side.classList.contains('is-open')) {
        side.classList.remove('is-open');
        sideToggle.setAttribute('aria-expanded', 'false');
        sideToggle.focus();
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Destructive action confirmations
  // ---------------------------------------------------------------------------
  document.querySelectorAll('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (event) {
      if (!window.confirm(form.dataset.confirm)) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    });
  });

  // ---------------------------------------------------------------------------
  // Group form: live cover and name preview
  // ---------------------------------------------------------------------------
  var groupForm = document.querySelector('[data-group-form]');
  if (groupForm) {
    var coverInput = groupForm.querySelector('[data-cover-input]');
    var coverPreview = groupForm.querySelector('[data-cover-preview]');
    var coverPlaceholder = groupForm.querySelector('[data-cover-placeholder]');
    var nameInput = groupForm.querySelector('[data-group-name-input]');
    var namePreview = groupForm.querySelector('[data-group-name-preview]');
    var previewUrl = null;

    if (coverInput && coverPreview && coverPlaceholder) {
      coverInput.addEventListener('change', function () {
        var file = coverInput.files && coverInput.files[0];
        if (!file) return;
        if (file.type && file.type.indexOf('image/') !== 0) return;
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = URL.createObjectURL(file);
        coverPreview.src = previewUrl;
        coverPreview.hidden = false;
        coverPlaceholder.hidden = true;
      });
    }

    if (nameInput && namePreview) {
      nameInput.addEventListener('input', function () {
        var value = nameInput.value.trim();
        namePreview.textContent = value || 'Untitled chapter';
      });
    }

    window.addEventListener('pagehide', function () {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    });
  }

  // ---------------------------------------------------------------------------
  // Uploader
  // ---------------------------------------------------------------------------
  var uploaderRoot = document.querySelector('[data-uploader]');
  if (uploaderRoot) initUploader(uploaderRoot);

  function initUploader(root) {
    var csrfMeta = document.querySelector('meta[name="csrf-token"]');
    var csrfToken = csrfMeta ? csrfMeta.content : '';
    var cfg = {
      uploadUrl: root.dataset.uploadUrl,
      libraryUrl: root.dataset.libraryUrl,
      maxPhotoBytes: parseInt(root.dataset.maxPhotoBytes, 10) || 0,
      maxVideoBytes: parseInt(root.dataset.maxVideoBytes, 10) || 0,
      maxFiles: parseInt(root.dataset.maxFiles, 10) || 30,
      maxTotalBytes: parseInt(root.dataset.maxTotalBytes, 10) || 0,
      imageExts: (root.dataset.imageExts || '').split(','),
      videoExts: (root.dataset.videoExts || '').split(',')
    };
    // Leave headroom for multipart boundaries and form fields.
    cfg.batchCap = Math.max(0, cfg.maxTotalBytes - 1048576);

    var el = {
      group: root.querySelector('[data-upload-group]'),
      category: root.querySelector('[data-upload-category]'),
      date: root.querySelector('[data-upload-date]'),
      defaultCaption: root.querySelector('[data-upload-default-caption]'),
      dropzone: root.querySelector('[data-dropzone]'),
      fileInput: root.querySelector('[data-file-input]'),
      list: root.querySelector('[data-upload-list]'),
      empty: root.querySelector('[data-queue-empty]'),
      summary: root.querySelector('[data-queue-summary]'),
      clear: root.querySelector('[data-clear-queue]'),
      submit: root.querySelector('[data-upload-submit]'),
      publish: root.querySelector('[data-upload-publish]'),
      progress: root.querySelector('[data-upload-progress]'),
      progressLabel: root.querySelector('[data-progress-label]'),
      progressPercent: root.querySelector('[data-progress-percent]'),
      progressBar: root.querySelector('[data-progress-bar]'),
      progressTrack: root.querySelector('[data-progress-track]'),
      result: root.querySelector('[data-upload-result]')
    };

    var queue = [];
    var nextId = 1;
    var uploading = false;
    var activeXhr = null;

    function formatBytes(bytes) {
      var value = Number(bytes) || 0;
      var units = ['B', 'KB', 'MB', 'GB'];
      var unit = 0;
      while (value >= 1024 && unit < units.length - 1) {
        value /= 1024;
        unit += 1;
      }
      return (unit === 0 ? Math.round(value) : value.toFixed(1)) + ' ' + units[unit];
    }

    function extensionOf(name) {
      var index = name.lastIndexOf('.');
      return index >= 0 ? name.slice(index).toLowerCase() : '';
    }

    function fileKey(file) {
      return file.name + '|' + file.size + '|' + file.lastModified;
    }

    function currentSize() {
      return queue.reduce(function (sum, item) { return sum + item.file.size; }, 0);
    }

    function makeEl(tag, className, text) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = text;
      return node;
    }

    function setProgress(percent, label) {
      var pct = Math.max(0, Math.min(100, Math.round(percent)));
      el.progressBar.style.width = pct + '%';
      el.progressPercent.textContent = pct + '%';
      el.progressTrack.setAttribute('aria-valuenow', String(pct));
      if (label) el.progressLabel.textContent = label;
      el.progress.classList.toggle('is-complete', pct >= 100);
    }

    function hideResult() {
      el.result.hidden = true;
      el.result.className = 'upload-result';
      el.result.innerHTML = '';
    }

    function showResult(options) {
      var result = el.result;
      result.hidden = false;
      result.className = 'upload-result upload-result--' + (options.tone || 'info');
      result.innerHTML = '';
      result.appendChild(makeEl('p', 'upload-result__title', options.title));

      if (options.lines && options.lines.length) {
        var list = document.createElement('ul');
        list.className = 'upload-result__list';
        options.lines.slice(0, 12).forEach(function (line) {
          list.appendChild(makeEl('li', '', line));
        });
        if (options.lines.length > 12) {
          list.appendChild(makeEl('li', '', '…and ' + (options.lines.length - 12) + ' more.'));
        }
        result.appendChild(list);
      }

      if (options.links && options.links.length) {
        var actions = document.createElement('div');
        actions.className = 'upload-result__actions';
        options.links.forEach(function (link) {
          var anchor = document.createElement('a');
          anchor.className = 'btn btn--small ' + (link.primary ? 'btn--light' : 'btn--ghost');
          anchor.href = link.href;
          anchor.textContent = link.label;
          actions.appendChild(anchor);
        });
        result.appendChild(actions);
      }
    }

    function updateControls() {
      var empty = queue.length === 0;
      el.summary.textContent = empty
        ? 'No files chosen yet.'
        : queue.length + ' file' + (queue.length === 1 ? '' : 's') + ' queued, ' + formatBytes(currentSize()) + '.';
      el.empty.hidden = !empty;
      el.submit.disabled = uploading || empty;
      el.clear.disabled = uploading || empty;

      el.group.disabled = uploading;
      el.category.disabled = uploading;
      el.date.disabled = uploading;
      el.defaultCaption.disabled = uploading;

      el.dropzone.classList.toggle('is-disabled', uploading);
      el.dropzone.setAttribute('aria-disabled', String(uploading));
      el.submit.textContent = uploading ? 'Uploading…' : 'Upload memories';
      if (!uploading) {
        var arrow = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        arrow.setAttribute('viewBox', '0 0 20 20');
        arrow.setAttribute('width', '16');
        arrow.setAttribute('height', '16');
        arrow.setAttribute('aria-hidden', 'true');
        var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M4 10h11M10.5 5.5 15 10l-4.5 4.5');
        path.setAttribute('fill', 'none');
        path.setAttribute('stroke', 'currentColor');
        path.setAttribute('stroke-width', '1.5');
        arrow.appendChild(path);
        el.submit.appendChild(document.createTextNode(' '));
        el.submit.appendChild(arrow);
      }
    }

    function syncItemControls() {
      Array.prototype.forEach.call(el.list.querySelectorAll('input, button'), function (control) {
        control.disabled = uploading;
      });
    }

    function renderQueue() {
      el.list.innerHTML = '';
      var fragment = document.createDocumentFragment();

      queue.forEach(function (item) {
        var li = makeEl('li', 'upload-item' + (item.error ? ' is-error' : ''));
        li.dataset.id = String(item.id);

        var thumb = makeEl('div', 'upload-item__thumb');
        if (item.previewUrl) {
          var image = document.createElement('img');
          image.src = item.previewUrl;
          image.alt = '';
          thumb.appendChild(image);
        } else {
          thumb.innerHTML = '<svg viewBox="0 0 40 40" width="28" height="28" aria-hidden="true"><rect x="5" y="9" width="30" height="22" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M16 15v10l9-5z" fill="currentColor"/></svg>';
          thumb.classList.add('upload-item__thumb--video');
        }
        li.appendChild(thumb);

        var main = makeEl('div', 'upload-item__main');
        var top = makeEl('div', 'upload-item__top');
        top.appendChild(makeEl('span', 'upload-item__name', item.file.name));
        top.appendChild(makeEl('span', 'upload-item__size', (item.kind === 'video' ? 'Film' : 'Photo') + ' / ' + formatBytes(item.file.size)));
        main.appendChild(top);

        var caption = document.createElement('input');
        caption.type = 'text';
        caption.className = 'field-input upload-item__caption';
        caption.maxLength = 500;
        caption.placeholder = 'Add a caption (optional)';
        caption.value = item.caption;
        caption.setAttribute('aria-label', 'Caption for ' + item.file.name);
        caption.disabled = uploading;
        caption.addEventListener('input', function () {
          item.caption = caption.value;
        });
        main.appendChild(caption);

        if (item.error) main.appendChild(makeEl('p', 'upload-item__error', item.error));
        li.appendChild(main);

        var remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'upload-item__remove';
        remove.setAttribute('aria-label', 'Remove ' + item.file.name + ' from the queue');
        remove.innerHTML = '&times;';
        remove.disabled = uploading;
        remove.addEventListener('click', function () {
          removeItem(item.id);
        });
        li.appendChild(remove);

        fragment.appendChild(li);
      });

      el.list.appendChild(fragment);
      updateControls();
    }

    function removeItem(id) {
      if (uploading) return;
      for (var i = 0; i < queue.length; i += 1) {
        if (queue[i].id === id) {
          if (queue[i].previewUrl) URL.revokeObjectURL(queue[i].previewUrl);
          queue.splice(i, 1);
          break;
        }
      }
      renderQueue();
    }

    function addFiles(fileList) {
      if (uploading) return;
      var incoming = Array.prototype.slice.call(fileList || []);
      if (!incoming.length) return;

      var errors = [];
      var added = 0;
      var keys = queue.map(function (item) { return fileKey(item.file); });
      var total = currentSize();
      var limitNoted = false;

      incoming.forEach(function (file) {
        if (queue.length >= cfg.maxFiles) {
          if (!limitNoted) {
            errors.push('Only ' + cfg.maxFiles + ' files can be queued in one upload.');
            limitNoted = true;
          }
          return;
        }
        var key = fileKey(file);
        if (keys.indexOf(key) !== -1) {
          errors.push('“' + file.name + '” is already in the queue.');
          return;
        }
        var ext = extensionOf(file.name);
        var isImage = cfg.imageExts.indexOf(ext) !== -1;
        var isVideo = cfg.videoExts.indexOf(ext) !== -1;
        if (!isImage && !isVideo) {
          errors.push('“' + file.name + '” is not a supported photo or video.');
          return;
        }
        if (!file.size) {
          errors.push('“' + file.name + '” is empty.');
          return;
        }
        if (isImage && file.size > cfg.maxPhotoBytes) {
          errors.push('“' + file.name + '” is larger than the ' + formatBytes(cfg.maxPhotoBytes) + ' photo limit.');
          return;
        }
        if (isVideo && file.size > cfg.maxVideoBytes) {
          errors.push('“' + file.name + '” is larger than the ' + formatBytes(cfg.maxVideoBytes) + ' video limit.');
          return;
        }
        if (total + file.size > cfg.batchCap) {
          errors.push('Adding “' + file.name + '” would push this batch over the ' + Math.round(cfg.maxTotalBytes / 1048576) + ' MB upload limit.');
          return;
        }

        queue.push({
          id: nextId++,
          file: file,
          kind: isImage ? 'photo' : 'video',
          caption: '',
          previewUrl: isImage ? URL.createObjectURL(file) : null,
          error: null
        });
        keys.push(key);
        total += file.size;
        added += 1;
      });

      if (added > 0) {
        hideResult();
        el.progress.hidden = true;
        el.progress.classList.remove('is-complete', 'is-error');
      }
      renderQueue();

      if (errors.length) {
        showResult({
          tone: added > 0 ? 'warning' : 'error',
          title: added > 0
            ? 'Added ' + added + ' file' + (added === 1 ? '' : 's') + ', skipped ' + errors.length + '.'
            : 'Nothing was added.',
          lines: errors
        });
      }
    }

    function clearQueue() {
      if (uploading) return;
      queue.forEach(function (item) {
        if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
      });
      queue = [];
      renderQueue();
      hideResult();
      el.progress.hidden = true;
      el.progress.classList.remove('is-complete', 'is-error');
      setProgress(0, 'Uploading…');
      el.fileInput.value = '';
    }

    function uploadFailed(message, lines) {
      uploading = false;
      activeXhr = null;
      updateControls();
      syncItemControls();
      el.progress.classList.remove('is-complete');
      el.progress.classList.add('is-error');
      setProgress(0, 'Upload failed');
      showResult({
        tone: 'error',
        title: 'Upload failed',
        lines: [message].concat(lines || []).filter(Boolean)
      });
    }

    function handleResponse(data, status) {
      uploading = false;
      activeXhr = null;

      if (!data) {
        updateControls();
        syncItemControls();
        el.progress.classList.remove('is-complete');
        el.progress.classList.add('is-error');
        setProgress(0, 'Upload failed');
        showResult({
          tone: 'error',
          title: 'Upload failed',
          lines: [status === 413
            ? 'This batch is larger than the server accepts. Remove a few files and try again.'
            : 'The server returned an unexpected response (status ' + status + '). Nothing was added.']
        });
        return;
      }

      var uploaded = Array.isArray(data.uploaded) ? data.uploaded : [];
      var errors = Array.isArray(data.errors) ? data.errors : [];

      if (!uploaded.length) {
        var lines = errors.length
          ? errors.map(function (error) { return error.filename + ': ' + error.error; })
          : [data.error || 'The upload did not complete. Nothing was added.'];
        el.progress.hidden = true;
        el.progress.classList.remove('is-complete', 'is-error', 'is-complete');
        updateControls();
        syncItemControls();
        showResult({ tone: 'error', title: 'Nothing was uploaded', lines: lines });
        return;
      }

      var uploadedIds = {};
      uploaded.forEach(function (item) {
        if (item.client_id) uploadedIds[String(item.client_id)] = true;
      });
      var errorById = {};
      errors.forEach(function (error) {
        if (error.client_id) errorById[String(error.client_id)] = error.error;
      });

      var removedIds = [];
      queue = queue.filter(function (item) {
        var done = uploadedIds[String(item.id)] === true;
        if (done) {
          removedIds.push(item.id);
          if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
        } else if (errorById[String(item.id)]) {
          item.error = errorById[String(item.id)];
        }
        return !done;
      });

      // Fallback for servers that do not echo client ids.
      if (!removedIds.length) {
        var uploadedNames = uploaded.map(function (item) { return item.original_filename; });
        queue = queue.filter(function (item) {
          return uploadedNames.indexOf(item.file.name) === -1;
        });
      }
      // Surface errors for queued files that were not matched by client id.
      if (queue.length) {
        errors.forEach(function (error) {
          if (error.client_id) return;
          queue.forEach(function (item) {
            if (item.file.name === error.filename && !item.error) item.error = error.error;
          });
        });
      }

      renderQueue();
      el.progress.hidden = false;
      el.progress.classList.remove('is-error');
      el.progress.classList.add('is-complete');
      var groupName = data.group ? data.group.name : 'this group';
      setProgress(100, data.uploaded_count + ' of ' + (data.uploaded_count + data.error_count) + ' file' + ((data.uploaded_count + data.error_count) === 1 ? '' : 's') + ' added');

      var errorLines = errors.map(function (error) { return error.filename + ': ' + error.error; });
      var links = [];
      if (data.group && data.group.id) {
        links.push({
          label: 'View in library',
          href: cfg.libraryUrl + '?group=' + encodeURIComponent(data.group.id),
          primary: true
        });
      }

      if (errorLines.length) {
        showResult({
          tone: 'warning',
          title: data.uploaded_count + ' added to ' + groupName + '. ' + data.error_count + ' need' + (data.error_count === 1 ? 's' : '') + ' attention.',
          lines: errorLines,
          links: links
        });
      } else {
        el.defaultCaption.value = '';
        showResult({
          tone: 'success',
          title: data.uploaded_count + ' memor' + (data.uploaded_count === 1 ? 'y' : 'ies') + ' added to ' + groupName + '.',
          lines: ['Original files are stored safely and thumbnails are ready.'],
          links: links
        });
      }
    }

    function startUpload() {
      if (uploading || !queue.length) return;
      var groupId = el.group.value;
      if (!groupId) {
        showResult({ tone: 'error', title: 'Choose a group first.', lines: ['Every memory needs a group before it can be uploaded.'] });
        el.group.focus();
        return;
      }
      var capturedAt = el.date.value;
      if (!capturedAt) {
        showResult({ tone: 'error', title: 'Choose a date for these memories.', lines: ['The date is shown under each frame in the gallery.'] });
        el.date.focus();
        return;
      }
      if (currentSize() > cfg.batchCap) {
        showResult({
          tone: 'error',
          title: 'This batch is too large.',
          lines: ['The total upload limit is ' + Math.round(cfg.maxTotalBytes / 1048576) + ' MB. Remove a few files or split the upload into two batches.']
        });
        return;
      }

      var defaultCaption = el.defaultCaption.value.trim();
      var captions = queue.map(function (item) { return item.caption.trim() || defaultCaption; });
      var ids = queue.map(function (item) { return String(item.id); });

      var form = new FormData();
      form.append('group_id', groupId);
      form.append('category', el.category.value);
      form.append('captured_at', capturedAt);
      form.append('caption', defaultCaption);
      form.append('captions', JSON.stringify(captions));
      form.append('client_ids', JSON.stringify(ids));
      queue.forEach(function (item) {
        form.append('files', item.file, item.file.name);
      });

      uploading = true;
      hideResult();
      updateControls();
      syncItemControls();
      el.progress.hidden = false;
      el.progress.classList.remove('is-error', 'is-complete');
      setProgress(0, 'Uploading ' + queue.length + ' file' + (queue.length === 1 ? '' : 's') + '…');

      var xhr = new XMLHttpRequest();
      activeXhr = xhr;
      xhr.open('POST', cfg.uploadUrl, true);
      xhr.setRequestHeader('X-CSRFToken', csrfToken);
      xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
      xhr.setRequestHeader('Accept', 'application/json');

      xhr.upload.addEventListener('progress', function (event) {
        if (!event.lengthComputable) return;
        var pct = Math.min(99, Math.round((event.loaded / event.total) * 100));
        setProgress(pct, 'Sending ' + formatBytes(event.loaded) + ' of ' + formatBytes(event.total) + '…');
      });
      xhr.upload.addEventListener('load', function () {
        setProgress(99, 'Finishing and building thumbnails…');
      });
      xhr.addEventListener('load', function () {
        var status = xhr.status;
        var data = null;
        try {
          data = JSON.parse(xhr.responseText);
        } catch (error) {
          data = null;
        }
        handleResponse(data, status);
      });
      xhr.addEventListener('error', function () {
        uploadFailed('The connection dropped before the upload finished. Check your connection and try again.');
      });
      xhr.addEventListener('abort', function () {
        uploadFailed('The upload was cancelled. Nothing was added.');
      });
      xhr.addEventListener('timeout', function () {
        uploadFailed('The upload timed out. Try a smaller batch or check your connection.');
      });

      xhr.send(form);
    }

    // Event wiring -----------------------------------------------------------------
    el.dropzone.addEventListener('click', function () {
      if (!uploading) el.fileInput.click();
    });
    el.dropzone.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        if (!uploading) el.fileInput.click();
      }
    });
    el.fileInput.addEventListener('change', function () {
      addFiles(el.fileInput.files);
      el.fileInput.value = '';
    });

    ['dragenter', 'dragover'].forEach(function (type) {
      el.dropzone.addEventListener(type, function (event) {
        event.preventDefault();
        if (!uploading) el.dropzone.classList.add('is-dragover');
      });
    });
    el.dropzone.addEventListener('dragleave', function (event) {
      if (!el.dropzone.contains(event.relatedTarget)) {
        el.dropzone.classList.remove('is-dragover');
      }
    });
    el.dropzone.addEventListener('drop', function (event) {
      event.preventDefault();
      el.dropzone.classList.remove('is-dragover');
      if (uploading) return;
      if (event.dataTransfer && event.dataTransfer.files) addFiles(event.dataTransfer.files);
    });

    // Stop the browser from navigating away when files are dropped outside the zone.
    ['dragover', 'drop'].forEach(function (type) {
      document.addEventListener(type, function (event) {
        if (!el.dropzone.contains(event.target)) event.preventDefault();
      });
    });

    el.defaultCaption.addEventListener('input', function () {
      if (queue.length) hideResult();
    });

    el.clear.addEventListener('click', clearQueue);
    el.submit.addEventListener('click', startUpload);

    window.addEventListener('beforeunload', function (event) {
      if (uploading) {
        event.preventDefault();
        event.returnValue = '';
        return '';
      }
      return undefined;
    });

    // Initial paint.
    renderQueue();
  }
})();
