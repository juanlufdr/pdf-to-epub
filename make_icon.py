"""Genera el icono de la app (PNG de 1024 px)."""
import sys

import pymupdf

doc = pymupdf.open()
page = doc.new_page(width=1024, height=1024)


def box(rect, color, radius):
    page.draw_rect(pymupdf.Rect(rect), color=None, fill=color, radius=radius)


box((80, 80, 944, 944), (0.18, 0.36, 0.31), 0.22)
box((270, 200, 754, 824), (0.97, 0.96, 0.93), 0.06)
for y in (300, 370, 440):
    box((345, y, 679, y + 26), (0.62, 0.68, 0.65), 0.5)
page.insert_textbox(pymupdf.Rect(270, 540, 754, 720), "EPUB", fontsize=140, fontname="hebo",
                    color=(0.18, 0.36, 0.31), align=1)
page.get_pixmap(alpha=True).save(sys.argv[1])
