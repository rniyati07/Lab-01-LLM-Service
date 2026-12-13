"""M2 local ingestion: parse selected physical PDF pages, preserve tables and flag uncertainty.

Run from repository root. No API calls, embeddings or changes to the M1 backend.
The output is a review draft, not an approved retrieval index.
"""
import argparse
import csv
import json
import re
from pathlib import Path
from time import perf_counter

import pymupdf as fitz
import pdfplumber
import pytesseract
from PIL import Image

REVIEW = 'needs a person to check'


def expand_pages(items):
    pages = set()
    for item in items:
        if isinstance(item, int) and not isinstance(item, bool):
            pages.add(item)
        else:
            start, end = map(int, str(item).split('-'))
            if start > end:
                raise ValueError(f'Invalid page range: {item}')
            pages.update(range(start, end + 1))
    return pages


def tidy(text):
    # Preserve newlines, punctuation, dates, non-English text and units.
    return '\n'.join(re.sub(r'[ \t]+', ' ', line).strip()
                     for line in text.splitlines() if line.strip())


def title_issue(title):
    return title.strip().isdigit() or sum(c.isalpha() for c in title) < 3


def section_title(text):
    # A candidate title, not an inferred heading. Skip known page furniture.
    for line in text.splitlines():
        if re.match(r'^(?:TAG\s*-\s*\d+|\d+)$', line, re.I):
            continue
        if 'GAZETTE OF INDIA' in line.upper() or 'भारत का' in line:
            continue
        return line[:180]
    return ''


def block(kind, text, title, **extra):
    return {'type': kind, 'title': title, 'text': text, **extra}


def table_text(rows):
    # Keep every row and empty cell, without guessing merged-header values.
    return '\n'.join(' | '.join('' if cell is None else ' '.join(str(cell).split())
                                 for cell in row) for row in rows)


def data_table(rows):
    # Reject decorative boxes containing only a single populated column.
    return bool(rows and len(rows) >= 2 and any(
        sum(bool(str(cell).strip()) for cell in row if cell is not None) >= 2
        for row in rows))


def native_tables(page, plumber_page):
    """Try pdfplumber first; caller handles fallback on suspected table pages."""
    errors = []
    try:
        tables = [(t.bbox, t.extract()) for t in plumber_page.find_tables()]
        tables = [(box, rows) for box, rows in tables if data_table(rows)]
        if tables:
            # Exclude table characters from prose so the same table is not indexed twice.
            def outside(obj):
                if obj.get('object_type') != 'char':
                    return True
                x = (obj['x0'] + obj['x1']) / 2
                y = (obj['top'] + obj['bottom']) / 2
                return not any(a <= x <= c and b <= y <= d for a, b, c, d in [t[0] for t in tables])
            prose = plumber_page.filter(outside).extract_text() or ''
            return 'pdfplumber', tables, tidy(prose), errors
    except Exception as exc:
        errors.append(f'pdfplumber tables: {type(exc).__name__}')
    # Only call the slower fallback on pages suspected to contain a table (see caller).
    return None, [], '', errors


def fallback_tables(page):
    tables = [(tuple(t.bbox), t.extract()) for t in page.find_tables().tables]
    tables = [(box, rows) for box, rows in tables if data_table(rows)]
    # Retain non-table lines in their original page order.
    lines = []
    for b in page.get_text('dict', sort=True)['blocks']:
        for line in b.get('lines', []):
            x0, y0, x1, y1 = line['bbox']
            x, y = (x0+x1)/2, (y0+y1)/2
            if not any(a <= x <= c and b <= y <= d for (a,b,c,d), _ in tables):
                lines.append(''.join(s['text'] for s in line['spans']))
    return tables, tidy('\n'.join(lines))


def ocr_page(page):
    pix = page.get_pixmap(dpi=250, alpha=False, colorspace=fitz.csRGB)
    with Image.frombytes('RGB', (pix.width, pix.height), pix.samples) as image:
        return tidy(pytesseract.image_to_string(image, lang='eng', config='--psm 3', timeout=90))


def parse_page(page, plumber_page, source, number, force_ocr, expect_table, force_review):
    native = tidy(page.get_text(sort=True))
    reasons = []
    result = {'source': source, 'page': number, 'native_words': len(native.split()),
              'page_type': 'text', 'parser': 'PyMuPDF', 'section': '',
              'raw_text': native, 'blocks': [], 'review_reasons': reasons}
    low_text = result['native_words'] < 20
    if force_ocr or low_text:
        result.update(page_type='table' if expect_table else 'scan', parser='Tesseract')
        result['raw_text'] = ocr_page(page)
        reasons.append('OCR output requires visual verification')
        if expect_table:
            # No plain-text chunking of an unresolved table.
            reasons.append('Complex table: reconstruct complete rows and columns from original page')
        elif result['raw_text']:
            result['blocks'].append(block('text', result['raw_text'], section_title(result['raw_text'])))
    else:
        tool, tables, prose, errors = native_tables(page, plumber_page)
        reasons.extend(errors)
        if not tables and expect_table:
            try:
                tables, prose = fallback_tables(page)
                if tables:
                    tool = 'PyMuPDF tables'
            except Exception as exc:
                reasons.append(f'PyMuPDF tables: {type(exc).__name__}')
        if tables:
            result.update(page_type='table', parser=tool)
            if prose:
                result['blocks'].append(block('text', prose, section_title(prose)))
            for i, (bbox, rows) in enumerate(tables, 1):
                result['blocks'].append(block('table', table_text(rows), section_title(prose),
                                              table_number=i, rows=rows, bbox=list(bbox)))
            reasons.append('Verify table boundaries, headings, merged cells, symbols, footnotes and continuations')
        elif expect_table:
            result.update(page_type='table', parser='Tesseract')
            result['raw_text'] = ocr_page(page)
            reasons.append('Native table extraction failed; reconstruct complete table from original page')
        else:
            if not native:
                native = tidy(plumber_page.extract_text() or '')
                result.update(raw_text=native, parser='pdfplumber')
            if native:
                result['blocks'].append(block('text', native, section_title(native)))
    result['section'] = section_title(result['raw_text'])
    if title_issue(result['section']) or any(title_issue(b['title']) for b in result['blocks']):
        reasons.append('Title is numeric or has fewer than 3 letters')
    if not result['raw_text'].strip():
        reasons.append('Empty extraction')
    if re.search(r'\(cid:\d+\)|\ufffd|\[unclear\]', result['raw_text']):
        reasons.append('Unclear or broken characters in extraction')
    if force_review:
        reasons.append('Selected page has layout or scope concerns; review source')
    result['status'] = REVIEW if reasons else 'parsed'
    # Parsed is not a claim that the page is accurate or legally current.
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--documents', type=Path, default=Path('data/documents'))
    ap.add_argument('--selection', type=Path, default=Path('data/page_selection.json'))
    ap.add_argument('--output', type=Path, default=Path('data/parsed'))
    ap.add_argument('--tesseract', help='Full path to Tesseract executable, if not on PATH')
    ap.add_argument('--only', help='Optional exact PDF filename for a pilot run')
    args = ap.parse_args()
    if args.tesseract:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract
    config = json.loads(args.selection.read_text(encoding='utf-8-sig'))
    if args.only:
        if args.only not in config:
            ap.error('--only must match a filename in the selection JSON')
        config = {args.only: config[args.only]}
    missing = [name for name in config if not (args.documents / name).is_file()]
    if missing:
        ap.error('Missing PDFs: ' + ', '.join(missing))
    args.output.mkdir(parents=True, exist_ok=True)
    records = []
    for name, spec in config.items():
        selected = expand_pages(spec['pages'])
        ocr = expand_pages(spec.get('ocr_pages', []))
        tables = expand_pages(spec.get('table_pages', []))
        review = expand_pages(spec.get('review_pages', []))
        path = args.documents / name
        with fitz.open(path) as doc, pdfplumber.open(path) as plumber:
            if not selected or min(selected) < 1 or max(selected) > len(doc):
                ap.error(f'Invalid physical page selection for {name} ({len(doc)} pages)')
            for number in sorted(selected):
                start = perf_counter()
                try:
                    record = parse_page(doc[number-1], plumber.pages[number-1], name, number,
                                        number in ocr, number in tables, number in review)
                except Exception as exc:
                    record = {'source': name, 'page': number, 'page_type': 'unknown', 'parser': 'none',
                              'section': '', 'raw_text': '', 'blocks': [], 'native_words': 0,
                              'status': REVIEW, 'review_reasons': [f'Extraction error: {type(exc).__name__}: {exc}']}
                record['seconds'] = round(perf_counter()-start, 3)
                records.append(record)
                # Release pdfplumber's cached page objects on longer documents.
                plumber.pages[number-1].close()
                print(f"{name} | p{number:02} | {record['page_type']:7} | {record['parser']:15} | "
                      f"{record['status']} | {len(record['blocks'])} blocks", flush=True)
    result = {'schema_version': 1, 'review_state': 'draft', 'pages': records}
    (args.output / 'parsed_pages.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.output / 'review.csv').open('w', encoding='utf-8-sig', newline='') as f:
        fields = ['source','page','page_type','parser','native_words','words','tables','status','review_reasons','seconds']
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in records:
            writer.writerow({**{k: r[k] for k in ('source','page','page_type','parser','native_words','status','seconds')},
                             'words': len(r['raw_text'].split()),
                             'tables': sum(b['type']=='table' for b in r['blocks']),
                             'review_reasons': '; '.join(r['review_reasons'])})
    flagged = sum(r['status'] == REVIEW for r in records)
    print(f'\nSelected pages: {len(records)} | Parsed without automatic flags: {len(records)-flagged} | Needs review: {flagged}')
    print(f'Draft: {args.output / "parsed_pages.json"}\nReview queue: {args.output / "review.csv"}')
    print('No embeddings generated. Review content, section titles, tables and source permissions before indexing.')


if __name__ == '__main__':
    main()
