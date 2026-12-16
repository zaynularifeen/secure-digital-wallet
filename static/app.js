/*
 * SecureDigitalWallet — self-contained frontend (no build step, no dependencies).
 *
 * Endpoints used:
 *   POST   /api/auth/register                 {email,password,display_name}
 *   POST   /api/auth/login                    {email,password}
 *   GET    /api/auth/me
 *   POST   /api/auth/logout
 *   GET    /api/auth/sessions
 *   DELETE /api/auth/sessions/{hash}
 *   POST   /api/auth/password
 *   GET    /api/dashboard
 *   GET    /api/audit/export?format=json|csv
 *   GET    /api/sources
 *   POST   /api/images                        multipart/form-data: file
 *   GET    /api/images
 *   DELETE /api/images/{id}
 *   POST   /api/scans                         {image_id,mode,sources?,threshold?}
 *   GET    /api/scans
 *   GET    /api/scans/{id}
 *   POST   /api/scans/{id}/evidence
 *   POST   /api/scans/{id}/report             {consent,note?}
 *   GET    /api/audit
 *   POST   /api/audit/tamper-demo
 *   GET    /api/health
 *   GET    /api/evidence/{id}/download        (authenticated blob download)
 *
 * Disclaimer: authorized/simulated sources only. The 60% pHash threshold is a
 * project rule, not identity proof. Deepfake scores are advisory model outputs.
 * Reporting is simulated; no data is transmitted to any external authority.
 */
(function () {
  'use strict';

  const SESSION_COOKIE = 'sdw_session';
  const CSRF_COOKIE = 'sdw_csrf';
  const DEMO_MODE = window.SDW_DEMO_MODE === true;
  const MAX_FILE_BYTES = 10 * 1024 * 1024;
  const ALLOWED_EXTENSIONS = ['png', 'jpg', 'jpeg', 'webp', 'bmp'];
  const ALLOWED_MIME_TYPES = [
    'image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/x-ms-bmp'
  ];
  const POLL_INTERVAL_MS = 700;
  const FINAL_STATUSES = ['done', 'complete', 'completed', 'failed', 'error', 'cancelled'];
  const SUCCESS_STATUSES = ['done', 'complete', 'completed'];

  const state = {
    authSource: 'none',
    user: null,
    images: [],
    scans: [],
    sourceCatalog: null,
    sourcesLoaded: false,
    results: null,
    currentSection: 'dashboard',
    pollTimer: null,
    pollScanId: null,
    audit: null,
    pendingReportScan: null,
    lastFocused: null,
    unauthorizedHandled: false
  };

  const $ = (selector, root) => (root || document).querySelector(selector);
  const $$ = (selector, root) => Array.from((root || document).querySelectorAll(selector));

  function readCookie(name) {
    const prefix = encodeURIComponent(name) + '=';
    const parts = document.cookie ? document.cookie.split(';') : [];
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i].trim();
      if (part.startsWith(prefix)) {
        try { return decodeURIComponent(part.slice(prefix.length)); } catch (e) { return part.slice(prefix.length); }
      }
    }
    return null;
  }

  /* ------------------------------ API helper ------------------------------ */

  function errorFromPayload(payload, status) {
    if (typeof payload === 'string' && payload.trim()) return payload;
    if (payload && typeof payload === 'object') {
      const detail = payload.detail !== undefined ? payload.detail
        : payload.message !== undefined ? payload.message
          : payload.error !== undefined ? payload.error : null;
      if (typeof detail === 'string' && detail.trim()) return detail;
      if (Array.isArray(detail)) {
        return detail.map(function (item) {
          return item && item.msg ? item.msg : JSON.stringify(item);
        }).join('; ');
      }
      if (detail && typeof detail === 'object') return JSON.stringify(detail);
      return JSON.stringify(payload);
    }
    return 'Request failed (HTTP ' + status + ').';
  }

  function handleUnauthorized() {
    if (state.unauthorizedHandled) return;
    state.unauthorizedHandled = true;
    stopPolling();
    clearSession();
    showAuthView();
    setAlert($('#auth-alert'), 'error', 'Your session expired or is invalid. Please sign in again.');
    toast('error', 'Session expired — please sign in again.');
    setTimeout(function () { state.unauthorizedHandled = false; }, 500);
  }

  async function api(path, options) {
    const opts = options || {};
    if (DEMO_MODE) return demoApi(path, opts);

    const method = (opts.method || 'GET').toUpperCase();
    const headers = Object.assign({}, opts.headers || {});
    const config = { method: method, headers: headers, credentials: 'include' };

    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
      const csrf = readCookie(CSRF_COOKIE);
      if (csrf) headers['X-CSRF-Token'] = csrf;
    }
    if (opts.body !== undefined && opts.body !== null) {
      if (opts.body instanceof FormData) {
        config.body = opts.body;
      } else {
        headers['Content-Type'] = 'application/json';
        config.body = JSON.stringify(opts.body);
      }
    }

    let response;
    try {
      response = await fetch(path, config);
    } catch (err) {
      throw new Error('Network error — the API could not be reached. Check the connection and try again.');
    }

    if (response.status === 401 && !opts.allow401) {
      handleUnauthorized();
      const err = new Error('Your session is no longer valid.');
      err.status = 401;
      throw err;
    }

    let payload = null;
    try {
      if (opts.responseType === 'blob') {
        payload = await response.blob();
      } else if (response.status !== 204) {
        const text = await response.text();
        if (text) {
          try { payload = JSON.parse(text); } catch (e) { payload = text; }
        }
      }
    } catch (err) {
      throw new Error('Could not read the API response.');
    }

    if (!response.ok) {
      const err = new Error(errorFromPayload(payload, response.status));
      err.status = response.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  /* ------------------------------ Small helpers --------------------------- */

  function esc(value) {
    return String(value === undefined || value === null ? '' : value).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function safeJson(value) {
    if (value === undefined || value === null) return '';
    try { return JSON.stringify(value, null, 2); } catch (e) { return String(value); }
  }

  function fmtDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (isNaN(date.getTime())) return String(value);
    return date.toLocaleString();
  }

  function fmtBytes(bytes) {
    if (typeof bytes !== 'number' || !isFinite(bytes)) return '—';
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / (1024 * 1024)).toFixed(2) + ' MB';
  }

  function fmtPercent(value) {
    if (value === undefined || value === null || value === '' || isNaN(Number(value))) return '—';
    const num = Number(value);
    const pct = num >= 0 && num <= 1 ? num * 100 : num;
    return pct.toFixed(1) + '%';
  }

  function labelify(key) {
    return String(key).replace(/[_-]+/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2')
      .replace(/^./, function (s) { return s.toUpperCase(); });
  }

  function statusClass(status) {
    const s = String(status || '').toLowerCase();
    if (['done', 'complete', 'completed', 'ok', 'verified', 'available', 'true'].includes(s)) return 'badge-ok';
    if (['failed', 'error', 'broken', 'false', 'invalid'].includes(s)) return 'badge-danger';
    if (['running', 'processing', 'scanning', 'active'].includes(s)) return 'badge-info';
    if (['queued', 'pending', 'uncertain', 'warning', 'warn', 'skipped'].includes(s)) return 'badge-warn';
    return 'badge-muted';
  }

  function statusBadge(status) {
    return '<span class="badge ' + statusClass(status) + '">' + esc(status || 'unknown') + '</span>';
  }

  function formatList(value) {
    if (value === undefined || value === null || value === '') return '—';
    const arr = Array.isArray(value) ? value : [value];
    if (!arr.length) return '—';
    return arr.map(function (item) {
      if (item && typeof item === 'object') {
        return item.name || item.source_name || item.id || JSON.stringify(item);
      }
      return String(item);
    }).join(', ');
  }

  function pick(obj, keys) {
    for (let i = 0; i < keys.length; i += 1) {
      if (obj && obj[keys[i]] !== undefined && obj[keys[i]] !== null && obj[keys[i]] !== '') {
        return obj[keys[i]];
      }
    }
    return '—';
  }

  function setAlert(element, type, message) {
    if (!element) return;
    element.className = 'banner banner-' + type;
    element.textContent = message;
    element.hidden = false;
  }

  function clearAlert(element) {
    if (!element) return;
    element.hidden = true;
    element.textContent = '';
    element.className = '';
  }

  function toast(type, message) {
    const region = $('#toast-region');
    if (!region) return;
    const el = document.createElement('div');
    el.className = 'toast toast-' + type;
    el.textContent = message;
    region.appendChild(el);
    setTimeout(function () { el.remove(); }, 5500);
  }

  function setBusy(button, busy, label) {
    if (!button) return;
    if (busy) {
      if (button.dataset.originalLabel === undefined) button.dataset.originalLabel = button.textContent;
      button.disabled = true;
      button.textContent = label || 'Working…';
    } else {
      button.disabled = false;
      button.textContent = button.dataset.originalLabel !== undefined
        ? button.dataset.originalLabel : button.textContent;
      delete button.dataset.originalLabel;
    }
  }

  function loadingRow(columns, message) {
    return '<tr><td colspan="' + columns + '" class="muted">' + esc(message) + '</td></tr>';
  }

  function emptyRow(columns, message) {
    return '<tr><td colspan="' + columns + '" class="muted">' + esc(message) + '</td></tr>';
  }

  function shortId(id) {
    const s = String(id || '—');
    return s.length > 12 ? s.slice(0, 8) + '…' + s.slice(-4) : s;
  }

  /* --------------------------- Session + views ---------------------------- */

  function clearSession() {
    state.authSource = 'none';
    state.user = null;
    state.images = [];
    state.scans = [];
    state.results = null;
    state.audit = null;
    state.sourceCatalog = null;
    state.sourcesLoaded = false;
    state.pendingReportScan = null;
    try { localStorage.removeItem('sdw_token'); } catch (e) { /* legacy token cleanup */ }
  }

  function showAuthView() {
    $('#app-view').hidden = true;
    $('#auth-view').hidden = false;
    document.title = 'Sign in — SecureDigitalWallet';
  }

  function showAppView() {
    $('#auth-view').hidden = true;
    $('#app-view').hidden = false;
    document.title = 'Vault — SecureDigitalWallet';
  }

  function updateUserChip() {
    const user = state.user || {};
    const name = user.display_name || user.email || 'Account';
    $('#user-name').textContent = name;
    $('#user-email').textContent = user.email || '';
    $('#user-avatar').textContent = String(name).trim().charAt(0) || '?';
  }

  function setAuthMode(mode) {
    state.authMode = mode;
    const isRegister = mode === 'register';
    $$('.register-only').forEach(function (el) { el.hidden = !isRegister; });
    $$('.auth-tab').forEach(function (tab) {
      const active = tab.dataset.authMode === mode;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    $('#tab-login').setAttribute('aria-selected', isRegister ? 'false' : 'true');
    $('#tab-register').setAttribute('aria-selected', isRegister ? 'true' : 'false');
    $('#auth-title').textContent = isRegister ? 'Create your account' : 'Welcome back';
    $('#auth-subtitle').textContent = isRegister
      ? 'Register to create a local vault session.' : 'Sign in to access your vault.';
    $('#auth-submit').textContent = isRegister ? 'Create account' : 'Sign in';
    $('#auth-password').autocomplete = isRegister ? 'new-password' : 'current-password';
    clearAlert($('#auth-alert'));
  }

  function showSection(name) {
    state.currentSection = name;
    const titles = {
      dashboard: 'Dashboard', vault: 'Vault', scan: 'Scan', results: 'Results',
      evidence: 'Evidence & reporting', integrity: 'Audit integrity', security: 'Security'
    };
    document.title = (titles[name] || 'Vault') + ' — SecureDigitalWallet';
    $$('.nav-item').forEach(function (item) {
      const active = item.dataset.section === name;
      item.classList.toggle('is-active', active);
      if (active) item.setAttribute('aria-current', 'page');
      else item.removeAttribute('aria-current');
    });
    $$('.section').forEach(function (section) {
      section.hidden = section.dataset.panel !== name;
    });
    if (name === 'dashboard') loadDashboard();
    if (name === 'security') loadSessions();
    if (name === 'integrity' && !state.audit) loadAudit();
    if (name === 'results' && !state.results) {
      const latest = latestSuccessfulScan();
      if (latest) loadResults(latest.id);
    }
  }

  async function bootstrap() {
    bindEvents();
    registerServiceWorker();
    wireInstallPrompt();

    if (DEMO_MODE) {
      state.user = { id: 0, email: 'demo@vercel.app', display_name: 'Public Demo' };
      state.authSource = 'demo';
      $('#demo-banner')?.removeAttribute('hidden');
      enterApp();
      return;
    }

    try {
      const user = await api('/api/auth/me', { allow401: true });
      state.user = user || {};
      state.authSource = user.auth_method || 'cookie';
      enterApp();
    } catch (err) {
      clearSession();
      showAuthView();
      setAuthMode('login');
      if (err.status !== 401) {
        setAlert($('#auth-alert'), 'error', err.message);
        toast('error', err.message);
      }
    }
  }

  function enterApp() {
    showAppView();
    updateUserChip();
    showSection('dashboard');
    loadHealth();
    loadImages();
    loadScans();
    toast('ok', 'Signed in as ' + (state.user.display_name || state.user.email || 'account') + '.');
  }

  /* -------------------------------- Auth flows --------------------------- */

  async function submitAuth(event) {
    event.preventDefault();
    const email = $('#auth-email').value.trim();
    const password = $('#auth-password').value;
    const displayName = $('#auth-display-name').value.trim();
    const isRegister = state.authMode === 'register';
    clearAlert($('#auth-alert'));

    if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      setAlert($('#auth-alert'), 'error', 'Enter a valid email address.');
      $('#auth-email').focus();
      return;
    }
    if (isRegister && password.length < 8) {
      setAlert($('#auth-alert'), 'error', 'Choose a password of at least 8 characters.');
      $('#auth-password').focus();
      return;
    }
    if (!isRegister && !password) {
      setAlert($('#auth-alert'), 'error', 'Enter your password.');
      $('#auth-password').focus();
      return;
    }

    const button = $('#auth-submit');
    setBusy(button, true, isRegister ? 'Creating…' : 'Signing in…');
    try {
      if (isRegister) {
        await api('/api/auth/register', {
          method: 'POST', allow401: true,
          body: { email: email, password: password, display_name: displayName || null }
        });
        toast('ok', 'Account created. Signing you in…');
      }
      const data = await api('/api/auth/login', {
        method: 'POST', allow401: true, body: { email: email, password: password }
      });
      state.authSource = data.auth_method || 'cookie';
      state.user = data.user || {};
      $('#auth-password').value = '';
      enterApp();
    } catch (err) {
      if (isRegister && err.status !== 400 && err.status !== 409) {
        // Registration may have succeeded; offer the sign-in form with the email kept.
        setAuthMode('login');
        $('#auth-email').value = email;
        setAlert($('#auth-alert'), 'warn', 'Account registration finished. Sign in with your new credentials: ' + err.message);
      } else {
        setAlert($('#auth-alert'), 'error', err.message);
      }
      toast('error', err.message);
    } finally {
      setBusy(button, false);
    }
  }

  async function logout() {
    stopPolling();
    try { await api('/api/auth/logout', { method: 'POST' }); }
    catch (err) { /* local sign-out still proceeds */ }
    clearSession();
    showAuthView();
    setAuthMode('login');
    clearAlert($('#auth-alert'));
    toast('ok', 'Signed out. Session cookie cleared.');
  }

  /* --------------------------------- Health ------------------------------ */

  async function loadHealth() {
    try {
      const data = await api('/api/health');
      const mpi = data.mpi || {};
      const gpu = data.gpu || {};
      const badges = $$('#health-badges [data-health]');
      const mpiBadge = badges[0];
      const gpuBadge = badges[1];
      const apiBadge = badges[2];
      if (mpiBadge) {
        const ok = !!mpi.available;
        mpiBadge.className = 'badge ' + (ok ? 'badge-ok' : 'badge-warn');
        mpiBadge.textContent = 'MPI: ' + (ok ? 'available' : 'unavailable') + (mpi.size ? ' · ' + esc(mpi.size) + ' workers' : '');
        mpiBadge.title = 'MPI size: ' + esc(mpi.size === undefined ? 'unknown' : mpi.size);
      }
      if (gpuBadge) {
        const ok = !!gpu.torch;
        const gpuOk = !!gpu.cuda_available;
        gpuBadge.className = 'badge ' + (ok ? (gpuOk ? 'badge-ok' : 'badge-warn') : 'badge-muted');
        gpuBadge.textContent = 'GPU: ' + (gpuOk ? 'CUDA' : (ok ? 'CPU fallback' : 'no torch'));
        gpuBadge.title = [gpu.device_name, gpu.kernel_backend].filter(Boolean).map(String).join(' · ') || 'No device details';
      }
      if (apiBadge) {
        apiBadge.className = 'badge badge-ok';
        apiBadge.textContent = 'API: online' + (data.version ? ' · v' + esc(data.version) : '');
      }
    } catch (err) {
      const badge = $$('#health-badges [data-health]')[2];
      if (badge) {
        badge.className = 'badge badge-danger';
        badge.textContent = 'API: unreachable';
      }
    }
  }

  /* --------------------------------- Vault -------------------------------- */

  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const accepted = [];
    const rejected = [];

    files.forEach(function (file) {
      const ext = (file.name.split('.').pop() || '').toLowerCase();
      const mimeOk = !file.type || ALLOWED_MIME_TYPES.includes(file.type.toLowerCase());
      if (!ALLOWED_EXTENSIONS.includes(ext) || !mimeOk) {
        rejected.push(file.name + ' — unsupported type');
      } else if (file.size > MAX_FILE_BYTES) {
        rejected.push(file.name + ' — exceeds 10 MB');
      } else if (file.size === 0) {
        rejected.push(file.name + ' — empty file');
      } else {
        accepted.push(file);
      }
    });

    const status = $('#upload-status');
    if (rejected.length) {
      status.hidden = false;
      status.innerHTML = '<strong>Skipped files:</strong><ul>' + rejected.map(function (r) {
        return '<li class="bad">' + esc(r) + '</li>';
      }).join('') + '</ul>';
      toast('warn', rejected.length + ' file(s) skipped by client validation.');
    }

    let uploaded = 0;
    const failures = [];
    for (let i = 0; i < accepted.length; i += 1) {
      const file = accepted[i];
      status.hidden = false;
      status.textContent = 'Uploading ' + (i + 1) + ' of ' + accepted.length + ': ' + file.name + '…';
      const form = new FormData();
      form.append('file', file);
      try {
        await api('/api/images', { method: 'POST', body: form });
        uploaded += 1;
      } catch (err) {
        failures.push(file.name + ' — ' + err.message);
      }
    }

    $('#file-input').value = '';
    if (uploaded) {
      await loadImages();
      toast('ok', uploaded + ' image(s) added to the vault.');
    }
    if (failures.length) {
      status.hidden = false;
      status.innerHTML = (status.innerHTML || '') + '<strong>Upload failed:</strong><ul>' + failures.map(function (f) {
        return '<li class="bad">' + esc(f) + '</li>';
      }).join('') + '</ul>';
      toast('error', failures.length + ' upload(s) failed.');
    } else if (uploaded) {
      status.hidden = false;
      status.textContent = uploaded + ' image(s) uploaded successfully.';
    }
  }

  async function loadImages() {
    const container = $('#images-container');
    container.innerHTML = '<table><tbody>' + loadingRow(5, 'Loading vault…') + '</tbody></table>';
    try {
      const data = await api('/api/images');
      state.images = Array.isArray(data && data.images) ? data.images : [];
      renderImages();
      populateImageSelect();
    } catch (err) {
      container.innerHTML = '<table><tbody>' + emptyRow(5, 'Could not load images: ' + err.message) + '</tbody></table>';
    }
  }

  function renderImages() {
    const container = $('#images-container');
    $('#image-count').textContent = String(state.images.length);
    if (!state.images.length) {
      container.innerHTML = '<table><thead><tr><th>Filename</th><th>SHA-256</th><th>pHash</th><th>Details</th><th>Actions</th></tr></thead><tbody>'
        + emptyRow(5, 'Vault is empty. Upload an image above to begin.') + '</tbody></table>';
      return;
    }
    const rows = state.images.map(function (image) {
      const id = esc(image.id);
      return '<tr>'
        + '<td><strong>' + esc(image.filename || 'Untitled') + '</strong><span class="secondary mono">' + shortId(image.id) + '</span></td>'
        + '<td><code class="hash" title="' + esc(image.sha256 || '') + '">' + esc(image.sha256 || '—') + '</code></td>'
        + '<td><code class="hash" title="' + esc(image.phash || '') + '">' + esc(image.phash || '—') + '</code></td>'
        + '<td>' + esc(image.format ? String(image.format).toUpperCase() : '—')
        + '<span class="secondary">' + esc(image.width || '—') + ' × ' + esc(image.height || '—') + ' · ' + esc(fmtBytes(image.size)) + '</span>'
        + '<span class="secondary">' + esc(fmtDate(image.created_at)) + '</span></td>'
        + '<td class="nowrap"><button class="btn btn-danger btn-sm" type="button" data-delete-image="' + id + '">Delete</button></td>'
        + '</tr>';
    }).join('');
    container.innerHTML = '<table><thead><tr><th>Filename</th><th>SHA-256</th><th>pHash</th><th>Details</th><th>Actions</th></tr></thead><tbody>'
      + rows + '</tbody></table>';
  }

  async function deleteImage(id) {
    if (!window.confirm('Delete this image from the vault? Existing scans are not removed.')) return;
    try {
      await api('/api/images/' + encodeURIComponent(id), { method: 'DELETE' });
      toast('ok', 'Image deleted.');
      await loadImages();
      await loadScans();
    } catch (err) {
      toast('error', 'Delete failed: ' + err.message);
    }
  }

  function populateImageSelect() {
    const select = $('#scan-image');
    const previous = select.value;
    const options = ['<option value="">Select an image…</option>'];
    state.images.forEach(function (image) {
      options.push('<option value="' + esc(image.id) + '">' + esc(image.filename || shortId(image.id)) + '</option>');
    });
    select.innerHTML = options.join('');
    if (previous && $$('option', select).some(function (o) { return o.value === previous; })) {
      select.value = previous;
    }
    const hasImages = state.images.length > 0;
    $('#scan-submit').disabled = !hasImages;
    $('#scan-helper').textContent = hasImages
      ? state.images.length + ' image(s) available for scanning.'
      : 'Upload an image in the Vault first.';
    $('#scan-image-hint').textContent = hasImages
      ? 'Hashes and fingerprints are computed on upload.'
      : 'Upload an image in the Vault first.';
  }

  /* --------------------------------- Sources ------------------------------ */

  async function loadSources() {
    if (state.sourcesLoaded && state.sourceCatalog) return;
    $('#sources-status').textContent = 'Loading source catalogue…';
    try {
      const data = await api('/api/sources');
      state.sourceCatalog = data || {};
      state.sourcesLoaded = true;
      renderSourceGroups();
    } catch (err) {
      $('#source-groups').innerHTML = '<p class="muted small">Could not load sources: ' + esc(err.message) + '</p>';
      $('#sources-status').textContent = 'Source catalogue unavailable.';
    }
  }

  function renderSourceGroups() {
    const categories = (state.sourceCatalog && state.sourceCatalog.categories) || [];
    const status = $('#sources-status');
    if (!categories.length) {
      $('#source-groups').innerHTML = '<p class="muted small">No registered sources reported by the backend.</p>';
      status.textContent = '0 categories registered.';
      return;
    }
    let total = 0;
    let available = 0;
    const groups = categories.map(function (category) {
      const sources = Array.isArray(category.sources) ? category.sources : [];
      const options = sources.map(function (source) {
        total += 1;
        const isAvailable = source.available !== false;
        if (isAvailable) available += 1;
        const checked = isAvailable ? ' checked' : '';
        const disabled = isAvailable ? '' : ' disabled';
        const detail = [source.detail, source.url_or_dataset].filter(Boolean).join(' · ');
        return '<label class="source-option' + (isAvailable ? '' : ' is-unavailable') + '">'
          + '<input type="checkbox" data-source-id="' + esc(source.id) + '"' + checked + disabled + '>'
          + '<span><span class="src-name">' + esc(source.name || source.id) + '</span>'
          + (detail ? '<span class="src-detail">' + esc(detail) + '</span>' : '')
          + '</span><span class="badge ' + (isAvailable ? 'badge-ok' : 'badge-muted') + '">'
          + (isAvailable ? 'available' : 'unavailable') + '</span></label>';
      }).join('');
      return '<div class="source-group"><h4>' + esc(category.name || 'Category') + '</h4>'
        + '<p class="group-desc">' + esc(category.description || 'No description provided.') + '</p>'
        + (options || '<p class="muted small">No sources in this category.</p>') + '</div>';
    }).join('');
    $('#source-groups').innerHTML = groups;
    status.textContent = available + ' of ' + total + ' sources available. Unavailable sources are disabled and excluded from custom scans.';
  }

  function setAllSources(checked) {
    $$('#source-groups input[data-source-id]:not(:disabled)').forEach(function (input) {
      input.checked = checked;
    });
  }

  /* --------------------------------- Scans -------------------------------- */

  function selectedMode() {
    const radio = $('input[name="scan-mode"]:checked');
    return radio ? radio.value : 'general';
  }

  function startScan(event) {
    event.preventDefault();
    clearAlert($('#scan-alert'));
    const imageId = $('#scan-image').value;
    const mode = selectedMode();
    const threshold = Number($('#scan-threshold').value);
    if (!imageId) {
      setAlert($('#scan-alert'), 'error', 'Select an image to scan.');
      return;
    }
    if (!isFinite(threshold) || threshold < 1 || threshold > 100) {
      setAlert($('#scan-alert'), 'error', 'Threshold must be between 1 and 100 percent.');
      return;
    }
    const payload = { image_id: imageId, mode: mode, threshold: threshold };
    if (mode === 'custom') {
      payload.sources = $$('#source-groups input[data-source-id]:checked:not(:disabled)')
        .map(function (input) { return input.dataset.sourceId; });
      if (!payload.sources.length) {
        setAlert($('#scan-alert'), 'error', 'Select at least one available source for a custom scan.');
        return;
      }
    }

    const button = $('#scan-submit');
    setBusy(button, true, 'Starting…');
    api('/api/scans', { method: 'POST', body: payload }).then(function (data) {
      const scan = (data && data.scan) || {};
      toast('ok', 'Scan started' + (scan.id ? ' (' + shortId(scan.id) + ')' : '') + '.');
      $('#scan-progress-card').hidden = false;
      $('#scan-progress-fill').style.width = '0%';
      $('#scan-progress-track').setAttribute('aria-valuenow', '0');
      $('#scan-progress-badge').textContent = scan.status || 'queued';
      $('#scan-progress-badge').className = 'badge ' + statusClass(scan.status);
      $('#scan-progress-label').textContent = 'Queued — waiting for MPI worker…';
      startPolling(scan.id);
    }).catch(function (err) {
      setAlert($('#scan-alert'), 'error', 'Could not start scan: ' + err.message);
      toast('error', err.message);
    }).then(function () {
      setBusy(button, false);
    });
  }

  function startPolling(scanId) {
    stopPolling();
    if (!scanId) {
      setAlert($('#scan-alert'), 'error', 'The API did not return a scan id; polling cannot start.');
      return;
    }
    state.pollScanId = scanId;
    pollScan(scanId);
  }

  function stopPolling() {
    if (state.pollTimer) clearTimeout(state.pollTimer);
    state.pollTimer = null;
    state.pollScanId = null;
  }

  function normalizeProgress(value) {
    const num = Number(value);
    if (!isFinite(num)) return 0;
    return Math.max(0, Math.min(100, num >= 0 && num <= 1 ? num * 100 : num));
  }

  function updateProgress(scan) {
    const progress = normalizeProgress(scan.progress);
    $('#scan-progress-fill').style.width = progress + '%';
    $('#scan-progress-track').setAttribute('aria-valuenow', String(Math.round(progress)));
    const badge = $('#scan-progress-badge');
    badge.textContent = scan.status || 'running';
    badge.className = 'badge ' + statusClass(scan.status);
    $('#scan-progress-label').textContent = 'Scan ' + shortId(scan.id) + ' · ' + Math.round(progress) + '% complete';
  }

  async function pollScan(scanId) {
    if (state.pollScanId !== scanId) return;
    try {
      const data = await api('/api/scans/' + encodeURIComponent(scanId));
      if (state.pollScanId !== scanId) return;
      const scan = (data && data.scan) || {};
      updateProgress(scan);
      const status = String(scan.status || '').toLowerCase();
      if (FINAL_STATUSES.includes(status)) {
        stopPolling();
        $('#scan-progress-fill').style.width = '100%';
        $('#scan-progress-track').setAttribute('aria-valuenow', '100');
        await loadScans();
        await loadResults(scanId);
        showSection('results');
        if (SUCCESS_STATUSES.includes(status)) {
          toast('ok', 'Scan complete — results loaded.');
        } else {
          setAlert($('#results-alert'), 'error', 'Scan ' + (scan.error || 'failed') + '. Partial results, if any, are shown below.');
          toast('error', 'Scan finished with status: ' + status);
        }
        return;
      }
      state.pollTimer = setTimeout(function () { pollScan(scanId); }, POLL_INTERVAL_MS);
    } catch (err) {
      if (state.pollScanId !== scanId) return;
      stopPolling();
      setAlert($('#scan-alert'), 'error', 'Progress polling stopped: ' + err.message);
      toast('error', 'Could not poll scan progress: ' + err.message);
    }
  }

  function latestSuccessfulScan() {
    const done = state.scans.filter(function (scan) {
      return SUCCESS_STATUSES.includes(String(scan.status || '').toLowerCase());
    });
    return done[0] || null;
  }

  async function loadScans() {
    const container = $('#scans-container');
    container.innerHTML = '<table><tbody>' + loadingRow(7, 'Loading scan history…') + '</tbody></table>';
    try {
      const data = await api('/api/scans');
      state.scans = Array.isArray(data && data.scans) ? data.scans : [];
      renderScans();
      populateScanSelects();
    } catch (err) {
      container.innerHTML = '<table><tbody>' + emptyRow(7, 'Could not load scans: ' + err.message) + '</tbody></table>';
    }
  }

  function renderScans() {
    const container = $('#scans-container');
    if (!state.scans.length) {
      container.innerHTML = '<table><thead><tr><th>Scan</th><th>Image</th><th>Mode</th><th>Status</th><th>Progress</th><th>Started</th><th>Action</th></tr></thead><tbody>'
        + emptyRow(7, 'No scans yet. Configure and start a scan above.') + '</tbody></table>';
      return;
    }
    const imageName = function (id) {
      const found = state.images.filter(function (image) { return String(image.id) === String(id); })[0];
      return found ? found.filename : shortId(id);
    };
    const rows = state.scans.map(function (scan) {
      const id = esc(scan.id);
      return '<tr>'
        + '<td class="mono">' + shortId(scan.id) + '</td>'
        + '<td>' + esc(imageName(scan.image_id)) + '</td>'
        + '<td>' + esc(scan.mode || 'general') + '</td>'
        + '<td class="nowrap">' + statusBadge(scan.status) + '</td>'
        + '<td>' + esc(Math.round(normalizeProgress(scan.progress)) + '%') + '</td>'
        + '<td class="nowrap">' + esc(fmtDate(scan.started_at || scan.created_at)) + '</td>'
        + '<td class="nowrap"><button type="button" class="btn btn-outline btn-sm" data-view-scan="' + id + '">View</button></td>'
        + '</tr>';
    }).join('');
    container.innerHTML = '<table><thead><tr><th>Scan</th><th>Image</th><th>Mode</th><th>Status</th><th>Progress</th><th>Started</th><th>Action</th></tr></thead><tbody>'
      + rows + '</tbody></table>';
  }

  function scanOptionLabel(scan) {
    const status = String(scan.status || 'unknown');
    return shortId(scan.id) + ' · ' + scan.mode + ' · ' + status;
  }

  function populateScanSelects() {
    const completed = state.scans.filter(function (scan) {
      return SUCCESS_STATUSES.includes(String(scan.status || '').toLowerCase());
    });
    const all = state.scans.slice();

    const fill = function (select, scans, placeholder, allowAll) {
      const previous = select.value;
      const options = ['<option value="">' + esc(placeholder) + '</option>'];
      scans.forEach(function (scan) {
        options.push('<option value="' + esc(scan.id) + '">' + esc(scanOptionLabel(scan)) + '</option>');
      });
      if (!allowAll && !scans.length) options[0] = '<option value="">No completed scans</option>';
      select.innerHTML = options.join('');
      const pool = allowAll ? all : completed;
      if (pool.some(function (s) { return String(s.id) === String(previous); })) {
        select.value = previous;
      } else if (completed.length) {
        select.value = String(completed[0].id);
      }
    };

    fill($('#results-select'), all, 'Select a scan…', true);
    fill($('#evidence-scan'), completed, 'Select a completed scan…', false);
    fill($('#report-scan'), completed, 'Select a completed scan…', false);
  }

  /* -------------------------------- Results ------------------------------- */

  async function loadResults(scanId) {
    clearAlert($('#results-alert'));
    $('#results-content').hidden = true;
    $('#results-empty').hidden = false;
    if (!scanId) return;
    $('#results-alert').className = 'banner banner-info';
    $('#results-alert').textContent = 'Loading scan results…';
    $('#results-alert').hidden = false;
    try {
      const data = await api('/api/scans/' + encodeURIComponent(scanId));
      state.results = data;
      clearAlert($('#results-alert'));
      $('#results-empty').hidden = true;
      $('#results-content').hidden = false;
      renderResults(data);
      const select = $('#results-select');
      if ($$('option', select).some(function (o) { return o.value === String(scanId); })) {
        select.value = String(scanId);
      }
    } catch (err) {
      clearAlert($('#results-alert'));
      setAlert($('#results-alert'), 'error', 'Could not load results: ' + err.message);
      $('#results-empty').hidden = false;
      $('#results-content').hidden = true;
    }
  }

  function deepfakeBadge(df) {
    if (!df || !df.status || ['skipped', 'not_run', 'not run', 'unavailable'].includes(String(df.status).toLowerCase())) {
      return '<span class="badge badge-muted">not run</span>';
    }
    const label = String(df.label || df.status || 'unknown');
    const lower = label.toLowerCase();
    let cls = 'badge-info';
    if (df.uncertain || lower.includes('uncertain')) cls = 'badge-warn';
    else if (lower.includes('fake') || lower.includes('manipulat') || lower.includes('high')) cls = 'badge-danger';
    else if (lower.includes('real') || lower.includes('authentic') || lower.includes('low')) cls = 'badge-ok';
    return '<span class="badge ' + cls + '">' + esc(label) + ' · ' + esc(fmtPercent(df.score)) + '</span>';
  }

  function renderResults(data) {
    const scan = (data && data.scan) || {};
    const matches = Array.isArray(data && data.matches) ? data.matches : [];
    const metrics = (scan.metrics && typeof scan.metrics === 'object') ? scan.metrics : {};
    $('#results-status-badge').textContent = scan.status || 'unknown';
    $('#results-status-badge').className = 'badge ' + statusClass(scan.status);

    const similarities = matches.map(function (m) { return Number(m.similarity); })
      .filter(function (n) { return isFinite(n); });
    const maxSimilarity = similarities.length
      ? Math.max.apply(null, similarities.map(function (n) { return n >= 0 && n <= 1 ? n * 100 : n; }))
      : 0;
    const exactCount = matches.filter(function (m) { return m.exact === true || m.exact === 'true'; }).length;
    const flagged = matches.filter(function (m) {
      const df = m.deepfake || {};
      const label = String(df.label || '').toLowerCase();
      return df.uncertain || label.includes('fake') || label.includes('manipulat');
    }).length;
    const stat = function (label, value, small) {
      return '<div class="stat"><span class="stat-label">' + esc(label) + '</span><span class="stat-value' + (small ? ' sm' : '') + '">'
        + esc(value) + '</span></div>';
    };
    const stats = [
      stat('Matches', String(matches.length)),
      stat('Best similarity', matches.length ? fmtPercent(maxSimilarity) : '—'),
      stat('Exact hash hits', String(exactCount)),
      stat('Model flags', String(flagged)),
      stat('Threshold', fmtPercent(scan.threshold === undefined ? 60 : scan.threshold))
    ];
    Object.keys(metrics).slice(0, 4).forEach(function (key) {
      const value = metrics[key];
      stats.push(stat(labelify(key), String(value), true));
    });
    $('#result-stats').innerHTML = stats.join('');

    const detail = function (label, value) {
      return '<div class="detail-item"><dt>' + esc(label) + '</dt><dd>' + esc(value === undefined || value === null || value === '' ? '—' : value) + '</dd></div>';
    };
    const summary = [
      detail('Scan ID', scan.id),
      detail('Image ID', scan.image_id),
      detail('Mode', scan.mode),
      detail('Status', scan.status),
      detail('Selected sources', formatList(scan.selected_sources)),
      detail('Unavailable sources', formatList(scan.unavailable_sources)),
      detail('Threshold', fmtPercent(scan.threshold)),
      detail('Started', fmtDate(scan.started_at)),
      detail('Finished', fmtDate(scan.finished_at)),
      detail('Error', scan.error)
    ];
    Object.keys(metrics).forEach(function (key) {
      summary.push(detail('Metric · ' + labelify(key), typeof metrics[key] === 'object' ? JSON.stringify(metrics[key]) : metrics[key]));
    });
    $('#results-summary').innerHTML = '<dl class="detail-grid">' + summary.join('') + '</dl>';
    $('#match-count').textContent = String(matches.length);

    if (!matches.length) {
      $('#matches-container').innerHTML = '<table><thead><tr><th>Source</th><th>Similarity</th><th>Flags</th><th>Deepfake</th><th>Model</th></tr></thead><tbody>'
        + emptyRow(5, 'No candidate matches for this scan at the configured threshold.') + '</tbody></table>';
      return;
    }

    const rows = matches.map(function (match, index) {
      const df = match.deepfake || {};
      const flags = [];
      if (match.exact === true || match.exact === 'true') flags.push('<span class="badge badge-exact">exact hash</span>');
      else flags.push('<span class="badge badge-info">candidate</span>');
      if (match.forensics && typeof match.forensics === 'object') flags.push('<span class="badge badge-muted">EXIF data</span>');
      const refUrl = match.url || (match.forensics && match.forensics.url) || '';
      const detailHtml = '<div class="detail-grid">'
        + detail('Source ID', match.source_id)
        + detail('Category', match.category)
        + detail('Source ref', match.source_ref)
        + detail('SHA-256', match.sha256)
        + detail('pHash', match.phash)
        + detail('Created', fmtDate(match.created_at))
        + detail('Deepfake status', df.status)
        + detail('Deepfake label', df.label)
        + detail('Score', fmtPercent(df.score))
        + detail('Model', df.model_name)
        + detail('Model threshold', fmtPercent(df.model_threshold))
        + detail('Uncertain', df.uncertain === true ? 'yes' : (df.uncertain === false ? 'no' : '—'))
        + '</div>'
        + (refUrl ? '<p class="small">Reference: <a href="' + esc(refUrl) + '" target="_blank" rel="noopener noreferrer">'
          + esc(refUrl) + '</a></p>' : (match.source_ref ? '<p class="small">Reference: ' + esc(match.source_ref) + '</p>' : ''))
        + '<p class="small muted">Forensic metadata (raw):</p>'
        + '<pre class="json-block">' + esc(safeJson(match.forensics || {})) + '</pre>';

      return '<tr class="clickable-row" tabindex="0" role="button" aria-expanded="false" data-match-row="' + index + '">'
        + '<td><strong>' + esc(match.source_name || match.source_id || 'Source') + '</strong>'
        + '<span class="secondary mono">' + esc(shortId(match.source_id)) + '</span></td>'
        + '<td class="mono">' + esc(fmtPercent(match.similarity)) + '</td>'
        + '<td><div class="inline-tags">' + flags.join('') + '</div></td>'
        + '<td>' + deepfakeBadge(df) + '</td>'
        + '<td class="small">' + esc(df.model_name || '—') + '</td>'
        + '</tr>'
        + '<tr class="detail-row" data-detail-for="' + index + '" hidden><td colspan="5">' + detailHtml + '</td></tr>';
    }).join('');

    $('#matches-container').innerHTML = '<table><thead><tr><th>Source</th><th>Similarity</th><th>Flags</th><th>Deepfake</th><th>Model</th></tr></thead><tbody>'
      + rows + '</tbody></table>';
  }

  function toggleMatchRow(row) {
    const index = row.dataset.matchRow;
    const detail = $('[data-detail-for="' + index + '"]', $('#matches-container'));
    if (!detail) return;
    detail.hidden = !detail.hidden;
    row.setAttribute('aria-expanded', detail.hidden ? 'false' : 'true');
  }

  /* ---------------------------- Evidence & report ------------------------- */

  async function generateEvidence() {
    const scanId = $('#evidence-scan').value;
    clearAlert($('#evidence-alert'));
    $('#evidence-result').hidden = true;
    if (!scanId) {
      setAlert($('#evidence-alert'), 'warn', 'Select a completed scan first.');
      return;
    }
    const button = $('#generate-evidence-btn');
    setBusy(button, true, 'Packaging…');
    try {
      const data = await api('/api/scans/' + encodeURIComponent(scanId) + '/evidence', { method: 'POST' });
      const pkg = (data && data.package) || {};
      const url = pkg.download_url || '';
      $('#evidence-result').innerHTML = '<h3>Package ready</h3><div class="kv">'
        + '<div><dt>Package ID</dt><dd class="mono">' + esc(pkg.id || '—') + '</dd></div>'
        + '<div><dt>Files</dt><dd>' + esc(pkg.file_count === undefined ? '—' : pkg.file_count) + '</dd></div>'
        + '<div><dt>Created</dt><dd>' + esc(fmtDate(pkg.created_at)) + '</dd></div>'
        + '<div><dt>SHA-256</dt><dd class="mono">' + esc(pkg.sha256 || '—') + '</dd></div>'
        + '</div>'
        + (url ? '<div class="form-actions"><button type="button" class="btn btn-primary btn-sm" id="download-evidence-btn" data-download-url="' + esc(url) + '" data-download-name="' + esc('evidence-' + shortId(pkg.id || scanId) + '.zip') + '">Download package</button>'
          + '<span class="muted small">Downloaded through the authenticated API.</span></div>'
          + '<p class="small muted">Direct URL: <code>' + esc(url) + '</code></p>' : '')
        + '<p class="small muted">Packages are local artifacts; they are not submitted anywhere.</p>';
      $('#evidence-result').hidden = false;
      toast('ok', 'Evidence package generated.');
    } catch (err) {
      setAlert($('#evidence-alert'), 'error', 'Could not generate evidence: ' + err.message);
      toast('error', err.message);
    } finally {
      setBusy(button, false);
    }
  }

  async function downloadEvidence(button) {
    const url = button.dataset.downloadUrl;
    const name = button.dataset.downloadName || 'evidence-package.zip';
    setBusy(button, true, 'Downloading…');
    try {
      const blob = await api(url, { responseType: 'blob' });
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 2000);
      toast('ok', 'Download started.');
    } catch (err) {
      toast('error', 'Download failed: ' + err.message);
    } finally {
      setBusy(button, false);
    }
  }

  function openReportModal() {
    const scanId = $('#report-scan').value;
    clearAlert($('#report-alert'));
    if (!scanId) {
      setAlert($('#report-alert'), 'warn', 'Select a completed scan to report.');
      return;
    }
    state.pendingReportScan = scanId;
    const scan = state.scans.filter(function (s) { return String(s.id) === String(scanId); })[0] || {};
    $('#modal-facts').innerHTML = '<div><dt>Scan</dt><dd class="mono">' + esc(shortId(scanId)) + '</dd></div>'
      + '<div><dt>Mode</dt><dd>' + esc(scan.mode || '—') + '</dd></div>'
      + '<div><dt>Reference</dt><dd>Will be simulated</dd></div>'
      + '<div><dt>Transmission</dt><dd>None</dd></div>';
    $('#report-note').value = '';
    $('#report-consent').checked = false;
    $('#confirm-report').disabled = true;
    clearAlert($('#modal-alert'));
    state.lastFocused = document.activeElement;
    $('#report-modal').hidden = false;
    document.body.classList.add('modal-open');
    $('#report-consent').focus();
  }

  function closeReportModal() {
    $('#report-modal').hidden = true;
    document.body.classList.remove('modal-open');
    state.pendingReportScan = null;
    if (state.lastFocused && typeof state.lastFocused.focus === 'function') state.lastFocused.focus();
    state.lastFocused = null;
  }

  async function submitReport() {
    const scanId = state.pendingReportScan;
    if (!scanId || !$('#report-consent').checked) return;
    const button = $('#confirm-report');
    setBusy(button, true, 'Creating…');
    try {
      const data = await api('/api/scans/' + encodeURIComponent(scanId) + '/report', {
        method: 'POST',
        body: { consent: true, note: $('#report-note').value.trim() }
      });
      const report = (data && data.report) || {};
      closeReportModal();
      $('#report-result').innerHTML = '<h3>Simulated report created</h3><div class="kv">'
        + '<div><dt>Report ID</dt><dd class="mono">' + esc(report.id || '—') + '</dd></div>'
        + '<div><dt>Simulated reference</dt><dd class="mono">' + esc(report.simulated_reference || '—') + '</dd></div>'
        + '<div><dt>Status</dt><dd>' + esc(report.status || '—') + '</dd></div>'
        + '<div><dt>Created</dt><dd>' + esc(fmtDate(report.created_at)) + '</dd></div>'
        + '</div>'
        + (report.official_url ? '<p class="small">Official site (informational only): <a href="' + esc(report.official_url)
          + '" target="_blank" rel="noopener noreferrer">' + esc(report.official_url) + '</a></p>' : '')
        + '<p class="small muted">No data was transmitted. This reference is not an official case number.</p>';
      $('#report-result').hidden = false;
      clearAlert($('#report-alert'));
      toast('ok', 'Simulated report record created — nothing transmitted.');
    } catch (err) {
      setAlert($('#modal-alert'), 'error', 'Report failed: ' + err.message);
      toast('error', err.message);
    } finally {
      setBusy(button, false);
    }
  }

  /* -------------------------------- Integrity ---------------------------- */

  async function loadAudit() {
    try {
      const data = await api('/api/audit');
      state.audit = data || {};
      renderAudit();
      const badge = $('#audit-badge');
      if (typeof data.verified === 'boolean') {
        badge.textContent = data.verified ? 'chain verified' : 'chain broken';
        badge.className = 'badge ' + (data.verified ? 'badge-ok' : 'badge-danger');
      } else {
        badge.textContent = 'status unknown';
        badge.className = 'badge badge-muted';
      }
    } catch (err) {
      $('#audit-container').innerHTML = '<table><tbody>' + emptyRow(6, 'Could not load audit entries: ' + err.message) + '</tbody></table>';
    }
  }

  async function verifyAudit() {
    clearAlert($('#audit-alert'));
    try {
      const data = await api('/api/audit');
      state.audit = data || {};
      renderAudit();
      const badge = $('#audit-badge');
      if (data.verified) {
        badge.textContent = 'chain verified';
        badge.className = 'badge badge-ok';
        setAlert($('#audit-alert'), 'ok', 'Audit chain verified — every hash link is intact.');
        toast('ok', 'Audit chain verified.');
      } else {
        badge.textContent = 'chain broken';
        badge.className = 'badge badge-danger';
        setAlert($('#audit-alert'), 'error', 'Audit chain verification FAILED. First broken entry: '
          + (data.broken_at || 'unknown'));
        toast('error', 'Audit chain is broken.');
      }
    } catch (err) {
      setAlert($('#audit-alert'), 'error', 'Verification failed: ' + err.message);
      toast('error', err.message);
    }
  }

  async function runTamperDemo() {
    clearAlert($('#audit-alert'));
    const button = $('#tamper-demo-btn');
    setBusy(button, true, 'Running…');
    try {
      const data = await api('/api/audit/tamper-demo', { method: 'POST' });
      const live = data.live_chain_verified === true;
      const tampered = data.tampered_copy_verified === true;
      $('#tamper-result').innerHTML = '<h3>Tamper demonstration</h3><div class="kv">'
        + '<div><dt>Live chain verified</dt><dd>' + (live ? 'yes' : 'no') + '</dd></div>'
        + '<div><dt>Tampered copy verified</dt><dd>' + (tampered ? 'yes' : 'no') + '</dd></div>'
        + '<div><dt>Broken at</dt><dd class="mono">' + esc(data.broken_at || '—') + '</dd></div>'
        + '</div><pre class="json-block">' + esc(safeJson(data.details || {})) + '</pre>'
        + '<p class="small muted">A modified copy fails verification while the live chain remains intact.</p>';
      $('#tamper-result').hidden = false;
      setAlert($('#audit-alert'), 'warn', 'Demo complete: live chain ' + (live ? 'valid' : 'invalid')
        + ', tampered copy ' + (tampered ? 'valid' : 'invalid') + '.');
      toast('warn', 'Tamper demo complete — see details.');
      await loadAudit();
    } catch (err) {
      setAlert($('#audit-alert'), 'error', 'Tamper demo failed: ' + err.message);
      toast('error', err.message);
    } finally {
      setBusy(button, false);
    }
  }

  function renderAudit() {
    const entries = (state.audit && Array.isArray(state.audit.entries)) ? state.audit.entries : [];
    $('#audit-count').textContent = String(entries.length);
    if (!entries.length) {
      $('#audit-container').innerHTML = '<table><thead><tr><th>#</th><th>Time</th><th>Event</th><th>Actor</th><th>Hash</th><th>Previous</th></tr></thead><tbody>'
        + emptyRow(6, 'No audit entries recorded yet.') + '</tbody></table>';
      return;
    }
    const brokenAt = state.audit && state.audit.broken_at;
    const rows = entries.map(function (entry, index) {
      const id = pick(entry, ['id', 'entry_id']);
      const isBroken = brokenAt !== undefined && String(brokenAt) === String(id);
      return '<tr' + (isBroken ? ' class="bad"' : '') + '>'
        + '<td class="mono">' + esc(index + 1) + (isBroken ? ' <span class="badge badge-danger">broken</span>' : '') + '</td>'
        + '<td class="nowrap">' + esc(fmtDate(pick(entry, ['created_at', 'timestamp', 'time']))) + '</td>'
        + '<td>' + esc(pick(entry, ['action', 'event', 'event_type', 'type', 'method', 'path']))
        + '<span class="secondary">' + esc(typeof pick(entry, ['details', 'message', 'description']) === 'string'
          ? pick(entry, ['details', 'message', 'description']) : '') + '</span></td>'
        + '<td>' + esc(pick(entry, ['actor', 'user_email', 'email', 'user_id'])) + '</td>'
        + '<td><code class="hash" title="' + esc(pick(entry, ['hash', 'sha256', 'current_hash', 'entry_hash'])) + '">'
        + esc(pick(entry, ['hash', 'sha256', 'current_hash', 'entry_hash'])) + '</code></td>'
        + '<td><code class="hash" title="' + esc(pick(entry, ['previous_hash', 'prev_hash', 'prev'])) + '">'
        + esc(pick(entry, ['previous_hash', 'prev_hash', 'prev'])) + '</code></td>'
        + '</tr>';
    }).join('');
    $('#audit-container').innerHTML = '<table><thead><tr><th>#</th><th>Time</th><th>Event</th><th>Actor</th><th>Hash</th><th>Previous</th></tr></thead><tbody>'
      + rows + '</tbody></table>';
  }

  /* ------------------------------ Dashboard -------------------------------- */

  function barChart(items, key, value) {
    if (!items || !items.length) return '<p class="muted small">No data recorded yet.</p>';
    const max = Math.max.apply(null, items.map(function (item) { return Number(item[value]) || 0; })) || 1;
    return items.map(function (item) {
      const width = Math.max(2, Math.round((Number(item[value]) || 0) / max * 100));
      return '<div class="bar-row"><span class="bar-label">' + esc(item[key]) + '</span>'
        + '<span class="bar-track"><span class="bar-fill" style="width:' + width + '%"></span></span>'
        + '<span class="bar-value">' + esc(item[value]) + '</span></div>';
    }).join('');
  }

  async function loadDashboard() {
    const stats = $('#dashboard-stats');
    if (!stats) return;
    stats.innerHTML = loadingRow(1, 'Loading overview…');
    try {
      const data = await api('/api/dashboard');
      const counts = data.counts || {};
      stats.innerHTML = [
        ['Images', counts.images], ['Scans', counts.scans], ['Matches', counts.matches],
        ['Exact hits', counts.exact_matches], ['Active sessions', counts.active_sessions]
      ].map(function (pair) {
        return '<div class="stat-card"><span class="stat-label">' + esc(pair[0]) + '</span>'
          + '<span class="stat-value">' + esc(pair[1]) + '</span></div>';
      }).join('');
      $('#category-chart').innerHTML = barChart(data.categories, 'category', 'count');

      const deepfake = data.deepfake || {};
      const bands = deepfake.bands || {};
      const bandItems = [
        { band: 'Low (<45%)', count: bands.low },
        { band: 'Uncertain (45–60%)', count: bands.uncertain },
        { band: 'Elevated (≥60%)', count: bands.elevated }
      ];
      $('#deepfake-chart').innerHTML = barChart(bandItems, 'band', 'count')
        + '<p class="muted small">Average model score: '
        + (deepfake.average_score === null || deepfake.average_score === undefined
          ? '—' : esc(deepfake.average_score) + '%') + ' across '
        + esc(deepfake.sample_size || 0) + ' scored matches. Advisory only.</p>';

      const recent = data.recent_scans || [];
      $('#recent-activity').innerHTML = recent.length
        ? '<table><thead><tr><th>Scan</th><th>Mode</th><th>Status</th><th>Started</th></tr></thead><tbody>'
          + recent.map(function (scan) {
            return '<tr><td class="mono">#' + esc(scan.id) + '</td><td>' + esc(scan.mode)
              + '</td><td>' + statusBadge(scan.status) + '</td><td class="nowrap">'
              + esc(fmtDate(scan.created_at)) + '</td></tr>';
          }).join('') + '</tbody></table>'
        : emptyRow(4, 'No scans yet. Upload an image and run a scan to populate this view.');

      const events = data.security_events || [];
      $('#security-activity').innerHTML = events.length
        ? '<ul class="event-list">' + events.map(function (event) {
          return '<li><span class="event-dot"></span><span class="event-main">'
            + esc(labelify(event.event)) + '</span><span class="muted small">'
            + esc(fmtDate(event.created_at)) + '</span></li>';
        }).join('') + '</ul>'
        : '<p class="muted small">No account security events yet.</p>';
      $('#audit-overview-badge').textContent = data.audit_verified ? 'chain verified' : 'chain issue';
      $('#audit-overview-badge').className = 'badge ' + (data.audit_verified ? 'badge-ok' : 'badge-danger');
    } catch (err) {
      stats.innerHTML = emptyRow(1, err.message);
      toast('error', err.message);
    }
  }

  /* ------------------------------ Security -------------------------------- */

  async function loadSessions() {
    const container = $('#sessions-container');
    if (!container) return;
    container.innerHTML = loadingRow(5, 'Loading sessions…');
    try {
      const data = await api('/api/auth/sessions');
      const policy = data.policy || {};
      $('#session-policy').textContent = 'Sessions expire after ' + Math.round((policy.ttl_seconds || 0) / 3600)
        + ' h · account locks for ' + Math.round((policy.lockout_seconds || 0) / 60)
        + ' min after ' + (policy.max_failed_logins || 5) + ' failed logins.';
      const sessions = data.sessions || [];
      container.innerHTML = sessions.length
        ? '<table><thead><tr><th>Session</th><th>Created</th><th>Last seen</th><th>Device</th><th></th></tr></thead><tbody>'
          + sessions.map(function (session) {
            return '<tr><td class="mono">' + esc(shortId(session.token_hash)) + '</td>'
              + '<td class="nowrap">' + esc(fmtDate(session.created_at)) + '</td>'
              + '<td class="nowrap">' + esc(fmtDate(session.last_seen_at)) + '</td>'
              + '<td>' + esc((session.user_agent || 'unknown').slice(0, 70)) + '</td>'
              + '<td><button class="btn btn-danger btn-sm" type="button" data-revoke-session="'
              + esc(session.token_hash) + '">Revoke</button></td></tr>';
          }).join('') + '</tbody></table>'
        : emptyRow(5, 'No active sessions.');
    } catch (err) {
      container.innerHTML = emptyRow(5, err.message);
    }
  }

  async function revokeSession(hash) {
    try {
      await api('/api/auth/sessions/' + encodeURIComponent(hash), { method: 'DELETE' });
      toast('ok', 'Session revoked.');
      await loadSessions();
    } catch (err) { toast('error', err.message); }
  }

  async function revokeAllSessions() {
    try {
      const data = await api('/api/auth/sessions');
      const sessions = data.sessions || [];
      for (let i = 0; i < sessions.length; i += 1) {
        await api('/api/auth/sessions/' + encodeURIComponent(sessions[i].token_hash), { method: 'DELETE' });
      }
      toast('ok', 'All sessions revoked. Sign in again to continue.');
      clearSession();
      showAuthView();
      setAuthMode('login');
    } catch (err) { toast('error', err.message); }
  }

  async function submitPasswordChange(event) {
    event.preventDefault();
    clearAlert($('#password-alert'));
    const current = $('#current-password').value;
    const next = $('#new-password').value;
    const confirm = $('#confirm-password').value;
    if (next !== confirm) {
      setAlert($('#password-alert'), 'error', 'New passwords do not match.');
      return;
    }
    const button = $('#password-submit');
    setBusy(button, true, 'Updating…');
    try {
      await api('/api/auth/password', {
        method: 'POST',
        body: { current_password: current, new_password: next }
      });
      $('#password-form').reset();
      setAlert($('#password-alert'), 'ok', 'Password updated. Other sessions were revoked.');
      toast('ok', 'Password updated.');
      await loadSessions();
    } catch (err) {
      setAlert($('#password-alert'), 'error', err.message);
    } finally { setBusy(button, false); }
  }

  async function downloadAudit(format) {
    try {
      const blob = await api('/api/audit/export?format=' + format, { responseType: 'blob' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'sdw-audit-chain.' + format;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      toast('ok', 'Audit chain exported as ' + format.toUpperCase() + '.');
    } catch (err) { toast('error', err.message); }
  }

  /* ------------------------------- PWA ------------------------------------- */

  let deferredInstallPrompt = null;

  function wireInstallPrompt() {
    const button = $('#install-app-btn');
    if (!button) return;
    window.addEventListener('beforeinstallprompt', function (event) {
      event.preventDefault();
      deferredInstallPrompt = event;
      button.hidden = false;
    });
    button.addEventListener('click', async function () {
      if (!deferredInstallPrompt) {
        toast('info', 'Use your browser menu → “Install app” to add SecureDigitalWallet.');
        return;
      }
      deferredInstallPrompt.prompt();
      const choice = await deferredInstallPrompt.userChoice;
      deferredInstallPrompt = null;
      button.hidden = true;
      if (choice && choice.outcome === 'accepted') toast('ok', 'App installed.');
    });
  }

  function registerServiceWorker() {
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker.register('/sw.js').catch(function () { /* offline cache is optional */ });
  }

  /* --------------------------- Public demo API ----------------------------- */

  const demo = {
    seeded: false,
    images: [],
    scans: [],
    matches: {},
    packages: [],
    reports: [],
    events: [],
    nextImage: 1,
    nextScan: 1,
    nextPackage: 1,
    nextReport: 1
  };

  function demoError(message, status, payload) {
    const error = new Error(message);
    error.status = status || 400;
    error.payload = payload || { detail: message };
    throw error;
  }

  function demoHash(text, length) {
    let a = 0x811c9dc5;
    let b = 0x1000193;
    for (let i = 0; i < text.length; i += 1) {
      a = ((a ^ text.charCodeAt(i)) * 0x01000193) >>> 0;
      b = ((b + text.charCodeAt(i) * 7) * 0x85ebca6b) >>> 0;
    }
    let out = '';
    while (out.length < length) out += a.toString(16).padStart(8, '0') + b.toString(16).padStart(8, '0');
    return out.slice(0, length);
  }

  function demoNow(offsetSeconds) {
    return new Date(Date.now() - (offsetSeconds || 0) * 1000).toISOString();
  }

  function demoSources() {
    const categories = [
      ['surface_web', 'Surface Web', [
        ['surface-public-gallery', 'Public image gallery (mock)', true],
        ['surface-news-archive', 'Public news archive (mock)', false]
      ]],
      ['social_media', 'Social Media', [
        ['social-facebook-dataset', 'Facebook approved dataset', true],
        ['social-instagram-dataset', 'Instagram approved dataset', true]
      ]],
      ['deep_web', 'Deep Web', [
        ['deep-repository-alpha', 'Authorized repository Alpha', true],
        ['deep-repository-beta', 'Authorized repository Beta', false]
      ]],
      ['dark_web', 'Dark Web', [
        ['dark-ti-feed', 'Approved threat-intel feed', true],
        ['dark-simulated-tor', 'Simulated Tor resource', true]
      ]]
    ];
    return categories.map(function (entry) {
      return {
        id: entry[0], name: entry[1], description: 'Authorized/simulated demo source category.',
        sources: entry[2].map(function (source) {
          return {
            id: source[0], name: source[1], category: entry[0], available: source[2],
            candidate_count: source[2] ? 24 : 0,
            url_or_dataset: 'demo://' + source[0],
            detail: source[2] ? 'Public demo fixture — no live source access.' : 'Simulated unavailable source.'
          };
        })
      };
    });
  }

  function demoMatch(scan, source, index) {
    const categories = demoSources();
    let category = 'surface_web';
    categories.forEach(function (group) {
      group.sources.forEach(function (item) { if (item.id === source) category = group.id; });
    });
    const exact = index === 0;
    const similarity = exact ? 100 : [93.75, 90.625, 87.5][index % 3];
    const score = [6.1, 91.4, 52.8, 12.3][index % 4];
    return {
      id: scan.id * 100 + index,
      source_id: source, category: category, source_name: source,
      source_ref: 'demo://fixture/' + scan.id + '/' + index,
      url: 'https://example.org/demo/' + source,
      similarity: similarity, exact: exact,
      sha256: demoHash(source + index, 64), phash: demoHash(source + index, 16),
      collected_at: demoNow(300), created_at: demoNow(120),
      label: exact ? 'exact-copy' : 'near-copy',
      deepfake: {
        status: 'complete', score: score, label: score >= 60 ? 'manipulation likely' : score >= 45 ? 'uncertain' : 'genuine-like',
        model_name: 'Demo ResNet-18 head (no GPU in public demo)',
        threshold: 55, uncertain: score >= 45 && score < 60
      },
      forensics: {
        gps_present: index % 2 === 0,
        gps_data: index % 2 === 0 ? 'restricted (public demo)' : 'absent',
        missing_metadata: index % 3 === 2,
        flags: index % 3 === 2 ? ['missing camera model', 'missing timestamp'] : ['metadata present'],
        camera_model: index % 3 === 2 ? null : 'DemoCam X1',
        software: index % 3 === 2 ? null : 'DemoEditor 1.0'
      }
    };
  }

  function seedDemo() {
    if (demo.seeded) return;
    demo.seeded = true;
    ['genuine_with_gps.png', 'deepfake_suspect.png', 'outsider_unmatched.png'].forEach(function (name, index) {
      demo.images.push({
        id: demo.nextImage, filename: name, content_type: 'image/png',
        sha256: demoHash(name, 64), phash: demoHash(name, 16), size: 46000 + index * 1200,
        format: 'png', width: 640, height: 480, created_at: demoNow(600 - index * 60)
      });
      demo.nextImage += 1;
    });
    const scan = {
      id: demo.nextScan, image_id: 1, mode: 'general',
      selected_sources: ['surface-public-gallery', 'social-facebook-dataset', 'deep-repository-alpha', 'dark-ti-feed'],
      unavailable_sources: [{ source_id: 'surface-news-archive', reason: 'demo expired token' },
                            { source_id: 'deep-repository-beta', reason: 'demo outage' }],
      threshold: 60, status: 'done', progress: 100, mpi_ranks: 4,
      metrics: { execution: 'public-demo simulation (MPI runs locally)', candidates: 188, no_match: false },
      error: null, started_at: demoNow(300), finished_at: demoNow(295)
    };
    demo.scans.push(scan);
    demo.nextScan += 1;
    demo.matches[scan.id] = ['surface-public-gallery', 'social-facebook-dataset', 'deep-repository-alpha', 'dark-ti-feed']
      .map(function (source, index) { return demoMatch(scan, source, index); });
    demo.events.push(
      { event: 'login_succeeded', detail: 'demo session', created_at: demoNow(300) },
      { event: 'scan_started', detail: 'general', created_at: demoNow(299) },
      { event: 'scan_completed', detail: '4 matches', created_at: demoNow(295) }
    );
  }

  function demoAudit() {
    const entries = [
      { action: 'user_login', entity: 'user:0', actor: 'demo@vercel.app' },
      { action: 'image_registered', entity: 'image:1', actor: 'demo@vercel.app' },
      { action: 'scan_started', entity: 'scan:1', actor: 'demo@vercel.app' },
      { action: 'scan_completed', entity: 'scan:1', actor: 'system' }
    ];
    let previous = '0'.repeat(64);
    return entries.map(function (entry, index) {
      const record = {
        id: index + 1, ts: demoNow(300 - index * 10), actor: entry.actor,
        action: entry.action, entity: entry.entity, details: 'public demo fixture',
        prev_hash: previous, record_hash: demoHash(JSON.stringify(entry) + previous, 64)
      };
      previous = record.record_hash;
      return record;
    }).reverse();
  }

  let demoCrcTable = null;
  function demoCrc32(bytes) {
    if (!demoCrcTable) {
      demoCrcTable = new Uint32Array(256);
      for (let n = 0; n < 256; n += 1) {
        let c = n;
        for (let k = 0; k < 8; k += 1) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
        demoCrcTable[n] = c >>> 0;
      }
    }
    let crc = 0xffffffff;
    for (let i = 0; i < bytes.length; i += 1) crc = demoCrcTable[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
    return (crc ^ 0xffffffff) >>> 0;
  }

  function demoZipBlob() {
    const encoder = new TextEncoder();
    const text = 'SecureDigitalWallet public demo — simulated evidence package. No private data.\n';
    const data = encoder.encode(text);
    const name = encoder.encode('README.txt');
    const crc = demoCrc32(data);
    const buffer = new ArrayBuffer(30 + name.length + data.length + 46 + name.length + 22);
    const view = new DataView(buffer);
    const bytes = new Uint8Array(buffer);
    let offset = 0;
    view.setUint32(offset, 0x04034b50, true); offset += 4;
    view.setUint16(offset, 20, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint32(offset, crc, true); offset += 4;
    view.setUint32(offset, data.length, true); offset += 4;
    view.setUint32(offset, data.length, true); offset += 4;
    view.setUint16(offset, name.length, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    bytes.set(name, offset); offset += name.length;
    bytes.set(data, offset); offset += data.length;
    const central = offset;
    view.setUint32(offset, 0x02014b50, true); offset += 4;
    view.setUint16(offset, 20, true); offset += 2;
    view.setUint16(offset, 20, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint32(offset, crc, true); offset += 4;
    view.setUint32(offset, data.length, true); offset += 4;
    view.setUint32(offset, data.length, true); offset += 4;
    view.setUint16(offset, name.length, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint32(offset, 0, true); offset += 4;
    view.setUint32(offset, 0, true); offset += 4;
    bytes.set(name, offset); offset += name.length;
    view.setUint32(offset, 0x06054b50, true); offset += 4;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 0, true); offset += 2;
    view.setUint16(offset, 1, true); offset += 2;
    view.setUint16(offset, 1, true); offset += 2;
    view.setUint32(offset, offset - central, true); offset += 4;
    view.setUint32(offset, central, true); offset += 4;
    view.setUint16(offset, 0, true); offset += 2;
    return new Blob([buffer], { type: 'application/zip' });
  }

  async function demoApi(path, opts) {
    seedDemo();
    const method = (opts.method || 'GET').toUpperCase();
    const body = opts.body && !(opts.body instanceof FormData) && typeof opts.body === 'string'
      ? JSON.parse(opts.body) : (opts.body && typeof opts.body === 'object' ? opts.body : {});
    const pathOnly = path.split('?')[0];
    const query = path.indexOf('?') >= 0 ? path.slice(path.indexOf('?') + 1) : '';

    if (pathOnly === '/api/health') return {
      status: 'ok', version: 'vercel-demo', demo_mode: true,
      mpi: { available: false, configured_ranks: 4, executable: 'not available in browser demo' },
      gpu: { torch: false, cuda_available: false, kernel_backend: 'simulated in public demo' },
      audit_verified: true, match_threshold: 60,
      login_policy: { cookie_auth: true, csrf_protected: true, max_failed_logins: 5, lockout_seconds: 900 },
      note: 'Public demo — MPI, CUDA and private storage run in the full local build only.'
    };
    if (pathOnly === '/api/auth/me') return { id: 0, email: 'demo@vercel.app', display_name: 'Public Demo', auth_method: 'demo' };
    if (pathOnly === '/api/auth/sessions' && method === 'GET') return {
      sessions: [{ token_hash: demoHash('demo-session', 64), created_at: demoNow(300), last_seen_at: demoNow(2), user_agent: navigator.userAgent }],
      policy: { ttl_seconds: 28800, max_failed_logins: 5, lockout_seconds: 900 }
    };
    if (pathOnly === '/api/auth/password' && method === 'POST') return { ok: true, message: 'Demo password change simulated.' };
    if (pathOnly === '/api/auth/logout' && method === 'POST') return { ok: true };
    if (pathOnly === '/api/sources') return { categories: demoSources(), total_candidates: 188, disclaimer: 'Public demo fixtures only.' };

    if (pathOnly === '/api/images' && method === 'GET') return { images: demo.images.slice() };
    if (pathOnly === '/api/images' && method === 'POST') {
      const file = opts.body instanceof FormData ? opts.body.get('file') : null;
      const filename = file && file.name ? file.name : 'demo-upload.png';
      const image = {
        id: demo.nextImage++, filename: filename, content_type: 'image/png',
        sha256: demoHash(filename + Date.now(), 64), phash: demoHash(filename + Date.now(), 16),
        size: 48000, format: 'png', width: 640, height: 480, created_at: demoNow(0)
      };
      demo.images.unshift(image);
      return { image: image };
    }
    let imageDelete = pathOnly.match(/^\/api\/images\/(\d+)$/);
    if (imageDelete && method === 'DELETE') {
      const id = Number(imageDelete[1]);
      demo.images = demo.images.filter(function (image) { return image.id !== id; });
      return { ok: true };
    }

    if (pathOnly === '/api/dashboard') {
      const scores = [];
      Object.keys(demo.matches).forEach(function (key) {
        demo.matches[key].forEach(function (match) {
          if (typeof match.deepfake.score === 'number') scores.push(match.deepfake.score);
        });
      });
      return {
        counts: {
          images: demo.images.length, scans: demo.scans.length,
          completed_scans: demo.scans.filter(function (s) { return s.status === 'done'; }).length,
          matches: scores.length, exact_matches: scores.length ? 1 : 0, active_sessions: 1
        },
        categories: [
          { category: 'surface_web', count: 1 }, { category: 'social_media', count: 1 },
          { category: 'deep_web', count: 1 }, { category: 'dark_web', count: 1 }
        ],
        deepfake: {
          average_score: scores.length ? Math.round(scores.reduce(function (a, b) { return a + b; }, 0) / scores.length * 10) / 10 : null,
          bands: {
            low: scores.filter(function (s) { return s < 45; }).length,
            uncertain: scores.filter(function (s) { return s >= 45 && s < 60; }).length,
            elevated: scores.filter(function (s) { return s >= 60; }).length
          },
          sample_size: scores.length
        },
        recent_scans: demo.scans.slice(0, 6).map(function (scan) {
          return { id: scan.id, mode: scan.mode, status: scan.status, created_at: scan.started_at };
        }),
        security_events: demo.events.slice(0, 6),
        audit_verified: true
      };
    }

    if (pathOnly === '/api/scans' && method === 'GET') return { scans: demo.scans.slice() };
    if (pathOnly === '/api/scans' && method === 'POST') {
      const mode = body.mode || 'general';
      let selected = mode === 'general'
        ? ['surface-public-gallery', 'social-facebook-dataset', 'deep-repository-alpha', 'dark-ti-feed']
        : (body.sources || []);
      if (!selected.length) demoError('Custom Scan requires at least one selected source', 400);
      const scan = {
        id: demo.nextScan++, image_id: Number(body.image_id) || 1, mode: mode,
        selected_sources: selected, unavailable_sources: [], threshold: Number(body.threshold) || 60,
        status: 'done', progress: 100, mpi_ranks: 4,
        metrics: { execution: 'public-demo simulation (MPI runs locally)', candidates: selected.length * 24, no_match: false },
        error: null, started_at: demoNow(0), finished_at: demoNow(0)
      };
      demo.scans.unshift(scan);
      demo.matches[scan.id] = selected.slice(0, 4).map(function (source, index) { return demoMatch(scan, source, index); });
      demo.events.unshift({ event: 'scan_completed', detail: mode, created_at: demoNow(0) });
      return { scan: scan };
    }
    let scanGet = pathOnly.match(/^\/api\/scans\/(\d+)$/);
    if (scanGet && method === 'GET') {
      const id = Number(scanGet[1]);
      const scan = demo.scans.filter(function (item) { return item.id === id; })[0];
      if (!scan) demoError('Scan not found in public demo', 404);
      return { scan: scan, matches: demo.matches[id] || [] };
    }
    let evidencePost = pathOnly.match(/^\/api\/scans\/(\d+)\/evidence$/);
    if (evidencePost && method === 'POST') {
      const id = Number(evidencePost[1]);
      const packageInfo = {
        id: demo.nextPackage++, scan_id: id, sha256: demoHash('package' + id, 64),
        file_count: 5, created_at: demoNow(0),
        download_url: '/api/evidence/demo/download'
      };
      demo.packages.push(packageInfo);
      return { package: packageInfo };
    }
    if (pathOnly === '/api/evidence/demo/download' && opts.responseType === 'blob') return demoZipBlob();
    let reportPost = pathOnly.match(/^\/api\/scans\/(\d+)\/report$/);
    if (reportPost && method === 'POST') {
      if (!body.consent) demoError('Explicit consent is required', 400);
      const report = {
        id: demo.nextReport++, scan_id: Number(reportPost[1]), consent: true,
        simulated_reference: 'SIM-NCCIA-DEMO-' + demo.nextReport,
        official_url: 'https://www.nccia.gov.pk/', status: 'simulated', created_at: demoNow(0)
      };
      demo.reports.push(report);
      demo.events.unshift({ event: 'simulated_report', detail: report.simulated_reference, created_at: demoNow(0) });
      return { report: report };
    }

    if (pathOnly === '/api/audit' && method === 'GET') {
      const entries = demoAudit();
      return { verified: true, broken_at: null, reason: null, head: entries[0].record_hash, entries: entries };
    }
    if (pathOnly === '/api/audit/tamper-demo' && method === 'POST') return {
      live_chain_verified: true, tampered_copy_verified: false, broken_at: 2,
      details: { note: 'Public demo simulation — no database was modified.' }
    };
    if (pathOnly === '/api/audit/export' && opts.responseType === 'blob') {
      const entries = demoAudit();
      const content = query.indexOf('format=csv') >= 0
        ? 'id,timestamp,actor,action,entity\n' + entries.map(function (e) {
          return [e.id, e.ts, e.actor, e.action, e.entity].join(',');
        }).join('\n')
        : JSON.stringify({ verified: true, entries: entries }, null, 2);
      return new Blob([content], { type: query.indexOf('format=csv') >= 0 ? 'text/csv' : 'application/json' });
    }

    demoError('This endpoint is not available in the public demo', 404);
  }

  /* ---------------------------- Event delegation -------------------------- */

  function bindEvents() {
    $('#auth-form').addEventListener('submit', submitAuth);
    $$('.auth-tab').forEach(function (tab) {
      tab.addEventListener('click', function () { setAuthMode(tab.dataset.authMode); });
    });
    $('#logout-btn').addEventListener('click', logout);

    $$('.nav-item').forEach(function (item) {
      item.addEventListener('click', function () { showSection(item.dataset.section); });
    });

    const dropzone = $('#dropzone');
    const fileInput = $('#file-input');
    dropzone.addEventListener('click', function (event) {
      // Prevent the programmatic input click (which bubbles here) from recursing.
      if (event.target !== fileInput) fileInput.click();
    });
    dropzone.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        fileInput.click();
      }
    });
    ['dragenter', 'dragover'].forEach(function (type) {
      dropzone.addEventListener(type, function (event) {
        event.preventDefault();
        dropzone.classList.add('is-dragging');
      });
    });
    ['dragleave', 'drop'].forEach(function (type) {
      dropzone.addEventListener(type, function (event) {
        event.preventDefault();
        dropzone.classList.remove('is-dragging');
      });
    });
    dropzone.addEventListener('drop', function (event) {
      uploadFiles(event.dataTransfer && event.dataTransfer.files);
    });
    fileInput.addEventListener('change', function () { uploadFiles(fileInput.files); });
    $('#refresh-images-btn').addEventListener('click', loadImages);
    $('#refresh-dashboard-btn')?.addEventListener('click', loadDashboard);
    $('#refresh-sessions-btn')?.addEventListener('click', loadSessions);
    $('#revoke-all-btn')?.addEventListener('click', revokeAllSessions);
    $('#password-form')?.addEventListener('submit', submitPasswordChange);
    $('#export-audit-json')?.addEventListener('click', function () { downloadAudit('json'); });
    $('#export-audit-csv')?.addEventListener('click', function () { downloadAudit('csv'); });

    $$('input[name="scan-mode"]').forEach(function (radio) {
      radio.addEventListener('change', function (event) {
        const custom = event.target.value === 'custom';
        $('#custom-sources').hidden = !custom;
        if (custom) loadSources();
      });
    });
    $('#select-all-sources').addEventListener('click', function () { setAllSources(true); });
    $('#clear-sources').addEventListener('click', function () { setAllSources(false); });
    $('#scan-form').addEventListener('submit', startScan);
    $('#refresh-scans-btn').addEventListener('click', loadScans);

    $('#results-select').addEventListener('change', function (event) { loadResults(event.target.value); });
    $('#evidence-scan').addEventListener('change', function () {
      clearAlert($('#evidence-alert'));
      $('#evidence-result').hidden = true;
    });
    $('#report-scan').addEventListener('change', function () {
      clearAlert($('#report-alert'));
      $('#report-result').hidden = true;
    });
    $('#generate-evidence-btn').addEventListener('click', generateEvidence);
    $('#open-report-btn').addEventListener('click', openReportModal);
    $('#close-report-modal').addEventListener('click', closeReportModal);
    $('#cancel-report').addEventListener('click', closeReportModal);
    $('#report-consent').addEventListener('change', function (event) {
      $('#confirm-report').disabled = !event.target.checked;
    });
    $('#confirm-report').addEventListener('click', submitReport);
    $('#report-modal').addEventListener('click', function (event) {
      if (event.target === $('#report-modal')) closeReportModal();
    });

    $('#refresh-audit-btn').addEventListener('click', loadAudit);
    $('#verify-audit-btn').addEventListener('click', verifyAudit);
    $('#tamper-demo-btn').addEventListener('click', runTamperDemo);

    // Delegated actions
    document.addEventListener('click', function (event) {
      const target = event.target;
      const deleteBtn = target.closest('[data-delete-image]');
      if (deleteBtn) { deleteImage(deleteBtn.dataset.deleteImage); return; }
      const viewBtn = target.closest('[data-view-scan]');
      if (viewBtn) { loadResults(viewBtn.dataset.viewScan); showSection('results'); return; }
      const downloadBtn = target.closest('[data-download-url]');
      if (downloadBtn) { downloadEvidence(downloadBtn); return; }
      const revokeBtn = target.closest('[data-revoke-session]');
      if (revokeBtn) { revokeSession(revokeBtn.dataset.revokeSession); return; }
      const matchRow = target.closest('[data-match-row]');
      if (matchRow && !target.closest('a')) { toggleMatchRow(matchRow); }
    });

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !$('#report-modal').hidden) closeReportModal();
      const matchRow = event.target.closest && event.target.closest('[data-match-row]');
      if (matchRow && (event.key === 'Enter' || event.key === ' ')) {
        event.preventDefault();
        toggleMatchRow(matchRow);
      }
    });
  }

  bootstrap();
})();
