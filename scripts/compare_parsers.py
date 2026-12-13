"""M2 Phase 2A: compare parsers on selected physical PDF pages.
Run from the M1 repository. Outputs are local, not retrieval artifacts.
No network requests unless --vision is explicitly supplied.
"""
import argparse
import base64
import csv
import getpass
import io
import json
import os
from pathlib import Path
from time import perf_counter
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

import pymupdf as fitz  # PyMuPDF (current import name)
from dotenv import load_dotenv
import pdfplumber
import pytesseract
from PIL import Image

# Edit filenames here if your downloaded originals have different names.
SAMPLES = [
    ('text', 'Tatkal Circular 2025.pdf', 1),
    ('text', 'Railways Act, 1989.pdf', 30),
    ('table', 'Booking of Luggage 2026.pdf', 1),
    ('table', 'Railway Accessibility Guidelines.pdf', 52),
    ('scan', 'Advance Reservation Circular 2024.pdf', 1),
]
MODEL = 'gemini-3.5-flash-lite'


def render(path, page):
    """Render just one page at 250 DPI, for both OCR and visual inspection."""
    with fitz.open(path) as doc:
        pix = doc[page - 1].get_pixmap(dpi=250, alpha=False)
        return Image.frombytes('RGB', (pix.width, pix.height), pix.samples)


def pymupdf_text(path, page):
    with fitz.open(path) as doc:
        return doc[page - 1].get_text(sort=True)


def plumber_text(path, page):
    with pdfplumber.open(path) as doc:
        return doc.pages[page - 1].extract_text() or ''


def pymupdf_tables(path, page):
    with fitz.open(path) as doc:
        return [table.extract() for table in doc[page - 1].find_tables().tables]


def plumber_tables(path, page):
    with pdfplumber.open(path) as doc:
        return doc.pages[page - 1].extract_tables()


def ocr(image):
    return pytesseract.image_to_string(image, lang='eng', config='--psm 3', timeout=90)


def gemini_vision(image, key, kind):
    """One explicit free-tier vision request; no automatic retries."""
    buf = io.BytesIO()
    image.save(buf, format='JPEG', quality=92)
    prompt = ('Transcribe only visible English text faithfully in reading order. '
              'Preserve dates, numbers, units and exceptions. Mark unreadable text [unclear]. '
              'Do not infer, explain, summarize or invent content.')
    if kind == 'table':
        prompt += (' Preserve each table as a separate Markdown table with every row, '
                   'column, header and footnote; do not silently fill empty cells.')
    payload = {'contents': [{'parts': [{'text': prompt}, {'inlineData': {
        'mimeType': 'image/jpeg', 'data': base64.b64encode(buf.getvalue()).decode('ascii')}}]}],
        'generationConfig': {'temperature': 0, 'maxOutputTokens': 8192}}
    req = Request(f'https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent',
                  data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json',
                  'x-goog-api-key': key}, method='POST')
    try:
        with urlopen(req, timeout=90) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f'Gemini HTTP {exc.code}; no retry attempted') from None
    except URLError:
        raise RuntimeError('Gemini network error; no retry attempted') from None
    candidates = result.get('candidates', [])
    if not candidates:
        reason = result.get('promptFeedback', {}).get('blockReason', 'UNKNOWN')
        raise RuntimeError(f'Gemini returned no candidates: {reason}')
    finish_reason = candidates[0].get('finishReason', 'UNKNOWN')
    if finish_reason != 'STOP':
        raise RuntimeError(f'Gemini finishReason: {finish_reason}')
    text = '\n'.join(p.get('text', '') for p in candidates[0].get('content', {}).get('parts', [])
                     if not p.get('thought'))
    if not text.strip():
        raise RuntimeError('Gemini completed but returned no transcription text')
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--documents', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--tesseract', default=None, help='Absolute executable path on Windows')
    parser.add_argument('--vision', choices=['scan', 'scan-and-table'],
                        help='Opt in to external processing of the scan, optionally the luggage table')
    parser.add_argument('--vision-only', action='store_true', help='Add vision results to an existing local run')
    args = parser.parse_args()
    if args.vision_only and not args.vision:
        parser.error('--vision-only requires --vision')
    if args.tesseract:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract
    missing = [name for _, name, _ in SAMPLES if not (args.documents / name).is_file()]
    if missing:
        parser.error('Missing PDFs: ' + ', '.join(missing))
    args.output.mkdir(parents=True, exist_ok=True)
    summary = args.output / 'measurements.csv'
    fields = ['page_type', 'document', 'pdf_page', 'tool', 'status', 'seconds',
              'words', 'tables', 'table_rows', 'output_file', 'error']
    if args.vision_only and not summary.is_file():
        parser.error('Run local comparison first; measurements.csv is missing')
    key = None
    if args.vision:
        print('Vision sends page images to Google. Use only public material permitted for external processing.')
        if input('Confirm permission and free-tier key by typing YES: ').strip() != 'YES':
            parser.error('External processing not authorized')
        # Reuse M1 credentials; never print the key or overwrite existing environment variables.
        load_dotenv(Path(__file__).resolve().parent.parent / '.env', override=False)
        key = (os.getenv('GEMINI_API_KEY') or '').strip()
        if not key:
            key = getpass.getpass('Gemini free-tier API key (hidden): ').strip()
        if not key:
            parser.error('API key is empty')
    rows = []
    if args.vision_only:
        with summary.open(encoding='utf-8', newline='') as f:
            rows = [r for r in csv.DictReader(f) if not r['tool'].startswith('Gemini Vision')]
    vision_blocked = False

    def measure(kind, name, page, tool, fn, table_output=False):
        stem = f'{Path(name).stem}_p{page}_{tool}'.replace(' ', '_').replace(',', '')
        start = perf_counter()
        row = dict.fromkeys(fields, '')
        row.update(page_type=kind, document=name, pdf_page=page, tool=tool)
        try:
            result = fn()
            row['seconds'] = round(perf_counter() - start, 3)
            if table_output:
                row['tables'] = len(result)
                row['table_rows'] = sum(len(t) for t in result)
                content = json.dumps(result, ensure_ascii=False, indent=2)
                count_text = ' '.join(str(cell) for table in result for r in table for cell in r if cell is not None)
                row['status'] = 'OK' if result else 'EMPTY'
                ext = '.json'
            else:
                content = count_text = result
                row['status'] = 'OK' if result.strip() else 'EMPTY'
                ext = '.txt'
            row['words'] = len(count_text.split())
            target = args.output / (stem + ext)
            target.write_text(content, encoding='utf-8')
            row['output_file'] = target.name
        except Exception as exc:
            row.update(status='ERROR', seconds=round(perf_counter() - start, 3),
                       error=str(exc)[:300] if not tool.startswith('Gemini Vision') else
                       (str(exc)[:160] if isinstance(exc, RuntimeError) else type(exc).__name__))
        rows.append(row)
        print(f"{kind:5} | p{page:<2} | {tool:16} | {row['status']:5} | "
              f"{row['seconds']:>7} s | words={row['words']} | tables={row['tables']} | {name}")
        if row['status'] == 'ERROR':
            print(f"  Error: {row['error']}")
        return row

    for kind, name, page in SAMPLES:
        path = args.documents / name
        do_vision = bool(key and (kind == 'scan' or (args.vision == 'scan-and-table' and name.startswith('Booking of Luggage'))))
        if args.vision_only and not do_vision:
            continue
        image = render(path, page)
        image.save(args.output / f'{Path(name).stem}_p{page}_original.png')
        if not args.vision_only:
            if kind == 'text':
                measure(kind, name, page, 'PyMuPDF', lambda: pymupdf_text(path, page))
                measure(kind, name, page, 'pdfplumber', lambda: plumber_text(path, page))
            elif kind == 'table':
                measure(kind, name, page, 'PyMuPDF tables', lambda: pymupdf_tables(path, page), True)
                measure(kind, name, page, 'pdfplumber tables', lambda: plumber_tables(path, page), True)
                if name.startswith('Booking of Luggage'):
                    measure(kind, name, page, 'Tesseract', lambda: ocr(image))
            else:
                measure(kind, name, page, 'Tesseract', lambda: ocr(image))
        if do_vision and not vision_blocked:
            row = measure(kind, name, page, 'Gemini Vision', lambda: gemini_vision(image, key, kind))
            if row['status'] == 'ERROR':
                vision_blocked = True  # avoid additional charges or quota errors
        elif do_vision:
            print('Vision skipped following an earlier API error.')
        image.close()
        # Save partial measurements even if a later page fails.
        with summary.open('w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    review = args.output / 'manual_review.md'
    if not review.exists():
        review.write_text('# Parser comparison - manual review\n\n'
            'Open the original PNG and each output side by side. Fill in actual findings; '
            'OK means nonempty output, not accurate extraction.\n\n'
            '| Page type / source / page | Tool | What came out | What was wrong |\n'
            '|---|---|---|---|\n' + ''.join(
                f"| {r['page_type']} / {r['document']} / {r['pdf_page']} | {r['tool']} | TODO | TODO |\n" for r in rows) +
            '\n## Selected tools\n\n- Text: TODO\n- Tables: TODO\n- Scans: TODO\n', encoding='utf-8')
    else:
        print('Existing manual_review.md preserved; add any new vision rows manually.')
    print(f'\nMeasurements: {summary}\nReview: {review}')
    print('Timing excludes page rendering; vision timing includes image encoding and network. No accuracy scores are inferred.')
    if any(r['status'] == 'ERROR' for r in rows) or vision_blocked:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
