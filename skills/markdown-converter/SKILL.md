---
name: markdown-converter
description: "YY's personal Markdown converter for PDF, Office, HTML, data, OCR, audio, ZIP, and YouTube. For DOCX, always export embedded images, preserve their exact document order, and generate working relative image links instead of Base64 placeholders."
---

# YY Markdown Converter

Convert files with MarkItDown. Use the bundled DOCX workflow whenever the input is `.docx`; raw MarkItDown leaves unreadable `data:image/...` placeholders.

## DOCX: image-safe conversion

1. Resolve `<skill-dir>` as the directory containing this `SKILL.md`; do not assume the current working directory.
2. Require Python 3.10+ and `uvx`. On Windows, use `python`, not `python3`. If `uvx` is missing, run `python -m pip install uv`.
3. Run:

```powershell
python "<skill-dir>\scripts\docx_to_markdown.py" "input.docx" -o "output.md"
```

Use `--force` only when replacing the output is intended. Optionally pass `--assets-dir <directory>`; relative asset paths are resolved from the output Markdown's directory.

The script must complete these steps as one workflow:

- Read `word/document.xml` and its relationships to map image occurrences in original document order.
- Run MarkItDown for headings, paragraphs, lists, links, and tables.
- Export unique embedded images as `image-001.png`, `image-002.png`, etc.; repeated references reuse the same asset.
- Replace each Base64 placeholder with a relative link to `<output-stem>.assets/<image-name>`.
- Abort without overwriting the Markdown if image counts or syntax do not match. Never guess image order or silently drop images.

After conversion, confirm that the Markdown exists, contains no `data:image/`, and references only existing exported files. Keep the `.md` file and its assets directory together when moving, sharing, or archiving them. Do not rename only the assets directory.

The script supports embedded PNG, JPEG, GIF, BMP, WebP, and SVG. It rejects externally linked images and formats that Markdown viewers generally cannot render; convert those images to PNG or JPEG first. It maps images in the main document body, including tables, but does not invent mappings for unsupported layouts.

## Other formats

Use MarkItDown directly for non-DOCX inputs:

```bash
# Convert to a file
uvx --from "markitdown[all]" markitdown input.pdf -o output.md

# Convert Excel, HTML, CSV, JSON, XML, images, audio, EPub, ZIP, or YouTube
uvx --from "markitdown[all]" markitdown input.xlsx -o output.md

# Read from stdin with a file-type hint
uvx --from "markitdown[all]" markitdown -x .pdf -o output.md < input.pdf
```

Useful options:

```text
-o OUTPUT      # Output file
-x EXTENSION   # Hint file extension for stdin
-m MIME_TYPE   # Hint MIME type
-c CHARSET     # Hint charset, such as UTF-8
-d             # Use Azure Document Intelligence
-e ENDPOINT    # Document Intelligence endpoint
```

Use Azure Document Intelligence only when requested or needed for a complex PDF and the user supplies the endpoint. Do not enable third-party plugins unless requested. First run caches dependencies; later runs are faster.
