#!/usr/bin/env python3
"""Import the published Double Movement charts from the daily-charts repo.

The series is made in a separate, private repository (``daily-charts``). This
script reads that repository and never writes to it. It copies out what has
already gone public and turns it into Pelican input for ``/daily-charts/``.

What it selects: the rows of ``index.csv`` with ``status == done`` and a
``pub_date`` on or before ``--as-of``. The default for ``--as-of`` is today in
Europe/Budapest. Charts that are agreed but scheduled for a later day are left
out, so the page never runs ahead of the series.

What it writes (all paths relative to this repository):

- ``pelican/content/images/daily-charts/<slug>/<k>.png``: the chart PNGs,
  byte-for-byte copies, numbered from 1 in slide order.
- ``pelican/content/images/daily-charts/<slug>/<k>-thumb.webp``: a 540-px-wide
  thumbnail of every slide, for the grid (carousels are browsable there too).
- ``pelican/content/images/daily-charts/<slug>/og.png``: a 1200 × 630
  link-preview card with the whole first slide on its own background colour.
- ``pelican/content/pages/daily-charts/<slug>.md``: one Pelican page per
  chart. The body is the chart's README, verbatim, minus its H1 (the template
  renders the title) and its caption line (also rendered by the template).
  The technical sections are moved, unedited, into one ``<details>`` block.
- ``pelican/daily_charts.json``: the manifest the landing grid and the chart
  pages read. It carries a reproducibility record: the source commit, the
  as-of date and the filter applied.
- ``pelican/content/images/daily-charts/brand/``: the series' logo and banner.

Tags come from ``data/daily-charts/tags.csv`` in this repository, checked
against ``data/daily-charts/tag-vocabulary.csv``.

How it fails: it stops before writing anything if any of these hold for a
selected chart:

- it has fewer than 3 tags;
- it uses a tag that is not in the vocabulary;
- its README has no ``**Caption:**`` line;
- the number of PNGs differs from the ``images`` column.

Charts that no longer qualify have their page and images removed, so running
the import twice with the same ``--as-of`` changes nothing the second time.

Usage (needs Pillow and Markdown, both in ``pelican/.venv``)::

    pelican/.venv/bin/python scripts/import_daily_charts.py ~/projects/daily-charts
    pelican/.venv/bin/python scripts/import_daily_charts.py ~/projects/daily-charts --as-of 2026-12-14
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import markdown
from PIL import Image

REPO = Path(__file__).resolve().parent.parent
PAGES_DIR = REPO / 'pelican' / 'content' / 'pages' / 'daily-charts'
IMAGES_DIR = REPO / 'pelican' / 'content' / 'images' / 'daily-charts'
MANIFEST = REPO / 'pelican' / 'daily_charts.json'
TAGS_CSV = REPO / 'data' / 'daily-charts' / 'tags.csv'
VOCAB_CSV = REPO / 'data' / 'daily-charts' / 'tag-vocabulary.csv'

IMAGES_URL = '/images/daily-charts'
PAGES_URL = 'daily-charts'

MIN_TAGS = 3
THUMB_WIDTH = 540
THUMB_QUALITY = 82
# Link previews (LinkedIn, X, Facebook) are shown at about 1.91:1 and crop
# anything else, so each chart gets a card of this size with the whole chart
# scaled to its height and centred on the chart's own background colour.
OG_SIZE = (1200, 630)

# README sections shown inside one collapsed <details> block on the chart page.
# They are moved, not edited or cut. Every other section stays open, in the
# README's order.
TECHNICAL_SECTIONS = ('Method', 'Checks run', 'Files', 'Refresh', 'Licence', 'Made with AI')

# The Crow packages, so the About section can name only those a published chart
# actually used.
CROW_PACKAGES = ('chronowords', 'kenon', 'keyflux', 'lexograph', 'saphes')

BRAND_FILES = ('logo-badge.svg',)

_BACKLOG_SUFFIX = re.compile(r'\s*\((?:backlog idea|idea)\b[^)]*\)\s*$', re.IGNORECASE)
_CAPTION = re.compile(r'^\*\*Caption:\*\*\s*(.+?)\s*$', re.MULTILINE)


class ChartCheckError(Exception):
    """A selected chart fails a check; nothing has been written."""


# ── README parsing ─────────────────────────────────────────────────────────


def parse_title(first_line):
    """Return the chart title from the README's H1, without the backlog note.

    >>> parse_title('# Britain still works twice Keynes’s 15-hour week '
    ...             '(backlog idea No 1 · publication No 1)')
    'Britain still works twice Keynes’s 15-hour week'
    >>> parse_title('# The language of markets (backlog idea No 10, absorbs No 24 · publication No 4)')
    'The language of markets'
    >>> parse_title('No heading here')
    Traceback (most recent call last):
    ...
    ValueError: README does not start with an H1: 'No heading here'
    """
    if not first_line.startswith('# '):
        raise ValueError(f'README does not start with an H1: {first_line!r}')
    return _BACKLOG_SUFFIX.sub('', first_line[2:]).strip()


def parse_caption(text):
    """Return the ``**Caption:**`` paragraph, or None when there is none.

    >>> parse_caption('# T\\n\\n**Caption:** One line.\\n\\n## What we see\\n')
    'One line.'
    >>> parse_caption('# T\\n\\n## What we see\\n') is None
    True
    """
    m = _CAPTION.search(text)
    return m.group(1) if m else None


def split_sections(text):
    """Split a README into (preamble, [(heading, body), ...]).

    The H1 and the caption line are dropped; everything else is kept verbatim.
    The preamble is whatever sits between them and the first H2.

    >>> pre, secs = split_sections(
    ...     '# T\\n\\nIntro.\\n\\n**Caption:** C.\\n\\n## A\\nOne.\\n\\n## B\\nTwo.\\n')
    >>> pre
    'Intro.'
    >>> secs
    [('A', 'One.'), ('B', 'Two.')]
    """
    lines = text.splitlines()
    if lines and lines[0].startswith('# '):
        lines = lines[1:]
    body = '\n'.join(lines)
    body = _CAPTION.sub('', body)
    parts = re.split(r'^## (.+)$', body, flags=re.MULTILINE)
    preamble = parts[0].strip()
    sections = [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts), 2)]
    return preamble, sections


def slide_alts(sections):
    """Return the alt text for each slide, from the README's ``Slides`` list.

    Markdown emphasis is stripped. Returns [] when there is no Slides section.

    >>> slide_alts([('Slides', '1. Cover: **The fine print.** 19 hours.\\n2. **Second.** More.')])
    ['Cover: The fine print. 19 hours.', 'Second. More.']
    >>> slide_alts([('What we see', 'x')])
    []
    """
    for heading, body in sections:
        if heading == 'Slides':
            items = re.findall(r'^\d+\.\s+(.+)$', body, re.MULTILINE)
            return [plain(item) for item in items]
    return []


def plain(md_text):
    """Strip Markdown emphasis and links down to plain text.

    >>> plain('**Bold** and *italic* and [a link](https://x.org) and `code`')
    'Bold and italic and a link and code'
    """
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', md_text)
    text = re.sub(r'(\*\*|\*|`)', '', text)
    return ' '.join(text.split())


def page_body(preamble, sections):
    """Assemble the Markdown body of a chart page.

    The technical sections go, unedited and in their original order, into one
    ``<details>`` block at the end; every other section stays where it was.

    >>> print(page_body('Intro.', [('What we see', 'A.'), ('Method', 'B.'), ('Caveats', 'C.')]))
    Intro.
    <BLANKLINE>
    ## What we see
    <BLANKLINE>
    A.
    <BLANKLINE>
    ## Caveats
    <BLANKLINE>
    C.
    <BLANKLINE>
    <details class="dm-technical" markdown="1">
    <summary>Method, checks and licence</summary>
    <BLANKLINE>
    ## Method
    <BLANKLINE>
    B.
    <BLANKLINE>
    </details>
    """
    open_parts, technical = [], []
    if preamble:
        open_parts.append(preamble)
    for heading, body in sections:
        block = f'## {heading}\n\n{body}'
        (technical if heading in TECHNICAL_SECTIONS else open_parts).append(block)
    out = '\n\n'.join(open_parts)
    if technical:
        out += (
            '\n\n<details class="dm-technical" markdown="1">\n'
            '<summary>Method, checks and licence</summary>\n\n'
            + '\n\n'.join(technical)
            + '\n\n</details>'
        )
    return out


def web_slug(folder_name):
    """Turn a chart folder name into the slug used in URLs.

    The backlog number is dropped: it is internal, and the publication number
    can change when a chart is retired. The rest of the folder name is what
    stays stable.

    >>> web_slug('001_keynes_hours')
    'keynes-hours'
    >>> web_slug('193_nobel_laureates_who_left')
    'nobel-laureates-who-left'
    """
    return folder_name.split('_', 1)[1].replace('_', '-')


def md_html(text):
    """Render a Markdown fragment to HTML, as Pelican's reader would."""
    return markdown.markdown(text, extensions=['extra'], output_format='html5')


# ── Data loading and checks ────────────────────────────────────────────────


def load_vocab():
    with VOCAB_CSV.open(encoding='utf-8') as f:
        return {row['tag']: row for row in csv.DictReader(f)}


def load_tags():
    with TAGS_CSV.open(encoding='utf-8') as f:
        return {
            int(row['no']): {
                'tags': [t.strip() for t in row['tags'].split(';') if t.strip()],
                'reviewed': row['reviewed'].strip(),
            }
            for row in csv.DictReader(f)
        }


def select_rows(index_csv, as_of):
    """Rows with status 'done' published on or before `as_of`, by pub_no."""
    with index_csv.open(encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    chosen = [
        r for r in rows
        if r['status'] == 'done' and r['pub_date'] and date.fromisoformat(r['pub_date']) <= as_of
    ]
    return sorted(chosen, key=lambda r: int(r['pub_no']))


def chart_pngs(folder):
    """The chart's PNGs in slide order (by the number before `.png`)."""
    def key(png):
        last = png.stem.rsplit('_', 1)[-1]
        return (int(last) if last.isdigit() else 0, png.name)

    return sorted(folder.glob('*.png'), key=key)


def build_chart(source, row, vocab, tags):
    """Read one chart and return (manifest entry, page Markdown, [PNG paths])."""
    folder = source / row['folder']
    no = int(row['no'])
    readme = (folder / 'README.md').read_text(encoding='utf-8')
    problems = []

    title = parse_title(readme.splitlines()[0])
    caption = parse_caption(readme)
    if caption is None:
        problems.append('README has no **Caption:** line')
    preamble, sections = split_sections(readme)

    entry_tags = tags.get(no, {}).get('tags', [])
    if len(entry_tags) < MIN_TAGS:
        problems.append(f'{len(entry_tags)} tags in {TAGS_CSV.name} (need {MIN_TAGS})')
    unknown = [t for t in entry_tags if t not in vocab]
    if unknown:
        problems.append(f'tags not in the vocabulary: {", ".join(unknown)}')

    pngs = chart_pngs(folder)
    if len(pngs) != int(row['images']):
        problems.append(f'{len(pngs)} PNGs in the folder, index.csv says {row["images"]}')

    if problems:
        raise ChartCheckError(f'{row["folder"]}: ' + '; '.join(problems))

    slug = web_slug(folder.name)
    alts = slide_alts(sections)
    if len(alts) != len(pngs):
        alts = [f'{title}. {plain(caption)}'] if len(pngs) == 1 else [
            f'{title}, slide {k} of {len(pngs)}' for k in range(1, len(pngs) + 1)
        ]

    images = []
    for k, (png, alt) in enumerate(zip(pngs, alts), start=1):
        with Image.open(png) as im:
            width, height = im.size
        images.append({
            'src': f'{IMAGES_URL}/{slug}/{k}.png',
            'thumb': f'{IMAGES_URL}/{slug}/{k}-thumb.webp',
            'alt': alt,
            'width': width,
            'height': height,
        })

    what_we_see = next((body for heading, body in sections if heading == 'What we see'), '')
    entry = {
        'pub_no': int(row['pub_no']),
        'pub_date': row['pub_date'],
        'slug': slug,
        'title': title,
        'caption_html': md_html(caption),
        'caption_text': plain(caption),
        'what_we_see_html': md_html(what_we_see),
        'kind': row['kind'],
        'tags': entry_tags,
        'tags_reviewed': bool(tags[no]['reviewed']),
        'url': f'/{PAGES_URL}/{slug}.html',
        'thumb': images[0]['thumb'],
        'thumb_width': THUMB_WIDTH,
        'thumb_height': round(images[0]['height'] * THUMB_WIDTH / images[0]['width']),
        'images': images,
        'packages': [p for p in CROW_PACKAGES if re.search(rf'\b{p}\b', readme)],
        'source_folder': row['folder'],
    }

    page = '\n'.join([
        f'Title: {title}',
        f'Slug: {slug}',
        f'URL: {PAGES_URL}/{slug}.html',
        f'Save_as: {PAGES_URL}/{slug}.html',
        'Template: daily-chart',
        'Status: published',
        f'Summary: {caption}',
        f'Og_image: {IMAGES_URL}/{slug}/og.png',
        '',
        '<!-- Generated by scripts/import_daily_charts.py from the chart README in the',
        f'     daily-charts repo ({row["folder"]}). Edit the README there and re-import. -->',
        '',
        page_body(preamble, sections),
        '',
    ])
    return entry, page, pngs


# ── Writing ────────────────────────────────────────────────────────────────


def write_if_changed(path, data):
    """Write bytes or text only when they differ, so re-runs leave git clean."""
    if isinstance(data, str):
        data = data.encode('utf-8')
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


def thumbnail(png):
    with Image.open(png) as im:
        im = im.convert('RGB')
        height = round(im.height * THUMB_WIDTH / im.width)
        im = im.resize((THUMB_WIDTH, height), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, 'WEBP', quality=THUMB_QUALITY, method=6)
    return buf.getvalue()


def og_card(png):
    """A 1200 × 630 link-preview card: the whole chart, never cropped.

    The chart is scaled to the card's height and centred. The margins are
    filled with the colour of the chart's top-left pixel, so a dark chart gets
    dark margins and a paper-coloured one paper.
    """
    with Image.open(png) as im:
        im = im.convert('RGB')
        background = im.getpixel((0, 0))
        width = round(im.width * OG_SIZE[1] / im.height)
        chart = im.resize((width, OG_SIZE[1]), Image.LANCZOS)
    card = Image.new('RGB', OG_SIZE, background)
    card.paste(chart, ((OG_SIZE[0] - width) // 2, 0))
    buf = io.BytesIO()
    card.save(buf, 'PNG', optimize=True)
    return buf.getvalue()


def og_banner(svg_png):
    """The 2:1 brand header, downscaled to 1200 × 600 for link previews."""
    with Image.open(svg_png) as im:
        im = im.convert('RGB').resize((1200, 600), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, 'PNG', optimize=True)
    return buf.getvalue()


def source_commit(source):
    out = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'],
                         capture_output=True, text=True, check=False)
    return out.stdout.strip() or None


def source_dirty(source, folders):
    out = subprocess.run(['git', '-C', str(source), 'status', '--porcelain', '--', *folders],
                         capture_output=True, text=True, check=False)
    return [line[3:] for line in out.stdout.splitlines()]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('source', type=Path, help='path to the daily-charts repository (read only)')
    ap.add_argument('--as-of', type=date.fromisoformat,
                    default=datetime.now(ZoneInfo('Europe/Budapest')).date(),
                    help='include charts published on or before this date (default: today, Budapest)')
    args = ap.parse_args(argv)

    source = args.source.expanduser().resolve()
    index_csv = source / 'index.csv'
    if not index_csv.is_file():
        sys.exit(f'not a daily-charts repository (no index.csv): {source}')

    vocab, tags = load_vocab(), load_tags()
    rows = select_rows(index_csv, args.as_of)
    if not rows:
        sys.exit(f'no chart has status=done and pub_date <= {args.as_of}')

    # Check everything before writing anything.
    try:
        built = [build_chart(source, row, vocab, tags) for row in rows]
    except ChartCheckError as e:
        sys.exit(f'import stopped, nothing written: {e}')

    slugs = [entry['slug'] for entry, _, _ in built]
    if len(set(slugs)) != len(slugs):
        sys.exit(f'duplicate slugs: {slugs}')

    dirty = source_dirty(source, [e['source_folder'] for e, _, _ in built])
    if dirty:
        print('warning: uncommitted changes in the source for:', ', '.join(dirty), file=sys.stderr)

    changed = []
    for entry, page, pngs in built:
        slug = entry['slug']
        for k, png in enumerate(pngs, start=1):
            if write_if_changed(IMAGES_DIR / slug / f'{k}.png', png.read_bytes()):
                changed.append(f'{slug}/{k}.png')
            if write_if_changed(IMAGES_DIR / slug / f'{k}-thumb.webp', thumbnail(png)):
                changed.append(f'{slug}/{k}-thumb.webp')
        if write_if_changed(IMAGES_DIR / slug / 'og.png', og_card(pngs[0])):
            changed.append(f'{slug}/og.png')
        if write_if_changed(PAGES_DIR / f'{slug}.md', page):
            changed.append(f'pages/{slug}.md')

    # Remove what no longer qualifies: stale pages, image folders, extra slides.
    keep = set(slugs)
    for md in PAGES_DIR.glob('*.md'):
        if md.stem not in keep:
            md.unlink()
            changed.append(f'removed pages/{md.name}')
    for d in IMAGES_DIR.iterdir():
        if d.is_dir() and d.name != 'brand' and d.name not in keep:
            shutil.rmtree(d)
            changed.append(f'removed {d.name}/')
    for entry, _, pngs in built:
        expected = {f'{k}.png' for k in range(1, len(pngs) + 1)}
        expected |= {f'{k}-thumb.webp' for k in range(1, len(pngs) + 1)} | {'og.png'}
        for extra in (IMAGES_DIR / entry['slug']).iterdir():
            if extra.name not in expected:
                extra.unlink()
                changed.append(f'removed {entry["slug"]}/{extra.name}')

    # The series' brand: logo and banner, copied unchanged, plus a 1200x600 OG card.
    brand = source / 'brand'
    for name in BRAND_FILES:
        if write_if_changed(IMAGES_DIR / 'brand' / name, (brand / name).read_bytes()):
            changed.append(f'brand/{name}')
    if write_if_changed(IMAGES_DIR / 'brand' / 'og.png', og_banner(brand / 'header-2400x1200.png')):
        changed.append('brand/og.png')

    manifest = {
        'record': {
            'source_repo': 'daily-charts',
            'source_commit': source_commit(source),
            'as_of': args.as_of.isoformat(),
            'filter': "status == 'done' and pub_date <= as_of",
            'tags': 'data/daily-charts/tags.csv',
            'generated_by': 'scripts/import_daily_charts.py',
        },
        'charts': [entry for entry, _, _ in sorted(built, key=lambda b: -b[0]['pub_no'])],
    }
    if write_if_changed(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'):
        changed.append('daily_charts.json')

    unreviewed = [e['slug'] for e, _, _ in built if not e['tags_reviewed']]
    print(f'{len(built)} charts as of {args.as_of}; {len(changed)} file(s) changed.')
    for c in changed:
        print('  ' + c)
    if unreviewed:
        print(f'tags not yet reviewed for: {", ".join(unreviewed)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
