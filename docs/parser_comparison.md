# M2 — PDF Parser Comparison

## Objective and method

Compare normal-text, structured-table, difficult-table and scanned-page extraction on five representative physical PDF pages from the railway passenger-services corpus. Each tool was run on the selected page; outputs were reviewed against the original rendered pages. Times are individual observed runs (not benchmark averages across repeated trials). Timing excludes page rendering; Vision timing includes image encoding and network. Word counts are descriptive, not accuracy scores. `OK` means nonempty output, `EMPTY` means no extracted content for the requested operation, and `ERROR` means extraction failed.

## Observed results

| Page type / source / physical PDF page | Tool | Time (s) | What came out | What was wrong |
|---|---|---:|---|---|
| Text / Tatkal Circular 2025 / 1 | PyMuPDF | 0.016 | 288 words; English body, authentication dates and booking windows preserved | Missing Hindi heading characters; excess whitespace and flattened addressee layout |
| Text / Tatkal Circular 2025 / 1 | pdfplumber | 0.114 | 286 words; same relevant English policy details | Hindi CID markers and broken characters; addressee columns combined |
| Text / Railways Act, 1989 / 30 | PyMuPDF | 0.029 | 620 words; sections 50–56 in order | Extra whitespace and printed page number; section 56 continues onto the next page in the source |
| Text / Railways Act, 1989 / 30 | pdfplumber | 0.118 | 620 words; identical to PyMuPDF after whitespace normalization | Printed page number retained; section 56 continues onto the next page in the source |
| Difficult table / Booking of Luggage 2026 / 1 | PyMuPDF tables | 2.137 | Empty JSON array; zero tables | Did not detect the visible luggage table |
| Difficult table / Booking of Luggage 2026 / 1 | pdfplumber tables | 8.355 | Empty JSON array; zero tables | Did not detect the visible luggage table |
| Difficult table / Booking of Luggage 2026 / 1 | Tesseract | 3.089 | 857 words; all 15 numerical values across the five luggage-class rows match the original | Flattened table, multiline headers, stray parentheses, OCR character substitutions and an intrusive page number; structured reconstruction needed |
| Difficult table / Booking of Luggage 2026 / 1 | Gemini Vision | 4.099 | ERROR; no accepted extraction | RECITATION finish reason; no usable output; no further retry on this page |
| Structured tables / Railway Accessibility Guidelines / 52 | PyMuPDF tables | 1.296 | 3 tables, 18 rows including headers, 187 words | Merged-header nulls; private-use checkmark glyphs; section titles and external footnotes absent from table output |
| Structured tables / Railway Accessibility Guidelines / 52 | pdfplumber tables | 0.339 | Same 3 tables, 18 rows including headers, 187 words; JSON equal to PyMuPDF | Same merged-header, glyph and surrounding-context limitations |
| Scan / Advance Reservation Circular 2024 / 1 | Tesseract | 1.330 | 255 words; all seven checked reservation-policy facts preserved | Garbled bilingual heading, signature/stamp text and minor character errors |
| Scan / Advance Reservation Circular 2024 / 1 | Gemini Vision | 4.201 | 250 words; all seven checked reservation-policy facts preserved, cleaner main text | Stamp details omitted and layout normalized; not an exact facsimile transcription |

The final failed luggage Vision measurement was preserved from `measurements_before_scan.csv`, since the subsequent scan-only run replaced the Vision rows in `measurements.csv`. The 12 distinct page/tool results are consolidated without duplicating the ten local measurements. Earlier Vision troubleshooting included HTTP 401 and an initially generic generation-failure message; these were not separate parser benchmark samples.

## Selected tools

| Page type | Primary | Fallback / handling | Rationale |
|---|---|---|---|
| Normal English text | PyMuPDF | pdfplumber | Comparable relevant content; mean of two observed times 22.5 ms vs 116 ms |
| Structured digital tables | pdfplumber | PyMuPDF table extraction | Identical JSON on the sample, about 3.8x faster |
| Scanned pages | Tesseract (English) | Gemini Vision, only for permitted external processing | Both preserved the seven checked policy facts; local OCR was faster and does not require an external API |
| Difficult tables / incomplete text layer | Tesseract + verified structured reconstruction | Flag for human review if uncertain | Native table extraction failed and Vision was blocked on the luggage page; all checked numeric cells survived OCR but structure was flattened |

## Implications for the unified parser

- Preserve source, physical PDF page and section metadata. Printed page numbers are distinct from physical PDF page numbers.
- Preserve English policy text; remove layout noise carefully without losing dates, units, exceptions or section boundaries.
- Keep complete tables intact and attach captions, headings and applicable footnotes. Normalize merged headers and checkmarks only after validating their meaning. Do not turn blank cells into inferred commitments.
- Treat OCR success as text availability, not guaranteed structural accuracy. Manually verify reconstructed complex tables and flag unresolved pages as needing a person to check.
- For pages with very little native text, use OCR and route suspected tables for verification. Do not label every low-text page a genuine scan.
- Do not retry blocked Vision transcription to evade the provider filter.

## Limitations

This is a five-page tool-selection experiment, not a full-corpus accuracy benchmark. No aggregate OCR accuracy or word-error rate is claimed. The Citizens Charter and other untested pages still require ingestion-time checks. Extraction fidelity does not establish that every railway provision remains in force. Source reuse permissions must be resolved before publishing extracted corpus content. No embeddings or retrieval evaluation were performed in this phase.
