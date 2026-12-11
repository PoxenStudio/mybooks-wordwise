(function () {
  'use strict';

  const bridge = window.MyBooksToolBridge || {};
  const i18n = window.MyBooksToolI18n.create();
  const t = (key, params) => i18n.t(key, params);
  const $ = (id) => document.getElementById(id);
  const TASK_KEY = 'wordwise.taskId';
  const FORMAT_TARGET = { AZW3: 'kindle', EPUB: 'epub' };

  const state = {
    books: [],
    book: null,
    fmt: '',
    target: 'epub',
    difficulty: 5,
    gloss: 'zh',
    dictMode: 'default',
    importToLibrary: true,
    taskId: null,
    task: null,
    pollTimer: null,
    saveTimer: null,
  };

  function api(path, options) {
    return bridge.fetch(path, options);
  }

  function apiPost(path, body) {
    return api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
  }

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"]/g, (ch) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;',
    }[ch]));
  }

  function isEnglish(code) {
    return /^(en|eng)([-_].*)?$/i.test(String(code || ''));
  }

  function formatSize(bytes) {
    const size = Number(bytes) || 0;
    if (size >= 1024 * 1024 * 1024) {
      return (size / (1024 * 1024 * 1024)).toFixed(1).replace(/\.0$/, '') + 'GB';
    }
    if (size >= 1024 * 1024) {
      return (size / (1024 * 1024)).toFixed(1).replace(/\.0$/, '') + 'MB';
    }
    if (size >= 1024) {
      return Math.round(size / 1024) + 'KB';
    }
    return size + 'B';
  }

  function errorText(err, fallback) {
    const message = t('err.' + err);
    if (message !== 'err.' + err) {
      return message;
    }
    return fallback ? t('err.internalDetail', { detail: fallback }) : t('err.internal');
  }

  function applyTheme() {
    const theme = bridge.theme === 'dark' ? 'dark' : 'light';
    document.body.setAttribute('data-theme', theme);
  }

  function setStatus(id, text, tone) {
    const node = $(id);
    node.textContent = text || '';
    node.style.color = tone === 'error' ? 'var(--danger)' : (tone === 'success' ? 'var(--success)' : '');
  }

  function activeSeg(selector, attr, value) {
    document.querySelectorAll(selector + ' .seg-btn').forEach((btn) => {
      const active = btn.getAttribute(attr) === String(value);
      btn.classList.toggle('is-active', active);
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
  }

  function bindSegKeyboard(selector) {
    const group = document.querySelector(selector);
    if (!group) {
      return;
    }
    group.addEventListener('keydown', (event) => {
      if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].indexOf(event.key) === -1) {
        return;
      }
      const buttons = Array.from(group.querySelectorAll('.seg-btn')).filter((btn) => !btn.disabled);
      const current = buttons.indexOf(document.activeElement);
      if (current === -1) {
        return;
      }
      event.preventDefault();
      const step = event.key === 'ArrowRight' || event.key === 'ArrowDown' ? 1 : -1;
      const next = buttons[(current + step + buttons.length) % buttons.length];
      next.focus();
      next.click();
    });
  }

  function refreshLevelLabels() {
    document.querySelectorAll('#difficulty-group .seg-btn').forEach((btn) => {
      const level = btn.getAttribute('data-level');
      const label = t('level.' + level);
      btn.setAttribute('aria-label', level + ' · ' + label);
      btn.title = label;
    });
  }

  function renderLevelHint() {
    $('level-hint').textContent = t('level.range', { level: state.difficulty });
  }

  function renderFormats() {
    const group = $('format-group');
    group.innerHTML = '';
    const formats = state.book ? state.book.formats : [];
    formats.forEach((fmt) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'seg-btn';
      btn.setAttribute('data-fmt', fmt);
      btn.textContent = fmt;
      btn.addEventListener('click', () => pickFormat(fmt));
      group.appendChild(btn);
    });
    if (!formats.length) {
      const empty = document.createElement('span');
      empty.className = 'hint';
      empty.style.padding = '10px 12px';
      empty.textContent = t('msg.noBook');
      group.appendChild(empty);
    }
    activeSeg('#format-group', 'data-fmt', state.fmt);
  }

  function pickFormat(fmt) {
    state.fmt = fmt;
    state.target = FORMAT_TARGET[fmt] || state.target;
    activeSeg('#format-group', 'data-fmt', state.fmt);
    activeSeg('#target-group', 'data-target', state.target);
    updateAvailability();
    saveSettings();
  }

  function pickTarget(target) {
    if ($('target-group').querySelector('[data-target="' + target + '"]').disabled) {
      return;
    }
    const fmt = target === 'kindle' ? 'AZW3' : 'EPUB';
    if (!state.book || (state.book.formats || []).indexOf(fmt) === -1) {
      return;
    }
    state.target = target;
    state.fmt = fmt;
    activeSeg('#format-group', 'data-fmt', state.fmt);
    activeSeg('#target-group', 'data-target', state.target);
    updateAvailability();
    saveSettings();
  }

  function pickDifficulty(level) {
    state.difficulty = level;
    activeSeg('#difficulty-group', 'data-level', state.difficulty);
    renderLevelHint();
    saveSettings();
  }

  function pickGloss(gloss) {
    state.gloss = gloss;
    activeSeg('#gloss-group', 'data-gloss', state.gloss);
    saveSettings();
  }

  function renderDictMode() {
    const custom = state.dictMode === 'custom';
    $('dict-base-field').hidden = !custom;
    $('dict-token-field').hidden = !custom;
    activeSeg('#dict-mode-group', 'data-dict-mode', state.dictMode);
  }

  function pickDictMode(mode) {
    state.dictMode = mode === 'custom' ? 'custom' : 'default';
    renderDictMode();
    saveSettings();
  }

  function updateAvailability() {
    const formats = state.book ? state.book.formats : [];
    const busy = !!(state.task && ['running', 'paused'].indexOf(state.task.state) !== -1);
    const kindleButton = $('target-group').querySelector('[data-target="kindle"]');
    const epubButton = $('target-group').querySelector('[data-target="epub"]');
    kindleButton.disabled = formats.indexOf('AZW3') === -1;
    epubButton.disabled = formats.indexOf('EPUB') === -1;
    kindleButton.title = kindleButton.disabled ? t('target.kindleNeedsAzw3') : '';
    epubButton.title = epubButton.disabled ? t('target.epubNeedsEpub') : '';
    const targetHint = kindleButton.disabled
      ? t('target.kindleNeedsAzw3')
      : (epubButton.disabled ? t('target.epubNeedsEpub') : '');
    $('target-hint').textContent = targetHint;
    $('target-hint').hidden = !targetHint;
    $('import-row').hidden = state.target !== 'epub';
    const locked = !!(state.task && ['running', 'paused', 'failed'].indexOf(state.task.state) !== -1);
    $('import-toggle').disabled = locked;
    $('import-toggle').closest('.switch').classList.toggle('is-disabled', locked);
    $('import-lock-hint').hidden = !locked;
    if (locked) {
      $('import-lock-hint').textContent = t('settings.importLocked', {
        value: t(state.task.import_to_library === false ? 'settings.importOff' : 'settings.importOn'),
      });
    }
    $('start-btn').disabled = busy || !state.book || !state.fmt;
    $('preview-btn').disabled = busy || !state.book || !state.fmt;
  }

  function renderBooks() {
    const list = $('book-list');
    if (!state.books.length) {
      list.innerHTML = '<div class="empty">' + esc(t('list.empty')) + '</div>';
      return;
    }
    list.innerHTML = '';
    state.books.forEach((book) => {
      const row = document.createElement('label');
      row.className = 'book-row' + (state.book && state.book.id === book.id ? ' is-selected' : '');
      const title = book.title || ('#' + book.id);
      const author = book.author || '—';
      const initial = Array.from(title.trim())[0] || '?';
      const stamp = book.timestamp ? '&t=' + encodeURIComponent(book.timestamp) : '';
      const coverUrl = '/get/thumb_240_320/' + book.id + '.jpg?size=240x320' + stamp;
      const formatText = (book.format_info || []).slice(0, 3)
        .map((item) => item.name + '(' + formatSize(item.size) + ')')
        .join(' · ');
      row.innerHTML = '<span class="book-cover" aria-hidden="true">' +
        '<span class="book-cover-fallback">' + esc(initial) + '</span>' +
        (book.has_cover === false ? '' : '<img src="' + esc(coverUrl) + '" alt="" loading="lazy">') +
        '</span>' +
        '<span class="book-text">' +
        '<span class="book-title">' + esc(title) + '</span>' +
        '<span class="book-author">' + esc(author) + '</span>' +
        (formatText ? '<span class="book-formats">' + esc(formatText) + '</span>' : '') +
        '</span>' +
        '<input type="radio" name="wordwise-book" value="' + book.id + '">';
      const cover = row.querySelector('img');
      if (cover) {
        cover.addEventListener('error', () => cover.remove());
      }
      row.querySelector('input').checked = !!(state.book && state.book.id === book.id);
      row.querySelector('input').addEventListener('change', () => selectBook(book));
      list.appendChild(row);
    });
  }

  function selectBook(book) {
    state.book = book;
    const formats = book.formats || [];
    state.fmt = formats.indexOf('EPUB') !== -1 ? 'EPUB' : (formats[0] || '');
    state.target = FORMAT_TARGET[state.fmt] || 'epub';
    document.querySelectorAll('.book-row').forEach((row) => row.classList.remove('is-selected'));
    renderBooks();
    renderFormats();
    activeSeg('#target-group', 'data-target', state.target);
    updateAvailability();
  }

  function loadBooks() {
    const search = $('search').value.trim();
    $('book-list').innerHTML = '<div class="empty">' + esc(t('list.loading')) + '</div>';
    api('books?page=1&num=100&search=' + encodeURIComponent(search))
      .then((rsp) => {
        if (rsp.err !== 'ok') {
          throw rsp;
        }
        state.books = (rsp.data && rsp.data.items) || [];
        const current = state.book && state.books.find((item) => item.id === state.book.id);
        if (current) {
          state.book = current;
        } else if (state.books.length) {
          selectBook(state.books[0]);
          return;
        } else {
          state.book = null;
          state.fmt = '';
        }
        renderBooks();
        renderFormats();
        updateAvailability();
      })
      .catch((err) => {
        $('book-list').innerHTML = '<div class="empty">' +
          esc(errorText(err && err.err, err && err.msg)) + '</div>';
      });
  }

  function loadSettings() {
    return api('settings').then((rsp) => {
      if (rsp.err !== 'ok') {
        throw rsp;
      }
      const data = rsp.data || {};
      state.difficulty = Number(data.difficulty) || 5;
      state.gloss = data.gloss_lang === 'en' ? 'en' : 'zh';
      state.dictMode = data.dict_mode === 'custom' ? 'custom' : 'default';
      state.target = data.target === 'epub' ? 'epub' : 'kindle';
      state.importToLibrary = data.import_to_library !== false;
      $('dict-base').value = data.dict_base || '';
      $('dict-token').value = '';
      $('dict-token').placeholder = data.dict_token || 'sk-...';
      $('import-toggle').checked = state.importToLibrary;
      activeSeg('#difficulty-group', 'data-level', state.difficulty);
      activeSeg('#gloss-group', 'data-gloss', state.gloss);
      activeSeg('#target-group', 'data-target', state.target);
      renderDictMode();
      renderLevelHint();
      updateAvailability();
    }).catch(() => {
      renderDictMode();
      renderLevelHint();
    });
  }

  function collectSettings() {
    const payload = {
      difficulty: state.difficulty,
      gloss_lang: state.gloss,
      target: state.target,
      dict_mode: state.dictMode,
      import_to_library: $('import-toggle').checked,
    };
    if (state.dictMode === 'custom') {
      payload.dict_base = $('dict-base').value.trim();
      const token = $('dict-token').value.trim();
      if (token) {
        payload.dict_token = token;
      }
    }
    return payload;
  }

  function saveSettings() {
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => {
      persistSettings()
        .then(() => {
          setStatus('settings-status', t('settings.saved'), 'success');
        })
        .catch((err) => {
          setStatus('settings-status', errorText(err && err.err, err && err.msg), 'error');
        });
    }, 300);
  }

  function persistSettings() {
    clearTimeout(state.saveTimer);
    return apiPost('settings', collectSettings()).then((rsp) => {
      if (rsp.err !== 'ok') {
        throw rsp;
      }
      if (rsp.data && rsp.data.dict_token) {
        $('dict-token').value = '';
        $('dict-token').placeholder = rsp.data.dict_token;
      }
      return rsp;
    });
  }

  function jobParams() {
    return {
      book_id: state.book.id,
      fmt: state.fmt,
      target: state.target,
      difficulty: state.difficulty,
      gloss_lang: state.gloss,
      import_to_library: $('import-toggle').checked,
    };
  }

  function preview() {
    if (!state.book) {
      setStatus('settings-status', t('msg.noBook'), 'error');
      return;
    }
    $('preview-btn').disabled = true;
    $('preview-progress').hidden = false;
    setStatus('settings-status', t('task.waiting'));
    persistSettings()
      .then(() => apiPost('preview', jobParams()))
      .then((rsp) => {
        if (rsp.err !== 'ok') {
          throw rsp;
        }
        const data = rsp.data || {};
        $('preview-card').hidden = false;
        $('pv-occurrences').textContent = data.occurrences || 0;
        $('pv-lemmas').textContent = data.lemmas || 0;
        $('pv-cached').textContent = data.cached || 0;
        $('pv-fetch').textContent = data.to_fetch || 0;
        $('preview-language').textContent = t('preview.language', { lang: data.language || '—' });
        $('language-warning').hidden = isEnglish(data.language);
        setStatus('settings-status', '');
      })
      .catch((err) => {
        setStatus('settings-status', errorText(err && err.err, err && err.msg), 'error');
      })
      .finally(() => {
        $('preview-progress').hidden = true;
        updateAvailability();
      });
  }

  function start() {
    if (!state.book) {
      setStatus('settings-status', t('msg.noBook'), 'error');
      return;
    }
    $('start-btn').disabled = true;
    setStatus('settings-status', t('task.waiting'));
    persistSettings()
      .then(() => apiPost('start', jobParams()))
      .then((rsp) => {
        if (rsp.err !== 'ok') {
          throw rsp;
        }
        state.taskId = rsp.data.task_id;
        localStorage.setItem(TASK_KEY, state.taskId);
        $('task-card').hidden = false;
        $('task-result').hidden = true;
        setStatus('settings-status', '');
        poll();
      })
      .catch((err) => {
        setStatus('settings-status', errorText(err && err.err, err && err.msg), 'error');
        updateAvailability();
      });
  }

  function poll() {
    if (!state.taskId) {
      return;
    }
    clearTimeout(state.pollTimer);
    api('progress?task_id=' + encodeURIComponent(state.taskId))
      .then((rsp) => {
        if (rsp.err !== 'ok') {
          throw rsp;
        }
        renderTask(rsp.data || {});
        if (['running'].indexOf(rsp.data.state) !== -1) {
          state.pollTimer = setTimeout(poll, 2000);
        }
      })
      .catch((err) => {
        if (err && err.err === 'task.not_found') {
          localStorage.removeItem(TASK_KEY);
          state.taskId = null;
          $('task-card').hidden = true;
          return;
        }
        state.pollTimer = setTimeout(poll, 4000);
      });
  }

  function renderTask(task) {
    state.task = task;
    const order = ['running', 'paused', 'done', 'failed'];
    const current = order.indexOf(task.state) === -1 ? 'unknown' : task.state;
    $('task-card').hidden = false;
    $('task-state').textContent = t('task.state.' + current);
    $('task-state').className = 'badge badge--' + {
      running: 'running', paused: 'warning', done: 'success', failed: 'danger',
      unknown: 'warning',
    }[current];
    $('task-book').textContent = task.title || (task.book_id ? '#' + task.book_id : '');
    $('task-author').textContent = (task.authors || []).join(', ') || '—';
    const glossLang = t(task.gloss_lang === 'en' ? 'gloss.en' : 'gloss.zh');
    $('task-detail').textContent = [
      task.fmt || '',
      t(task.target === 'kindle' ? 'target.kindle' : 'target.epub'),
      t('task.info.level', { level: task.difficulty || 5 }),
      t('task.info.gloss', { lang: glossLang }),
    ].filter(Boolean).join(' · ');
    $('task-message').textContent = stageText(task);
    const indeterminate = task.state === 'running' && task.stage === 'extract' && !task.total;
    const percent = progressPercent(task);
    $('task-progress').classList.toggle('is-indeterminate', indeterminate);
    if (indeterminate) {
      $('task-bar').style.width = '';
      $('task-percent').textContent = '…';
      $('task-progress').removeAttribute('aria-valuenow');
      $('task-progress').setAttribute('aria-busy', 'true');
    } else {
      $('task-percent').textContent = percent + '%';
      $('task-bar').style.width = percent + '%';
      $('task-progress').setAttribute('aria-valuenow', String(percent));
      $('task-progress').removeAttribute('aria-busy');
    }
    $('resume-btn').hidden = ['paused', 'failed'].indexOf(task.state) === -1;

    updateAvailability();

    if (task.state === 'done') {
      renderResult(task.result || {});
      setStatus('task-status', '');
    } else if (task.state === 'paused') {
      $('task-result').hidden = true;
      setStatus('task-status', t('task.pausedHint'), '');
    } else if (task.state === 'failed') {
      $('task-result').hidden = true;
      setStatus('task-status', t('task.failedHint', {
        msg: errorText(task.message, task.error),
      }), 'error');
    } else {
      setStatus('task-status', '');
    }
  }

  function stageText(task) {
    if (task.state === 'done') {
      return '';
    }
    if (task.state === 'failed') {
      return errorText(task.message, task.error);
    }
    if (task.state === 'paused') {
      return t('err.' + task.message) !== 'err.' + task.message ? t('err.' + task.message) : t('task.pausedHint');
    }
    if (task.stage === 'fetch' && task.total) {
      return t('task.stage.fetch', { done: task.done || 0, total: task.total });
    }
    const key = 'task.stage.' + (task.stage || 'extract');
    return t(key) === key ? t('task.waiting') : t(key);
  }

  function progressPercent(task) {
    if (task.state === 'done') {
      return 100;
    }
    if (task.stage === 'extract') {
      if (!task.total) {
        return 5;
      }
      return Math.min(35, 5 + Math.floor(30 * (task.done || 0) / task.total));
    }
    if (task.stage === 'fetch' && task.total) {
      return Math.min(90, 35 + Math.floor(55 * (task.done || 0) / task.total));
    }
    if (task.stage === 'match') {
      return 35;
    }
    if (task.stage === 'write') {
      return 90;
    }
    return task.state === 'running' ? 5 : 0;
  }

  function renderResult(result) {
    $('task-result').hidden = false;
    $('rs-occurrences').textContent = result.occurrences || 0;
    $('rs-lemmas').textContent = result.lemmas || 0;
    $('rs-fetched').textContent = result.fetched || 0;
    $('rs-missing').textContent = result.missing || 0;
    $('rs-klld').textContent = result.klld_total || 0;

    const files = result.files || [];
    const imported = files[0] && files[0].imported_book_id;
    const importFailed = files[0] && files[0].import_failed;
    $('import-note').hidden = !imported && !importFailed;
    if (imported) {
      $('import-note').className = 'notice notice--success';
      $('import-note').textContent = t('result.imported', { id: imported });
    } else if (importFailed) {
      $('import-note').className = 'notice notice--warn';
      $('import-note').textContent = t('result.importFailed');
    }

    const downloads = $('downloads');
    downloads.innerHTML = '';
    files.forEach((file) => {
      const link = document.createElement('a');
      link.className = 'download-link';
      link.href = downloadUrl(result.download_token, file.name);
      link.textContent = t('action.download') + ' · ' + file.name;
      downloads.appendChild(link);
    });
    $('install-panel').hidden = !(state.task && state.task.target === 'kindle' &&
      files.some((file) => /\.zip$/i.test(file.name)));
  }

  function downloadUrl(token, name) {
    const toolId = bridge.toolId || 'wordwise';
    return '/api/toolbox/tool/' + toolId + '/download?token=' +
      encodeURIComponent(token) + '&name=' + encodeURIComponent(name);
  }

  function resume() {
    if (!state.taskId) {
      return;
    }
    $('resume-btn').disabled = true;
    apiPost('resume', { task_id: state.taskId })
      .then((rsp) => {
        if (rsp.err !== 'ok') {
          throw rsp;
        }
        poll();
      })
      .catch((err) => {
        setStatus('task-status', errorText(err && err.err, err && err.msg), 'error');
      })
      .finally(() => {
        $('resume-btn').disabled = false;
      });
  }

  function restoreTask() {
    let taskId = null;
    try {
      taskId = localStorage.getItem(TASK_KEY);
    } catch (err) {
      taskId = null;
    }
    if (!taskId) {
      return;
    }
    state.taskId = taskId;
    $('task-card').hidden = false;
    poll();
  }

  function refreshTexts() {
    document.title = t('app.title');
    renderLevelHint();
    refreshLevelLabels();
    if (state.books.length) {
      renderBooks();
    }
    if (state.task) {
      renderTask(state.task);
    }
  }

  function bind() {
    $('search-btn').addEventListener('click', loadBooks);
    $('search').addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        loadBooks();
      }
    });
    $('preview-btn').addEventListener('click', preview);
    $('start-btn').addEventListener('click', start);
    $('resume-btn').addEventListener('click', resume);
    $('target-group').querySelectorAll('.seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => pickTarget(btn.getAttribute('data-target')));
    });
    bindSegKeyboard('#format-group');
    bindSegKeyboard('#target-group');
    bindSegKeyboard('#difficulty-group');
    bindSegKeyboard('#gloss-group');
    bindSegKeyboard('#dict-mode-group');
    $('difficulty-group').querySelectorAll('.seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => pickDifficulty(Number(btn.getAttribute('data-level'))));
    });
    $('gloss-group').querySelectorAll('.seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => pickGloss(btn.getAttribute('data-gloss')));
    });
    $('dict-mode-group').querySelectorAll('.seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => pickDictMode(btn.getAttribute('data-dict-mode')));
    });
    $('import-toggle').addEventListener('change', () => {
      state.importToLibrary = $('import-toggle').checked;
      saveSettings();
    });
    $('dict-base').addEventListener('change', saveSettings);
    $('dict-token').addEventListener('change', saveSettings);
  }

  applyTheme();
  if (bridge.onThemeChange) {
    bridge.onThemeChange(applyTheme);
  }
  i18n.onChange(refreshTexts);
  i18n.ready.then(() => {
    i18n.applyDom(document);
    bind();
    renderLevelHint();
    refreshLevelLabels();
    loadSettings().then(loadBooks);
    restoreTask();
  });
})();
