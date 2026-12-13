"""Typeset local Markdown as A4 pages with Japanese font fallback."""
from io import BytesIO

from markdown_it import MarkdownIt
import pymupdf

CSS = """
body { font-family: serif; font-size: 11.5pt; line-height: 1.6; color: #172434; }
h1, h2, h3 { color: #153853; page-break-after: avoid; }
h1 { font-size: 19pt; border-bottom: 1pt solid #153853; padding-bottom: 6pt; }
h2 { font-size: 14pt; margin-top: 16pt; }
h3 { font-size: 12pt; }
table { width: 100%; border-collapse: collapse; }
th, td { border: 0.6pt solid #748598; padding: 5pt; }
th { background-color: #edf3f6; }
li, tr { page-break-inside: avoid; }
"""


def markdown_pdf(markdown):
    if not markdown.strip():
        raise ValueError("原稿が空です。")
    parser = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable("table")
    parser.disable(["image", "link", "autolink"])
    story = pymupdf.Story(html='<div lang="ja">' + parser.render(markdown) + '</div>', user_css=CSS)
    page = pymupdf.paper_rect("a4")
    area = page + (50, 48, -50, -56)
    buffer = BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    try:
        for _ in range(150):
            device = writer.begin_page(page)
            more, _ = story.place(area)
            story.draw(device)
            writer.end_page()
            if not more:
                break
        else:
            raise ValueError("150ページを超えました。長い表や段落を分割してください。")
    finally:
        writer.close()
    with pymupdf.open(stream=buffer.getvalue(), filetype="pdf") as pdf:
        for num, sheet in enumerate(pdf, 1):
            sheet.insert_text((page.width / 2 - 10, page.height - 28), f"{num} / {len(pdf)}", fontsize=9)
        return pdf.tobytes(garbage=4, deflate=True)
