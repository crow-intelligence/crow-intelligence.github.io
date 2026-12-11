/*
 * Double Movement: tag filtering on /daily-charts/ and the back link on each
 * chart page. No dependencies.
 *
 * Filtering is AND: with several tags picked, a chart stays only if it carries
 * every one of them. A chip that would leave no chart is disabled. The picked
 * tags live in the URL hash (#tags=economics,time-series), so a combination can
 * be linked to, and survives the round trip to a chart page and back.
 *
 * The pure functions are exposed as window.DailyCharts for the tests in
 * tests/daily-charts.test.js.
 */
(function () {
  'use strict';

  /** Charts (each {tags: [...]}) that carry every tag in `selected`. */
  function filterCharts(charts, selected) {
    return charts.filter(function (c) {
      return selected.every(function (t) { return c.tags.indexOf(t) !== -1; });
    });
  }

  /**
   * For every tag in `allTags`, how many charts would remain if it were added
   * to `selected`. A selected tag gets the size of the current result.
   */
  function tagCounts(charts, selected, allTags) {
    var counts = {};
    allTags.forEach(function (t) {
      var next = selected.indexOf(t) === -1 ? selected.concat([t]) : selected;
      counts[t] = filterCharts(charts, next).length;
    });
    return counts;
  }

  /** '#tags=a,b' -> ['a', 'b'], keeping only known tags, without duplicates. */
  function parseHash(hash, known) {
    var m = /(?:^#|&)tags=([^&]*)/.exec(hash || '');
    if (!m) return [];
    var out = [];
    decodeURIComponent(m[1]).split(',').forEach(function (t) {
      t = t.trim();
      if (t && known.indexOf(t) !== -1 && out.indexOf(t) === -1) out.push(t);
    });
    return out;
  }

  /** ['a', 'b'] -> '#tags=a,b'; [] -> ''. */
  function toHash(selected) {
    return selected.length ? '#tags=' + selected.map(encodeURIComponent).join(',') : '';
  }

  /** True when `referrer` is the landing page of the same site. */
  function cameFromLanding(referrer, origin) {
    if (!referrer) return false;
    try {
      var u = new URL(referrer);
      return u.origin === origin && /^\/daily-charts\/(index\.html)?$/.test(u.pathname);
    } catch (e) {
      return false;
    }
  }

  function initFilter(root) {
    var grid = root.querySelector('[data-dm-grid]');
    var panel = root.querySelector('[data-dm-filter]');
    if (!grid || !panel) return;

    var items = Array.prototype.slice.call(grid.querySelectorAll('.dm-item'));
    var charts = items.map(function (el) {
      return { el: el, tags: (el.getAttribute('data-tags') || '').split(/\s+/).filter(Boolean) };
    });
    var chips = Array.prototype.slice.call(panel.querySelectorAll('[data-tag]'));
    var allTags = chips.map(function (b) { return b.getAttribute('data-tag'); });
    var status = panel.querySelector('[data-dm-status]');
    var clear = panel.querySelector('[data-dm-clear]');
    var empty = root.querySelector('[data-dm-empty]');
    var selected = [];

    function render() {
      var shown = filterCharts(charts, selected);
      charts.forEach(function (c) { c.el.hidden = shown.indexOf(c) === -1; });
      var counts = tagCounts(charts, selected, allTags);
      chips.forEach(function (b) {
        var t = b.getAttribute('data-tag');
        var on = selected.indexOf(t) !== -1;
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
        b.disabled = !on && counts[t] === 0;
        var n = b.querySelector('[data-count]');
        if (n) n.textContent = counts[t];
      });
      var tpl = selected.length ? status.getAttribute('data-showing') : status.getAttribute('data-showing-all');
      status.textContent = tpl.replace('{n}', shown.length).replace('{total}', charts.length);
      clear.hidden = selected.length === 0;
      empty.hidden = shown.length !== 0;
    }

    function commit() {
      var hash = toHash(selected);
      history.replaceState(null, '', hash || window.location.pathname + window.location.search);
      render();
    }

    chips.forEach(function (b) {
      b.addEventListener('click', function () {
        var t = b.getAttribute('data-tag');
        var i = selected.indexOf(t);
        if (i === -1) selected.push(t); else selected.splice(i, 1);
        commit();
      });
    });
    clear.addEventListener('click', function () { selected = []; commit(); });
    window.addEventListener('hashchange', function () {
      selected = parseHash(window.location.hash, allTags);
      render();
    });

    selected = parseHash(window.location.hash, allTags);
    panel.hidden = false;
    render();
  }

  function initBack(doc) {
    var links = doc.querySelectorAll('[data-dm-back]');
    if (!links.length || !cameFromLanding(doc.referrer, window.location.origin)) return;
    Array.prototype.forEach.call(links, function (a) {
      a.addEventListener('click', function (e) {
        if (window.history.length > 1) {
          e.preventDefault();
          window.history.back();
        }
      });
    });
  }

  window.DailyCharts = {
    filterCharts: filterCharts,
    tagCounts: tagCounts,
    parseHash: parseHash,
    toHash: toHash,
    cameFromLanding: cameFromLanding,
    initFilter: initFilter,
    initBack: initBack,
  };

  function boot() {
    initFilter(document);
    initBack(document);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
