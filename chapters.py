"""Detección de capítulos en PDFs sin marcadores.

Trabaja sobre los elementos extraídos: ("h", nivel, texto, pág), ("p", xhtml, pág), etc.
"""
import re

import richtext as rt

BARE_NUMBER = re.compile(r"^(\d{1,3}|[IVXL]{1,7})\.?$")
LABEL = r"(?:cap[ií]tulo|chapter|chapitre|kapitel|capitolo)"
BARE_LABEL = re.compile(rf"^{LABEL}\s+(\d{{1,3}}|[IVXL]{{1,7}}|\w+)\.?$", re.I)
FULL_LABEL = re.compile(rf"^{LABEL}\s+(\d{{1,3}}|[IVXL]{{1,7}})\b", re.I)
SPECIAL = re.compile(r"^(pr[óo]logo|ep[íi]logo|prefacio|introducci[óo]n|prologue|epilogue)$", re.I)


def _value(number):
    if number.isdigit():
        return int(number)
    values, total, prev = {"I": 1, "V": 5, "X": 10, "L": 50}, 0, 0
    for ch in reversed(number.upper()):
        v = values.get(ch)
        if v is None:
            return None
        total += -v if v < prev else v
        prev = max(prev, v)
    return total


def _text(item):
    if item[0] == "h":
        return item[2].strip()
    if item[0] == "p":
        return rt.plain(item[1]).strip()
    return ""


def _numbered(items):
    """Busca "7" + "Título", "Capítulo 7" + "Título" o "Capítulo 7: Título".

    Devuelve [(índice, cuántos elementos ocupa, número, título)].
    """
    found = []
    i = 0
    while i < len(items):
        text = _text(items[i])
        nxt = items[i + 1] if i + 1 < len(items) else None
        title_follows = nxt is not None and nxt[0] == "h" and not BARE_NUMBER.match(_text(nxt))
        number = BARE_NUMBER.match(text)
        label = BARE_LABEL.match(text)
        full = FULL_LABEL.match(text)
        # el título puede caer en la página siguiente a la del número
        if number and title_follows and nxt[-1] - items[i][-1] <= 1:
            found.append((i, 2, _value(number[1]), f"{number[1]}. {_text(nxt)}"))
            i += 2
            continue
        if label and title_follows:
            found.append((i, 2, _value(label[1]), f"{text.rstrip('.')}: {_text(nxt)}"))
            i += 2
            continue
        if full and items[i][0] == "h" and len(text) < 120:
            found.append((i, 1, _value(full[1]), text))
        elif label and items[i][0] == "h":
            found.append((i, 1, _value(label[1]), text))
        i += 1
    return found


def _is_sequence(found):
    numbers = [f[2] for f in found if f[2] is not None]
    if len(numbers) < 3:
        return False
    steps = sum(1 for a, b in zip(numbers, numbers[1:]) if b == a + 1)
    return steps >= 0.6 * (len(numbers) - 1)


def detect_chapters(items):
    """Devuelve (items, títulos_de_capítulo). Los capítulos quedan como títulos de nivel 1."""
    found = _numbered(items)
    if _is_sequence(found):
        starts = {i: (size, title) for i, size, _, title in found}
        out, titles, i = [], set(), 0
        while i < len(items):
            item = items[i]
            if i in starts:
                size, title = starts[i]
                out.append(("h", 1, title, item[-1]))
                titles.add(title)
                i += size
                continue
            if item[0] == "h" and SPECIAL.match(item[2].strip()):
                out.append(("h", 1, item[2], item[-1]))
                titles.add(item[2])
            elif item[0] == "h":
                # El resto de títulos no corta capítulo; los de la portada tampoco van al índice
                level = 3 if i < min(starts) else max(item[1], 2)
                out.append(("h", level, item[2], item[-1]))
            else:
                out.append(item)
            i += 1
        return out, titles

    # Sin numeración: usar como capítulo el nivel de título que se repite en varias páginas
    pages = {1: set(), 2: set(), 3: set()}
    for item in items:
        if item[0] == "h":
            pages[item[1]].add(item[-1])
    if len(pages[1]) < 3:
        level = next((l for l in (2, 3) if len(pages[l]) >= 3), None)
        if level:
            items = [("h", 1, i[2], i[-1]) if i[0] == "h" and i[1] <= level else i for i in items]
    return items, set()
