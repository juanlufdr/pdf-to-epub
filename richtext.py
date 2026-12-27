"""Formato de texto: negritas, cursivas, superíndices, enlaces y listas.

Una "línea" es una lista de tramos (texto, estilo), con estilo = (negrita, cursiva, superíndice, url).
"""
import html
import re

import pymupdf as fitz

PLAIN = (False, False, False, None)
BULLET = re.compile(r"^\s*[•‣◦▪▫●○■□➤►✓·]\s*")
NUMBER = re.compile(r"^\s*(\d{1,2})[.)](\s+|$)")
SAFE_URL = re.compile(r"^(https?://|mailto:)", re.I)
LIGATURES = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"})


def span_style(span):
    font = span["font"].lower()
    flags = span["flags"]
    bold = bool(flags & 16) or any(w in font for w in ("bold", "black", "heavy"))
    italic = bool(flags & 2) or "italic" in font or "oblique" in font
    return (bold, italic, bool(flags & 1), span.get("href"))


def line_runs(spans):
    return [(s["text"], span_style(s)) for s in spans]


def line_text(runs):
    return "".join(t for t, _ in runs).strip()


def link_blocks(page):
    """Bloques de la página con los spans partidos según los enlaces web que los cubren.

    Devuelve None si la página no tiene enlaces.
    """
    links = [(fitz.Rect(l["from"]), l["uri"]) for l in page.get_links()
             if l.get("uri") and SAFE_URL.match(l["uri"])]
    if not links:
        return None

    def href_of(bbox):
        x, y = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
        return next((u for r, u in links if r.x0 <= x <= r.x1 and r.y0 <= y <= r.y1), None)

    blocks = page.get_text("rawdict")["blocks"]
    for b in blocks:
        for line in b.get("lines", []):
            spans = []
            for s in line["spans"]:
                parts = []
                for ch in s["chars"]:
                    href = href_of(ch["bbox"])
                    if parts and parts[-1][1] == href:
                        parts[-1][0] += ch["c"]
                    else:
                        parts.append([ch["c"], href])
                base = {k: v for k, v in s.items() if k != "chars"}
                spans += [dict(base, text=t, href=u) for t, u in parts]
            line["spans"] = spans
    return blocks


def join_lines(lines):
    """Une las líneas de un párrafo (quitando guiones de corte) y devuelve XHTML."""
    runs = []
    for line in lines:
        line = [r for r in line if r[0]]
        if not line:
            continue
        if runs:
            prev_text, prev_style = runs[-1]
            prev_text = prev_text.rstrip()
            first = line_text(line)
            if prev_text.endswith("-") and first[:1].islower():
                runs[-1] = (prev_text[:-1], prev_style)
            else:
                runs.append((" ", prev_style if prev_style == line[0][1] else PLAIN))
        runs += line
    return render(runs)


def render(runs):
    merged = []
    for text, style in runs:
        text = re.sub(r"\s+", " ", text.translate(LIGATURES))
        if merged and (merged[-1][1] == style or not text.strip()):
            merged[-1][0] += text
        else:
            merged.append([text, style])
    out = []
    for text, (bold, italic, sup, href) in merged:
        core = text.strip()
        if not core:
            out.append(text)
            continue
        piece = html.escape(core, quote=False)
        if sup:
            piece = f"<sup>{piece}</sup>"
        if italic:
            piece = f"<em>{piece}</em>"
        if bold:
            piece = f"<strong>{piece}</strong>"
        if href:
            piece = f'<a href="{html.escape(href)}">{piece}</a>'
        lead = " " if text[0] == " " else ""
        trail = " " if text[-1] == " " else ""
        out.append(lead + piece + trail)
    return re.sub(r" {2,}", " ", "".join(out)).strip()


def plain(markup):
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def _drop_prefix(runs, n):
    out = []
    for text, style in runs:
        cut = min(n, len(text))
        n -= cut
        if text[cut:]:
            out.append((text[cut:], style))
    return out


def split_list(lines):
    """Divide un bloque en elementos de lista.

    Devuelve [(tipo, número, líneas)] con tipo "ul", "ol" o "p", o None si el bloque no es una lista.
    """
    first = line_text(lines[0])
    if not (NUMBER.match(first) or any(BULLET.match(line_text(l)) for l in lines)):
        return None
    groups = []
    for i, line in enumerate(lines):
        raw = "".join(t for t, _ in line)
        bullet, number = BULLET.match(raw), NUMBER.match(raw)
        # Un número solo abre elemento si inicia el bloque o continúa la numeración
        follows = number and groups and groups[-1][0] == "ol" and int(number[1]) == groups[-1][1] + 1
        if bullet:
            groups.append(["ul", None, [_drop_prefix(line, bullet.end())]])
        elif number and (i == 0 or follows):
            groups.append(["ol", int(number[1]), [_drop_prefix(line, number.end())]])
        elif groups:
            groups[-1][2].append(line)
        else:
            groups.append(["p", None, [line]])
    return groups
