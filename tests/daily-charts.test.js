import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

// Resolved from the project root: under jsdom `import.meta.url` is not a file:// URL.
const SOURCE = readFileSync(
  resolve(process.cwd(), 'pelican/themes/crow-dark/static/js/daily-charts.js'),
  'utf8'
);

/** Run the script against the current document, as a <script> would. */
function boot() {
  new Function(SOURCE)();
  return window.DailyCharts;
}

const CHARTS = [
  { slug: 'a', tags: ['economics', 'time-series', 'britain'] },
  { slug: 'b', tags: ['economics', 'inequality', 'time-series'] },
  { slug: 'c', tags: ['war-and-conflict', 'time-series', 'global'] },
  { slug: 'd', tags: ['science', 'map', 'carousel'] },
];
const ALL = [...new Set(CHARTS.flatMap((c) => c.tags))];

describe('filterCharts (AND semantics)', () => {
  const DC = boot();

  it('returns everything when nothing is selected', () => {
    expect(DC.filterCharts(CHARTS, [])).toHaveLength(4);
  });

  it('keeps only charts carrying every selected tag', () => {
    const slugs = (sel) => DC.filterCharts(CHARTS, sel).map((c) => c.slug);
    expect(slugs(['economics'])).toEqual(['a', 'b']);
    expect(slugs(['economics', 'inequality'])).toEqual(['b']);
    expect(slugs(['economics', 'map'])).toEqual([]);
  });

  it('adding a tag never widens the result', () => {
    for (const t of ALL) {
      for (const u of ALL) {
        const one = DC.filterCharts(CHARTS, [t]);
        const two = DC.filterCharts(CHARTS, [t, u]);
        expect(two.every((c) => one.includes(c))).toBe(true);
      }
    }
  });
});

describe('tagCounts', () => {
  const DC = boot();

  it('counts what would remain if each tag were added', () => {
    const counts = DC.tagCounts(CHARTS, ['economics'], ALL);
    expect(counts.inequality).toBe(1);
    expect(counts['time-series']).toBe(2);
    expect(counts.map).toBe(0); // would be disabled
    expect(counts.economics).toBe(2); // selected: size of the current result
  });
});

describe('hash round trip', () => {
  const DC = boot();

  it('parses and writes the tags hash', () => {
    expect(DC.parseHash('#tags=economics,time-series', ALL)).toEqual(['economics', 'time-series']);
    expect(DC.toHash(['economics', 'time-series'])).toBe('#tags=economics,time-series');
    expect(DC.toHash([])).toBe('');
    for (const sel of [[], ['map'], ['economics', 'inequality', 'time-series']]) {
      expect(DC.parseHash(DC.toHash(sel), ALL)).toEqual(sel);
    }
  });

  it('ignores unknown tags, duplicates and other hashes', () => {
    expect(DC.parseHash('#tags=economics,nonsense,economics', ALL)).toEqual(['economics']);
    expect(DC.parseHash('#top', ALL)).toEqual([]);
    expect(DC.parseHash('', ALL)).toEqual([]);
  });
});

describe('cameFromLanding', () => {
  const DC = boot();
  const o = 'https://crowintelligence.org';

  it('recognises the landing page only', () => {
    expect(DC.cameFromLanding(`${o}/daily-charts/`, o)).toBe(true);
    expect(DC.cameFromLanding(`${o}/daily-charts/#tags=economics`, o)).toBe(true);
    expect(DC.cameFromLanding(`${o}/daily-charts/index.html`, o)).toBe(true);
    expect(DC.cameFromLanding(`${o}/daily-charts/moore.html`, o)).toBe(false);
    expect(DC.cameFromLanding('https://example.com/daily-charts/', o)).toBe(false);
    expect(DC.cameFromLanding('', o)).toBe(false);
  });
});

describe('the filter on a page', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/daily-charts/');
    document.body.innerHTML = `
      <div data-dm-filter hidden>
        ${ALL.map((t) => `<button data-tag="${t}"><span data-count></span></button>`).join('')}
        <p data-dm-status data-showing="Showing {n} of {total} charts" data-showing-all="All {total} charts"></p>
        <button data-dm-clear hidden></button>
      </div>
      <ul data-dm-grid>
        ${CHARTS.map((c) => `<li class="dm-item" data-tags="${c.tags.join(' ')}" id="${c.slug}"></li>`).join('')}
      </ul>
      <p data-dm-empty hidden></p>`;
  });

  const chip = (t) => document.querySelector(`[data-tag="${t}"]`);
  const visible = () => [...document.querySelectorAll('.dm-item')].filter((li) => !li.hidden).map((li) => li.id);

  it('shows the panel and every chart on load', () => {
    boot(); // the script initialises the filter itself
    expect(document.querySelector('[data-dm-filter]').hidden).toBe(false);
    expect(visible()).toEqual(['a', 'b', 'c', 'd']);
    expect(document.querySelector('[data-dm-status]').textContent).toBe('All 4 charts');
  });

  it('combines tags, disables dead ends and writes the hash', () => {
    boot(); // the script initialises the filter itself
    chip('economics').click();
    chip('inequality').click();
    expect(visible()).toEqual(['b']);
    expect(chip('economics').getAttribute('aria-pressed')).toBe('true');
    expect(chip('map').disabled).toBe(true);
    expect(window.location.hash).toBe('#tags=economics,inequality');
    expect(document.querySelector('[data-dm-status]').textContent).toBe('Showing 1 of 4 charts');
    document.querySelector('[data-dm-clear]').click();
    expect(visible()).toEqual(['a', 'b', 'c', 'd']);
    expect(window.location.hash).toBe('');
  });

  it('restores the selection from the hash', () => {
    window.history.replaceState(null, '', '/daily-charts/#tags=time-series,global');
    boot(); // the script initialises the filter itself
    expect(visible()).toEqual(['c']);
  });
});
