"""Conversión de PDF a EPUB 3 usando PyMuPDF. Sin dependencias extra para escribir el EPUB."""
import html
import os
import shutil
import re
import uuid
import zipfile
from collections import Counter
from datetime import datetime, timezone

import pymupdf as fitz  # PyMuPDF

import richtext as rt
from chapters import detect_chapters

CSS = """
body { font-family: serif; line-height: 1.5; margin: 5%; }
h1, h2, h3 { font-family: sans-serif; line-height: 1.2; }
h1 { font-size: 1.8em; margin: 1.5em 0 .8em; }
h2 { font-size: 1.4em; margin: 1.3em 0 .6em; }
h3 { font-size: 1.15em; margin: 1.1em 0 .5em; }
p { margin: 0 0 .8em; text-align: justify; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: .9em; }
td, th { border: 1px solid #888; padding: .3em .5em; vertical-align: top; text-align: left; }
th { font-weight: bold; }
ul, ol { margin: 0 0 .8em; padding-left: 1.5em; }
li { margin-bottom: .3em; }
img { max-width: 100%; height: auto; }
figure { margin: 1em 0; text-align: center; }
.page-img { margin: 0; padding: 0; text-align: center; }
.page-img img { max-height: 100%; }
"""

SENTENCE_END = tuple('.!?:;"”»)…]')
MATH_FONT = re.compile(r"cmmi|cmsy|cmex|cmmib|msam|msbm|mtmi|mtsy|mtextra|math|stix|euclid|symbol", re.I)
MATH_CHARS = set("∑∏∫√∂∇∞≤≥≠≈±×÷∈∉⊂⊆∪∩∀∃→⇒⇔≡∝∮∝⊕⊗")
LANG_MAP = {"spa": "es", "eng": "en", "fra": "fr", "deu": "de", "ita": "it", "por": "pt", "cat": "ca"}


def _find_tessdata():
    cands = [os.environ.get("TESSDATA_PREFIX"), "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata",
             "/usr/share/tesseract-ocr/5/tessdata", "/usr/share/tessdata"]
    return next((c for c in cands if c and os.path.isdir(c)), None)


TESSDATA = _find_tessdata()
OCR_OK = bool(shutil.which("tesseract") and TESSDATA)
XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
IMG_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif"}


def esc(s):
    return html.escape(s, quote=False)


def _norm(t):
    return re.sub(r"\d+", "#", t.strip().lower())


class Converter:
    def __init__(self, pdf_path, mode="auto", title=None, author=None, lang="spa+eng", progress=None):
        self.progress = progress or (lambda fraction, message: None)
        self.doc = fitz.open(pdf_path)
        if self.doc.needs_pass:
            raise ValueError("El PDF está protegido con contraseña.")
        meta = self.doc.metadata or {}
        self.title = (title or meta.get("title") or "").strip() or "Documento"
        self.author = (author or meta.get("author") or "").strip() or "Desconocido"
        self.ocr_lang = lang if re.fullmatch(r"[a-z_]{3,8}(\+[a-z_]{3,8})*", lang or "") else "spa+eng"
        self.lang = LANG_MAP.get(self.ocr_lang.split("+")[0], "es")
        self.ocr_mode = None  # None | "all" | "blank"
        self._ocr_pages = set()
        self._ocr_dicts = {}
        self.mode = mode
        self.images = {}  # nombre -> (bytes, media_type)
        self.notes = []
        self.stats = Counter()
        self.chapter_titles = set()  # capítulos detectados por numeración

    # ---------- extracción de texto ----------
    def _has_text(self):
        n = min(len(self.doc), 20)
        if n == 0:
            return False
        chars = sum(len(self.doc[i].get_text().strip()) for i in range(n))
        return chars / n > 80

    def _should_ocr(self, page):
        if self.ocr_mode == "all":
            return True
        return self.ocr_mode == "blank" and len(page.get_text().strip()) < 20 and bool(page.get_images())

    def _dict(self, pno):
        """Estructura de texto de la página; con OCR si procede (resultado en caché)."""
        if pno in self._ocr_dicts:
            return self._ocr_dicts[pno]
        page = self.doc[pno]
        if self._should_ocr(page):
            tp = page.get_textpage_ocr(language=self.ocr_lang, dpi=250, full=True, tessdata=TESSDATA)
            d = page.get_text("dict", textpage=tp)
            self._ocr_pages.add(pno)
            self._ocr_dicts[pno] = d
            return d
        return page.get_text("dict")

    def _analysis_share(self):
        """Parte de la barra de progreso que ocupa la primera pasada (la lenta si hay OCR)."""
        return 0.85 if self.ocr_mode == "all" else 0.2

    def _body_size(self):
        sizes = Counter()
        total = len(self.doc)
        for pno in range(total):
            ocr = self._should_ocr(self.doc[pno])
            step = "Reconociendo texto (OCR)" if ocr else "Analizando"
            self.progress(self._analysis_share() * pno / total, f"{step}: página {pno + 1} de {total}")
            for b in self._dict(pno)["blocks"]:
                for l in b.get("lines", []):
                    for s in l["spans"]:
                        sizes[round(s["size"], 1)] += len(s["text"].strip())
        return sizes.most_common(1)[0][0] if sizes else 11.0

    def _repeated_margins(self):
        """Textos que se repiten arriba/abajo en muchas páginas (cabeceras/pies)."""
        counts = Counter()
        for pno, page in enumerate(self.doc):
            h = page.rect.height
            seen = set()
            for b in self._dict(pno)["blocks"]:
                if b["type"] != 0:
                    continue
                if b["bbox"][3] < h * 0.09 or b["bbox"][1] > h * 0.91:
                    txt = " ".join("".join(sp["text"] for sp in l["spans"]) for l in b["lines"])
                    seen.add(_norm(re.sub(r"\s+", " ", txt)))
            counts.update(seen)
        limit = max(3, int(len(self.doc) * 0.3))
        return {t for t, c in counts.items() if c >= limit}

    def _save_image(self, data, ext, w, h):
        if w < 40 or h < 40:
            return None
        ext = ext.lower()
        if ext not in IMG_TYPES:
            try:
                pix = fitz.Pixmap(data)
                if pix.n - pix.alpha > 3:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                data, ext = pix.tobytes("png"), "png"
            except Exception:
                return None
        name = f"img{len(self.images) + 1:04d}.{'jpg' if ext == 'jpeg' else ext}"
        self.images[name] = (data, IMG_TYPES[ext])
        return name

    def _store(self, data, ext):
        name = f"img{len(self.images) + 1:04d}.{ext}"
        self.images[name] = (data, IMG_TYPES[ext])
        return name

    def _render(self, page, rect, pad=3):
        r = fitz.Rect(rect.x0 - pad, rect.y0 - pad, rect.x1 + pad, rect.y1 + pad) & page.rect
        if r.is_empty:
            return None
        return self._store(page.get_pixmap(clip=r, dpi=150).tobytes("png"), "png")

    @staticmethod
    def _inside(bb, region):
        area = bb.get_area()
        return area > 0 and (bb & region).get_area() > 0.5 * area

    @staticmethod
    def _table_html(rows):
        def cell(c, tag):
            return f"<{tag}>{esc(re.sub(chr(10) + '+', ' ', (c or '').strip()))}</{tag}>"
        out = ["<table>"]
        for i, row in enumerate(rows):
            out.append("<tr>" + "".join(cell(c, "th" if i == 0 else "td") for c in row) + "</tr>")
        out.append("</table>")
        return "".join(out)

    @staticmethod
    def _dedupe_lines(lines):
        """Tesseract a veces repite un fragmento de palabra solapado sobre la palabra completa."""
        def text(l):
            return "".join(sp["text"] for sp in l["spans"]).strip()
        out = []
        for l in lines:
            t, r = text(l), fitz.Rect(l["bbox"])
            if t and any(o is not l and text(o) != t and t in text(o) and
                         (r & fitz.Rect(o["bbox"])).get_area() > 0.7 * r.get_area() for o in lines):
                continue
            out.append(l)
        return out

    @staticmethod
    def _is_formula(b):
        """Bloque dominado por fuentes matemáticas u operadores matemáticos."""
        total = math_font = ops = 0
        for l in b["lines"]:
            for s in l["spans"]:
                t = s["text"].strip()
                n = len(t)
                total += n
                if MATH_FONT.search(s["font"]):
                    math_font += n
                ops += sum(1 for ch in t if ch in MATH_CHARS)
        if total == 0:
            return False
        return (math_font >= 2 and math_font / total > 0.3) or (ops >= 2 and ops / total > 0.15)

    @staticmethod
    def _order_band(els):
        """Ordena bloques estrechos: columna a columna si hay columnas, si no de arriba abajo."""
        by_y = sorted(els, key=lambda e: (e[0][1], e[0][0]))
        if len(els) < 4:
            return by_y
        groups = []
        for e in sorted(els, key=lambda e: e[0][0]):
            if groups and e[0][0] < groups[-1]["x1"] + 4:
                groups[-1]["x1"] = max(groups[-1]["x1"], e[0][2])
                groups[-1]["els"].append(e)
            else:
                groups.append({"x1": e[0][2], "els": [e]})
        if len(groups) >= 2 and all(len(g["els"]) >= 2 for g in groups):
            return [e for g in groups for e in sorted(g["els"], key=lambda e: e[0][1])]
        return by_y

    def _order_elements(self, elems, page_width):
        out, band = [], []
        for e in sorted(elems, key=lambda e: e[0][1]):
            if e[0][2] - e[0][0] > 0.62 * page_width:
                out += self._order_band(band)
                band = []
                out.append(e)
            else:
                band.append(e)
        return out + self._order_band(band)

    def _page_elements(self, page, pno, body, margins, font_headings):
        h = page.rect.height
        regions, elems = [], []
        blocks = self._dict(pno)["blocks"]
        ocr = pno in self._ocr_pages

        try:
            tables = [] if ocr else page.find_tables().tables
        except Exception:
            tables = []
        for t in tables:
            rows = t.extract()
            if len(rows) < 2 or len(rows[0]) < 2:
                continue
            rect = fitz.Rect(t.bbox)
            regions.append(rect)
            elems.append((tuple(rect), ("table", self._table_html(rows), pno)))
            self.stats["tables"] += 1

        try:
            clusters = [] if ocr else page.cluster_drawings(x_tolerance=12, y_tolerance=12)
        except Exception:
            clusters = []
        for r in clusters:
            if r.width < 60 or r.height < 40 or r.get_area() > 0.85 * page.rect.get_area():
                continue
            if any((r & reg).get_area() > 0.5 * r.get_area() for reg in regions):
                continue
            if len(page.get_text("text", clip=r).strip()) > 300:
                continue  # recuadro con mucho texto: se mantiene como texto
            name = self._render(page, r)
            if name:
                regions.append(r)
                elems.append((tuple(r), ("img", name, pno)))
                self.stats["figures"] += 1

        if not ocr:
            blocks = rt.link_blocks(page) or blocks
        for b in blocks:
            bb = fitz.Rect(b["bbox"])
            if any(self._inside(bb, reg) for reg in regions):
                continue
            if b["type"] == 1:
                name = self._save_image(b["image"], b.get("ext", "png"), b.get("width", 0), b.get("height", 0))
                if name:
                    elems.append((tuple(bb), ("img", name, pno)))
                continue
            lines = []
            max_size, bold_chars, total = 0, 0, 0
            for l in (self._dedupe_lines(b["lines"]) if ocr else b["lines"]):
                runs = rt.line_runs(l["spans"])
                if not rt.line_text(runs):
                    continue
                lines.append(runs)
                for sp in l["spans"]:
                    n = len(sp["text"].strip())
                    total += n
                    max_size = max(max_size, sp["size"])
                    if rt.span_style(sp)[0]:
                        bold_chars += n
            if not lines:
                continue
            markup = rt.join_lines(lines)
            text = rt.plain(markup)
            in_margin = bb.y1 < h * 0.09 or bb.y0 > h * 0.91
            if in_margin and (_norm(text) in margins or re.fullmatch(r"[\divxlc\s.\-–]+", text.lower())):
                continue

            ratio = max_size / body if body else 1
            is_bold = total and bold_chars / total > 0.8
            groups = rt.split_list(lines) if ratio < 1.18 else None
            # un único "1. Algo" en negrita es un título numerado, no una lista
            if groups and not (is_bold and len(groups) == 1 and groups[0][0] == "ol"):
                for kind, num, glines in groups:
                    content = rt.join_lines(glines)
                    if not content:
                        continue
                    item = ("p", content, pno) if kind == "p" else ("li", content, kind, num, pno)
                    elems.append((tuple(bb), item))
                    self.stats["list_items"] += kind != "p"
                continue

            if not ocr and self._is_formula(b):
                name = self._render(page, bb)
                if name:
                    elems.append((tuple(bb), ("img", name, pno)))
                    self.stats["formulas"] += 1
                    continue

            if font_headings and len(text) < 160 and (
                    ratio >= 1.18 or (is_bold and len(text) < 80 and ratio >= 1.0 and len(lines) <= 2)):
                level = (1 if ratio >= 1.6 else 2 if ratio >= 1.32 else 3) if ratio >= 1.18 else 3
                item = ("h", level, text, pno)
            else:
                item = ("p", markup, pno)
            elems.append((tuple(bb), item))
        return [e[1] for e in self._order_elements(elems, page.rect.width)]

    def _toc_entries(self):
        try:
            toc = self.doc.get_toc(simple=True)
        except Exception:
            return []
        out = [(min(max(l, 1), 3), t.strip(), p - 1) for l, t, p in toc
               if t.strip() and 1 <= p <= len(self.doc)]
        return out if len(out) >= 2 else []

    @staticmethod
    def _apply_toc(items, entries):
        """Convierte en títulos los textos que coinciden con los marcadores del PDF (o los inserta)."""
        clean = lambda s: re.sub(r"[\W_]+", " ", s.lower()).strip()
        page_p = {}
        for i, it in enumerate(items):
            if it[0] == "p":
                page_p.setdefault(it[-1], []).append(i)
        replace, before = {}, {}
        for lvl, title, pg in entries:
            nt, match = clean(title), None
            for i in page_p.get(pg, [])[:8]:
                nx = clean(rt.plain(items[i][1]))
                if i not in replace and nx and (nx == nt or (nt in nx and len(nx) <= len(nt) + 12)):
                    match = i
                    break
            if match is not None:
                replace[match] = ("h", lvl, rt.plain(items[match][1]), pg)
            else:
                pos = next((i for i, it in enumerate(items) if it[-1] >= pg), len(items))
                before.setdefault(pos, []).append(("h", lvl, title, pg))
        out = []
        for i, it in enumerate(items):
            out += before.get(i, [])
            out.append(replace.get(i, it))
        out += before.get(len(items), [])
        return out

    def _extract_items(self):
        body = self._body_size()
        margins = self._repeated_margins()
        entries = self._toc_entries()
        if entries:
            self.notes.append(f"Índice construido a partir de los {len(entries)} marcadores del PDF.")
        items = []  # ("h", nivel, texto, pág) | ("p", texto, pág) | ("img", nombre, pág) | ("table", html, pág)
        base, total = self._analysis_share(), len(self.doc)
        for pno, page in enumerate(self.doc):
            self.progress(base + (0.95 - base) * pno / total, f"Extrayendo contenido: página {pno + 1} de {total}")
            items += self._page_elements(page, pno, body, margins, font_headings=not entries)
        if entries:
            items = self._apply_toc(items, entries)
        else:
            items, self.chapter_titles = detect_chapters(items)
            if self.chapter_titles:
                self.notes.append(f"Detectados {len(self.chapter_titles)} capítulos.")
        s = self.stats
        if s["tables"] or s["figures"] or s["formulas"]:
            self.notes.append(f"Detectado: {s['tables']} tablas, {s['figures']} gráficos/diagramas y "
                              f"{s['formulas']} fórmulas (estos dos últimos como imagen).")
        return self._merge_paragraphs(items)

    @staticmethod
    def _merge_paragraphs(items):
        """Une párrafos cortados por salto de página o de columna."""
        out = []
        for it in items:
            if (it[0] == "p" and out and out[-1][0] == "p"
                    and not rt.plain(out[-1][1]).endswith(SENTENCE_END) and rt.plain(it[1])[:1].islower()):
                prev = out[-1]
                out[-1] = ("p", prev[1] + " " + it[1], prev[2])
            else:
                out.append(it)
        return out

    # ---------- construcción de capítulos ----------
    def _chapters_from_items(self, items):
        heads1 = sum(1 for i in items if i[0] == "h" and i[1] == 1)
        split_level = 1 if heads1 >= 2 else 2 if sum(1 for i in items if i[0] == "h" and i[1] <= 2) >= 2 else 0
        chapters = []  # {"title", "html", "subs": [(id, title)]}
        cur = None

        def new(title):
            nonlocal cur
            cur = {"title": title, "html": [], "subs": []}
            chapters.append(cur)

        if not split_level:
            new(self.title)
        for it in items:
            if it[0] == "h":
                _, lvl, text, _p = it
                if split_level and lvl <= split_level:
                    # título que sigue a otro título del mismo nivel y sin contenido: se agrega
                    if (cur and text not in self.chapter_titles
                            and not any(x.startswith(("<p", "<figure", "<table", "<ul", "<ol")) for x in cur["html"])):
                        cur["html"].append(f"<h{lvl}>{esc(text)}</h{lvl}>")
                        continue
                    new(text)
                    cur["html"].append(f"<h1>{esc(text)}</h1>")
                else:
                    if cur is None:
                        new(self.title)
                    sid = f"s{len(cur['subs']) + 1}"
                    cur["html"].append(f'<h{lvl} id="{sid}">{esc(text)}</h{lvl}>')
                    if lvl == 2:
                        cur["subs"].append((sid, text))
            else:
                if cur is None:
                    new("Inicio")
                if it[0] == "p":
                    cur["html"].append(f"<p>{it[1]}</p>")
                elif it[0] == "li":
                    _, content, kind, num, _p = it
                    last = cur["html"][-1] if cur["html"] else ""
                    if last.startswith(f"<{kind}") and last.endswith(f"</{kind}>"):
                        cur["html"][-1] = f"{last[:-5]}<li>{content}</li></{kind}>"
                    else:
                        start = f' start="{num}"' if kind == "ol" and num != 1 else ""
                        cur["html"].append(f"<{kind}{start}><li>{content}</li></{kind}>")
                elif it[0] == "table":
                    cur["html"].append(it[1])
                else:
                    cur["html"].append(f'<figure><img src="images/{it[1]}" alt=""/></figure>')

        # Si no hay estructura, dividir por bloques de ~10 páginas ya no es posible aquí: dividir por tamaño
        if len(chapters) == 1 and len(chapters[0]["html"]) > 400:
            big = chapters[0]["html"]
            chapters = []
            for i in range(0, len(big), 200):
                chapters.append({"title": f"Parte {i // 200 + 1}", "html": big[i:i + 200], "subs": []})
        return chapters

    def _chapters_from_page_images(self):
        chapters = []
        for pno, page in enumerate(self.doc):
            self.progress(0.95 * pno / len(self.doc), f"Generando imágenes: página {pno + 1} de {len(self.doc)}")
            pix = page.get_pixmap(dpi=130)
            name = f"page{pno + 1:04d}.jpg"
            self.images[name] = (pix.tobytes("jpg", jpg_quality=80), "image/jpeg")
            chapters.append({
                "title": f"Página {pno + 1}",
                "html": [f'<div class="page-img"><img src="images/{name}" alt="Página {pno + 1}"/></div>'],
                "subs": [],
            })
        return chapters

    def _cover(self):
        try:
            pix = self.doc[0].get_pixmap(dpi=100)
            self.images["cover.jpg"] = (pix.tobytes("jpg", jpg_quality=85), "image/jpeg")
            return True
        except Exception:
            return False

    # ---------- API ----------
    def convert(self, out_path):
        if len(self.doc) == 0:
            raise ValueError("El PDF no tiene páginas.")
        mode = self.mode
        if mode == "auto":
            if self._has_text():
                mode = "text"
                self.ocr_mode = "blank" if OCR_OK else None
            elif OCR_OK:
                mode, self.ocr_mode = "text", "all"
                self.notes.append("El PDF parece escaneado (sin texto): se aplicó OCR.")
            else:
                mode = "images"
                self.notes.append("El PDF parece escaneado (sin texto) y Tesseract no está instalado: "
                                  "se generó un EPUB con las páginas como imágenes.")
        elif mode == "ocr":
            if not OCR_OK:
                raise ValueError("OCR no disponible: instala Tesseract (brew install tesseract tesseract-lang).")
            mode, self.ocr_mode = "text", "all"
        if mode == "images":
            chapters = self._chapters_from_page_images()
        else:
            chapters = self._chapters_from_items(self._extract_items())
        if not chapters:
            raise ValueError("No se pudo extraer contenido del PDF.")
        if self._ocr_pages:
            self.notes.append(f"OCR aplicado a {len(self._ocr_pages)} páginas (idioma: {self.ocr_lang}). "
                              "Puede contener errores de reconocimiento.")
        self.progress(0.96, "Generando el EPUB")
        has_cover = self._cover()
        self._write_epub(out_path, chapters, has_cover)
        return {"pages": len(self.doc), "chapters": len(chapters), "images": len(self.images), "mode": mode, "ocr_pages": len(self._ocr_pages),
                "notes": self.notes}

    def _write_epub(self, path, chapters, has_cover):
        uid = f"urn:uuid:{uuid.uuid4()}"
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        xml_head = '<?xml version="1.0" encoding="utf-8"?>\n'

        def page(title, body):
            return (xml_head + '<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
                    f'xmlns:epub="http://www.idpf.org/2007/ops" lang="{self.lang}" xml:lang="{self.lang}">'
                    f'<head><meta charset="utf-8"/><title>{esc(title)}</title>'
                    '<link rel="stylesheet" type="text/css" href="style.css"/></head>'
                    f"<body>{body}</body></html>")

        manifest, spine, nav_items = [], [], []
        files = {}
        for i, ch in enumerate(chapters, 1):
            fn = f"ch{i:04d}.xhtml"
            files[fn] = page(ch["title"], "\n".join(ch["html"]))
            manifest.append(f'<item id="c{i}" href="{fn}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            subs = ""
            if ch["subs"]:
                subs = "<ol>" + "".join(f'<li><a href="{fn}#{sid}">{esc(t)}</a></li>' for sid, t in ch["subs"]) + "</ol>"
            nav_items.append(f'<li><a href="{fn}">{esc(ch["title"])}</a>{subs}</li>')

        nav = (xml_head + '<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
               f'xmlns:epub="http://www.idpf.org/2007/ops" lang="{self.lang}"><head><meta charset="utf-8"/>'
               '<title>Índice</title></head><body><nav epub:type="toc" id="toc"><h1>Índice</h1><ol>'
               + "".join(nav_items) + "</ol></nav></body></html>")

        for name, (_, mt) in self.images.items():
            props = ' properties="cover-image"' if name == "cover.jpg" else ""
            manifest.append(f'<item id="{name.replace(".", "_")}" href="images/{name}" media-type="{mt}"{props}/>')

        opf = (xml_head + '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               f'<dc:identifier id="bookid">{uid}</dc:identifier><dc:title>{esc(self.title)}</dc:title>'
               f'<dc:creator>{esc(self.author)}</dc:creator><dc:language>{self.lang}</dc:language>'
               f'<meta property="dcterms:modified">{now}</meta>'
               + ('<meta name="cover" content="cover_jpg"/>' if has_cover else "")
               + '</metadata><manifest>'
               '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
               '<item id="css" href="style.css" media-type="text/css"/>'
               + "".join(manifest) + '</manifest><spine>' + "".join(spine) + '</spine></package>')

        container = (xml_head + '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                     '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                     '</rootfiles></container>')

        files = {fn: XML_INVALID.sub("", c) for fn, c in files.items()}
        nav, opf = XML_INVALID.sub("", nav), XML_INVALID.sub("", opf)

        with zipfile.ZipFile(path, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", container, zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/nav.xhtml", nav, zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/style.css", CSS, zipfile.ZIP_DEFLATED)
            for fn, content in files.items():
                z.writestr(f"OEBPS/{fn}", content, zipfile.ZIP_DEFLATED)
            for name, (data, _) in self.images.items():
                z.writestr(f"OEBPS/images/{name}", data, zipfile.ZIP_STORED)


def convert_pdf(pdf_path, epub_path, mode="auto", title=None, author=None, lang="spa+eng", progress=None):
    return Converter(pdf_path, mode, title, author, lang, progress).convert(epub_path)
