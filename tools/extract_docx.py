# 文件职责：读取 DOCX 内的段落文本，用于查阅开发交接资料。
"""Dump a DOCX to plain text, preserving paragraph order and tables."""
import sys
from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph


def iter_blocks(parent):
    from docx.oxml.ns import qn
    body = parent.element.body
    for child in body.iterchildren():
        if child.tag == qn('w:p'):
            yield Paragraph(child, parent)
        elif child.tag == qn('w:tbl'):
            yield Table(child, parent)


def cell_text(cell):
    return " / ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())


def main(path):
    doc = Document(path)
    out = []
    for block in iter_blocks(doc):
        if isinstance(block, Paragraph):
            t = block.text.rstrip()
            style = block.style.name if block.style is not None else ""
            if t:
                out.append(f"[{style}] {t}" if style.startswith("Heading") or style == "Title" else t)
        else:
            out.append("<<TABLE>>")
            for row in block.rows:
                cells = []
                seen = set()
                for c in row.cells:
                    if id(c._tc) in seen:
                        continue
                    seen.add(id(c._tc))
                    cells.append(cell_text(c))
                out.append(" | ".join(cells))
            out.append("<<END TABLE>>")
    text = "\n".join(out)
    out_path = sys.argv[2] if len(sys.argv) > 2 else None
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        sys.stdout.buffer.write(text.encode("utf-8"))


if __name__ == "__main__":
    main(sys.argv[1])
