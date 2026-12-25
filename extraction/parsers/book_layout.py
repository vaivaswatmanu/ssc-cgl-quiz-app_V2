"""Reading order and original pixels for upright, equal-width book columns."""
import hashlib
from bisect import bisect_right
from itertools import groupby

import pymupdf as pdf

from extraction.inspect_pdf import box
from .shift_parser import PageRenderer, extent


def words(page):
    """Keep baseline and superscript information lost by plain word extraction."""
    data = page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)
    for block in data["blocks"]:
        for line in block.get("lines", []):
            if line["dir"] != (1.0, 0.0):
                continue
            for span in line["spans"]:
                for space, chars in groupby(span["chars"], lambda c: c["c"].isspace()):
                    if not space:
                        part = list(chars)
                        text = "".join(c["c"] for c in part).replace("\u200b", "")
                        if not text:
                            continue
                        yield {"text": text, "size": round(span["size"], 2),
                               "bbox": box(extent(part)), "baseline": round(span["origin"][1], 2),
                               "visual": bool(span["flags"] & pdf.TEXT_FONT_SUPERSCRIPT)}


def rows(page, columns, margins, *, dividers=None, ignored_paths=()):
    """Read each column top to bottom, regardless of the PDF object order."""
    top, footer = margins
    bottom = page.rect.height - footer
    if dividers is None:
        dividers = [page.rect.width*i/columns for i in range(1, columns)]
    edges = [*dividers, page.rect.width]
    if page.rotation or not 0 <= top < bottom <= page.rect.height:
        raise ValueError(f"Unsupported page geometry on page {page.number+1}")
    content = [[] for _ in range(columns)]

    def place(item):
        x, y, right, end = item["bbox"]
        if end <= top or y >= bottom:
            return
        column = bisect_right(dividers, x)
        if (x < 0 or right > edges[column]
                or y < top or end > bottom):
            raise ValueError(f"Content crosses a column or margin on page {page.number+1}")
        item.update(source_page=page.number+1, column=column+1)
        content[column].append(item)

    for word in words(page):
        place(word)
    if not any(content):
        raise ValueError(f"No usable text layer on page {page.number+1}")
    for seqno, (kind, bounds) in enumerate(page.get_bboxlog()):
        if kind not in {"fill-image", "stroke-path", "fill-path"}:
            continue
        rect = pdf.Rect(bounds)
        if rect.is_empty:
            continue
        if seqno in ignored_paths:
            continue
        # Ignore long vertical column separators, never clip a figure at the gutter.
        if (rect.width <= 4 and rect.height >= (bottom-top)*.6
                and any(rect.x0-1 <= divider <= rect.x1+1 for divider in dividers)):
            continue
        place({"kind": kind, "bbox": box(bounds)})

    for items in content:
        lines = []
        for word in sorted((i for i in items if "text" in i), key=lambda w: w["baseline"]):
            if not lines or word["baseline"] - lines[-1][0]["baseline"] > 2:
                lines.append([])
            lines[-1].append(word)
        for line in lines:
            line.sort(key=lambda w: w["bbox"][0])
        # Use the visual centre for row placement of small figures beside labels.
        lines.extend([item] for item in items if "kind" in item)
        yield from sorted(lines, key=lambda line: (line[0]["baseline"]-5 if "text" in line[0]
                                                  else (line[0]["bbox"][1]+line[0]["bbox"][3])/2))


def render_field(doc, items, number, directory, images):
    """Buffer crops in memory until the whole occurrence passes reservation checks."""
    text = " ".join(i["text"] for i in items if "text" in i) or None
    if not any("kind" in i or i.get("visual") for i in items):
        return text, []
    words = [i for i in items if "text" in i]
    drawings = [i for i in items if "kind" in i]
    separate = (not number and words and drawings and not any(i["visual"] for i in words)
                and len({(i["source_page"], i["column"]) for i in items}) == 1
                and extent(words).y1 < extent(drawings).y0)
    if separate:
        items = drawings
    assets = []
    for index, (_, group) in enumerate(groupby(items, lambda i: (i["source_page"], i["column"])), 1):
        parts = list(group)
        page = doc[parts[0]["source_page"]-1]
        rect = (extent(parts) + (-1, -1, 1, 1)) & page.rect
        png = PageRenderer(page).png(rect)
        label = f"option_{number}" if number else "question"
        path = f"assets/{directory}/{label}_{index}.png"
        images[path] = png
        assets.append({"file_path": path, "bbox": box(rect), "source_page": page.number+1,
                       "asset_type": "option" if number else "diagram" if separate else "question",
                       "option_number": number,
                       "sha256": hashlib.sha256(png).hexdigest()})
    return text if separate else None, assets
