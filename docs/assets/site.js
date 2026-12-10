// Catalog filters, search and bulk Obtainium import. The page works without
// this script (every card and button is plain HTML); this only adds filtering.
(function () {
  // Build report: "feed" / "by app" tabs. errors.html#<slug> (the link on an
  // app page, or an app in the feed) switches to "by app" and opens that app.
  var historyButtons = Array.prototype.slice.call(document.querySelectorAll('[data-history-view]'));
  var historyPanels = Array.prototype.slice.call(document.querySelectorAll('[data-history-panel]'));
  if (historyButtons.length && historyPanels.length) {
    var showHistory = function (view) {
      historyButtons.forEach(function (button) {
        var active = button.dataset.historyView === view;
        button.classList.toggle('active', active);
        button.setAttribute('aria-selected', String(active));
      });
      historyPanels.forEach(function (panel) {
        panel.hidden = panel.dataset.historyPanel !== view;
      });
    };
    var openFromHash = function () {
      var id = decodeURIComponent(location.hash.slice(1));
      if (!id) return;
      var target = document.getElementById(id);
      if (!target) return;
      var panel = target.closest('[data-history-panel]');
      if (panel) showHistory(panel.dataset.historyPanel);
      if (target.tagName === 'DETAILS') target.open = true;
      target.scrollIntoView({block: 'start'});
    };
    historyButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        showHistory(button.dataset.historyView);
        if (location.hash) history.replaceState(null, '', location.pathname + location.search);
      });
    });
    openFromHash();
    window.addEventListener('hashchange', openFromHash);
  }

  var grid = document.getElementById('grid');
  if (!grid) return;
  var cards = Array.prototype.slice.call(grid.querySelectorAll('.app-card'));
  var data = JSON.parse(document.getElementById('apps-data').textContent || '[]');
  var byId = {};
  data.forEach(function (app) { byId[app.id] = app; });

  var q = document.getElementById('q');
  var source = document.getElementById('source');
  var sort = document.getElementById('sort');
  var count = document.getElementById('count');
  var empty = document.getElementById('empty');
  var bulk = document.getElementById('bulk-import');
  var state = { channel: '', category: '' };
  var bulkDl = document.getElementById('bulk-download');
  var selAll = document.getElementById('select-all');
  var bulkBar = document.getElementById('bulk');
  var downloadQueue = [];
  var downloadBusy = false;
  var downloadTimer = 0;
  // Direct APK link of a card (apps with one APK); others open their page.
  function apkUrl(c) {
    var a = c.querySelector('.btn-download');
    return a && /\.apk$/i.test(a.getAttribute('href')) ? a.href : '';
  }
  function en() { return document.documentElement.dataset.lang === 'en'; }
  function tr(ru, eng) { return en() ? eng : ru; }

  var params = new URLSearchParams(location.search);
  if (params.get('q')) q.value = params.get('q');
  if (params.get('source')) source.value = params.get('source');
  if (params.get('channel')) {
    // Links saved before the rename say channel=auto / channel=dev.
    var legacy = { auto: 'release', dev: 'prerelease' };
    state.channel = legacy[params.get('channel')] || params.get('channel');
  }
  if (params.get('category')) state.category = params.get('category');
  if (params.get('sort')) sort.value = params.get('sort');

  function activate(selector, attr, value) {
    document.querySelectorAll(selector).forEach(function (b) {
      var on = b.getAttribute(attr) === value;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', String(on));
    });
  }

  function picked() {
    return cards.filter(function (c) { return c.querySelector('input').checked; });
  }

  function updateBulk(visible) {
    var sel = picked();
    var list = (sel.length ? sel : visible).map(function (c) { return byId[c.dataset.id]; }).filter(Boolean);
    bulk.textContent = sel.length ? tr('Импортировать выбранные', 'Import selected') + ' (' + sel.length + ')'
      : (visible.length === cards.length ? tr('Импортировать все', 'Import all')
        : tr('Импортировать показанные', 'Import shown') + ' (' + visible.length + ')');
    bulk.href = list.length ? 'obtainium://apps/' + encodeURIComponent(JSON.stringify(list)) : '#';
    if (list.length) bulk.removeAttribute('aria-disabled'); else bulk.setAttribute('aria-disabled', 'true');
    var dl = sel.filter(function (c) { return apkUrl(c); });
    bulkDl.disabled = downloadBusy ? false : !dl.length;
    bulkDl.textContent = tr('Скачать выбранное', 'Download selected') + (dl.length ? ' (' + dl.length + ')' : '');
    var shown = cards.filter(function (c) { return !c.hidden; });
    var allOn = shown.length && shown.every(function (c) { return c.querySelector('input').checked; });
    selAll.textContent = allOn ? tr('Снять все', 'Clear all') : tr('Выбрать все', 'Select all');
    cards.forEach(function (c) { c.classList.toggle('picked', c.querySelector('input').checked); });
  }

  function apply() {
    var text = q.value.trim().toLowerCase();
    var visible = cards.filter(function (c) {
      var ok = (!text || c.dataset.name.indexOf(text) !== -1)
        && (!state.channel || c.dataset.channel === state.channel)
        && (!source.value || c.dataset.source === source.value)
        && (!state.category || c.dataset.category === state.category);
      c.hidden = !ok;
      return ok;
    });
    var sorted = cards.slice().sort(function (a, b) {
      return sort.value === 'name'
        ? a.querySelector('.name').textContent.localeCompare(b.querySelector('.name').textContent)
        : String(b.dataset.date).localeCompare(String(a.dataset.date));
    });
    sorted.forEach(function (c) { grid.appendChild(c); });
    count.textContent = tr('Приложений: ', 'Apps: ') + visible.length
      + (visible.length !== cards.length ? tr(' из ', ' of ') + cards.length : '');
    empty.hidden = visible.length > 0;
    activate('.seg-btn', 'data-channel', state.channel);
    activate('.chip', 'data-category', state.category);
    var p = new URLSearchParams();
    if (text) p.set('q', text);
    if (state.channel) p.set('channel', state.channel);
    if (source.value) p.set('source', source.value);
    if (state.category) p.set('category', state.category);
    if (sort.value !== 'date') p.set('sort', sort.value);
    history.replaceState(null, '', location.pathname + (p.toString() ? '?' + p : '') + location.hash);
    updateBulk(visible);
  }

  var searchTimer = 0;
  q.addEventListener('input', function () {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(apply, 120);
  });
  source.addEventListener('change', apply);
  sort.addEventListener('change', apply);
  document.querySelectorAll('.seg-btn').forEach(function (b) {
    b.addEventListener('click', function () { state.channel = b.dataset.channel; apply(); });
  });
  document.querySelectorAll('.chip').forEach(function (b) {
    b.addEventListener('click', function () { state.category = b.dataset.category; apply(); });
  });
  var toggle = document.getElementById('select-toggle');
  toggle.addEventListener('click', function () {
    var on = !grid.classList.contains('selecting');
    grid.classList.toggle('selecting', on);
    bulkBar.classList.toggle('selecting', on);
    toggle.setAttribute('aria-pressed', String(on));
    toggle.textContent = on ? tr('Отменить', 'Cancel') : tr('Выбрать', 'Select');
    if (!on) cards.forEach(function (c) { c.querySelector('input').checked = false; });
    updateBulk(cards.filter(function (c) { return !c.hidden; }));
  });
  selAll.addEventListener('click', function () {
    var shown = cards.filter(function (c) { return !c.hidden; });
    var allOn = shown.every(function (c) { return c.querySelector('input').checked; });
    shown.forEach(function (c) { c.querySelector('input').checked = !allOn; });
    updateBulk(shown);
  });
  // Browsers allow one download per click, so the APKs start one by one;
  // the browser may ask once to allow several downloads from this site.
  function downloadNext() {
    if (!downloadQueue.length) {
      downloadBusy = false;
      updateBulk(cards.filter(function (c) { return !c.hidden; }));
      return;
    }
    var total = downloadQueue.length;
    var u = downloadQueue.shift();
    bulkDl.textContent = tr('Downloading...', 'Downloading...') + ' (' + (total - downloadQueue.length) + '/' + total + ')';
    var a = document.createElement('a');
    a.href = u; a.rel = 'noopener'; a.style.display = 'none';
    document.body.appendChild(a); a.click(); a.remove();
    downloadTimer = setTimeout(downloadNext, 1800);
  }
  bulkDl.addEventListener('click', function () {
    if (downloadBusy) {
      clearTimeout(downloadTimer);
      downloadQueue = [];
      downloadBusy = false;
      updateBulk(cards.filter(function (c) { return !c.hidden; }));
      return;
    }
    downloadQueue = picked().map(apkUrl).filter(Boolean);
    if (!downloadQueue.length) return;
    downloadBusy = true;
    downloadNext();
  });
  if (location.hash === '#help') document.getElementById('help').open = true;
  grid.addEventListener('change', function () {
    updateBulk(cards.filter(function (c) { return !c.hidden; }));
  });
  document.addEventListener('langchange', function () {
    var on = grid.classList.contains('selecting');
    toggle.textContent = on ? tr('Отменить', 'Cancel') : tr('Выбрать', 'Select');
    apply();
  });
  apply();
})();
