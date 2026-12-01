"""
Contenido de los documentos redactados en el sistema.

El HTML del editor se convierte en una lista de bloques con un conjunto cerrado
de etiquetas. De esos bloques salen tanto el HTML que se guarda como el PDF, así
que nada fuera de esa lista (scripts, imágenes, enlaces, estilos) llega a ninguno.
Los saltos de línea, renglones vacíos y espacios seguidos se conservan como se ven
en el editor.
"""
import re
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

# Variables disponibles en el contenido: {{nombre}}
VARIABLES: Dict[str, str] = {
    "paciente": "Nombre completo del paciente",
    "tipo_documento": "Tipo de documento del paciente",
    "documento": "Número de documento del paciente",
    "fecha_nacimiento": "Fecha de nacimiento",
    "edad": "Edad del paciente",
    "orden": "Número de la orden",
    "estudios": "Estudios de la orden que exigen el documento",
    "medico": "Médico de la orden",
    "empresa": "Empresa de la orden",
    "fecha": "Fecha actual",
}

# Tipos de letra del editor. El PDF usa su equivalente (pdf_builder.py)
FONTS = ("Arial", "Times New Roman", "Courier New", "Verdana")
_FONTS_BY_NAME = {name.lower(): name for name in FONTS}
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;]+)", re.I)

_VARIABLE_RE = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
# Campos que se diligencian al firmar: [[Nombre]], o [[Nombre*]] si es obligatorio
MAX_FIELD_NAME = 80
_FIELD_RE = re.compile(r"\[\[([^\[\]{}<>]+)\]\]")
_TOKEN_RE = re.compile(f"{_VARIABLE_RE.pattern}|{_FIELD_RE.pattern}")
_BLANK_FIELD = "_" * 30

_BLOCK_TAGS = {"p", "div", "h1", "h2", "h3", "blockquote", "li"}
_LIST_TAGS = {"ul", "ol"}
_INLINE_TAGS = {"b": "b", "strong": "b", "i": "i", "em": "i", "u": "u"}
_FONT_TAGS = {"font", "span"}
_SKIP_TAGS = {"script", "style", "head", "title", "template", "iframe", "object", "svg"}
_ALIGNMENTS = {"left", "center", "right", "justify"}
# El editor escribe los espacios seguidos con espacios de no separación (xa0)
_PLAIN_SPACES_RE = re.compile(r"[^\S\xa0]+")
_SPACES_RE = re.compile(r"[ \xa0]+")
_ALIGN_RE = re.compile(r"text-align\s*:\s*(left|center|right|justify)", re.I)


@dataclass
class Block:
    kind: str                # p, h1, h2, h3, ul, ol
    align: Optional[str]
    markup: str              # texto escapado con <b>, <i>, <u> y <br/>; vacío = renglón en blanco
    list_id: int = 0         # agrupa los elementos de una misma lista


def _font_name(attrs: Dict[str, str]) -> Optional[str]:
    family = attrs.get("face", "")
    if not family:
        found = _FONT_FAMILY_RE.search(attrs.get("style", ""))
        family = found.group(1) if found else ""
    return _FONTS_BY_NAME.get(family.split(",")[0].strip(" \"'").lower())


class _BlockParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[Block] = []
        self._containers: List[tuple] = []   # (etiqueta, alineación)
        self._lists: List[tuple] = []        # (etiqueta, id)
        self._list_count = 0
        self._inline: List[Tuple[str, str, str]] = []   # (etiqueta, apertura, cierre)
        self._parts: List[str] = []
        self._has_text = False
        self._breaks = 0    # saltos aún sin escribir: el último de un bloque no agrega renglón
        self._indent = ""   # espacios al inicio del renglón actual
        self._skip = 0

    # ── Estado actual ──
    def _align(self) -> Optional[str]:
        return self._containers[-1][1] if self._containers else None

    def _kind(self) -> tuple:
        for tag, _ in reversed(self._containers):
            if tag == "li":
                return self._lists[-1] if self._lists else ("ul", 0)
            if tag in ("h1", "h2", "h3"):
                return tag, 0
        return "p", 0

    def _add_blank_lines(self, count: int) -> None:
        if not self._lists:   # dentro de una lista cortarían la numeración
            kind, _ = self._kind()
            self.blocks.extend(Block(kind, self._align(), "") for _ in range(count))

    def _flush(self) -> None:
        blank_lines = self._breaks - int(self._has_text) + int(bool(self._indent))
        if self._has_text:
            markup = "".join(self._parts) + "".join(close for _, _, close in reversed(self._inline))
            kind, list_id = self._kind()
            self.blocks.append(Block(kind, self._align(), markup.lstrip(" ").rstrip(), list_id))
        self._add_blank_lines(blank_lines)
        # El formato abierto continúa en el siguiente bloque
        self._parts = [start for _, start, _ in self._inline]
        self._has_text = False
        self._breaks, self._indent = 0, ""

    # ── Eventos ──
    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            self._flush()
            data = {k: v or "" for k, v in attrs}
            align = data.get("align", "").lower()
            if align not in _ALIGNMENTS:
                found = _ALIGN_RE.search(data.get("style", ""))
                align = found.group(1).lower() if found else self._align()
            self._containers.append((tag, align))
        elif tag in _LIST_TAGS:
            self._flush()
            self._list_count += 1
            self._lists.append((tag, self._list_count))
        elif tag == "br":
            self._breaks += 1
            self._indent = ""
        elif tag in _INLINE_TAGS:
            inline = _INLINE_TAGS[tag]
            self._open_inline((inline, f"<{inline}>", f"</{inline}>"))
        elif tag in _FONT_TAGS:
            # Con un tipo de letra no disponible se conserva el que ya tenía el texto
            font = _font_name({k: v or "" for k, v in attrs})
            self._open_inline((tag, f'<font face="{font}">', "</font>") if font else (tag, "", ""))

    def _open_inline(self, item: Tuple[str, str, str]) -> None:
        self._inline.append(item)
        self._parts.append(item[1])

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in _BLOCK_TAGS:
            if any(t == tag for t, _ in self._containers):
                self._flush()
                while self._containers.pop()[0] != tag:
                    pass
        elif tag in _LIST_TAGS:
            self._flush()
            if self._lists:
                self._lists.pop()
        elif any(name == _INLINE_TAGS.get(tag, tag) for name, _, _ in self._inline):
            # Cierra en orden para que las etiquetas queden siempre balanceadas
            inline = _INLINE_TAGS.get(tag, tag)
            reopened = []
            while True:
                last = self._inline.pop()
                self._parts.append(last[2])
                if last[0] == inline:
                    break
                reopened.append(last)
            for item in reversed(reopened):
                self._open_inline(item)

    def handle_data(self, data):
        if self._skip:
            return
        text = _PLAIN_SPACES_RE.sub(" ", data)
        indent = ""
        if not self._has_text or self._breaks:   # inicio de un renglón
            line = (self._indent + text).lstrip(" ")
            text = line.lstrip(" \xa0")
            indent = "\xa0" * (len(line) - len(text))
            if not text:
                self._indent = indent
                return
            if self._has_text:
                self._parts.append("<br/>" * self._breaks)
            else:
                self._add_blank_lines(self._breaks)
            self._has_text = True
            self._breaks, self._indent = 0, ""
        # El último espacio de cada grupo es normal, para que el renglón pueda partirse ahí
        text = _SPACES_RE.sub(lambda m: "\xa0" * (len(m.group()) - 1) + " ", text)
        self._parts.append(indent + escape(text, quote=False))

    def result(self) -> List[Block]:
        self.close()
        self._flush()
        return self.blocks


def parse_blocks(html: str) -> List[Block]:
    parser = _BlockParser()
    parser.feed(html or "")
    return parser.result()


def sanitize_html(html: str) -> str:
    """HTML limpio y equivalente, listo para guardar y volver a editar."""
    out: List[str] = []
    open_list: Optional[tuple] = None
    for b in parse_blocks(html):
        current = (b.kind, b.list_id) if b.kind in _LIST_TAGS else None
        if open_list and open_list != current:
            out.append(f"</{open_list[0]}>")
            open_list = None
        if current and not open_list:
            out.append(f"<{b.kind}>")
            open_list = current
        tag = "li" if current else b.kind
        align = f' align="{b.align}"' if b.align else ""
        out.append(f"<{tag}{align}>{b.markup or '<br/>'}</{tag}>")
    if open_list:
        out.append(f"</{open_list[0]}>")
    return "".join(out)


def has_text(html: str) -> bool:
    return any(b.markup for b in parse_blocks(html))


def same_text(first: str, second: str) -> bool:
    """Compara dos contenidos sin tener en cuenta los renglones vacíos ni los espacios de más."""
    def key(html: str) -> List[tuple]:
        return [
            (b.kind, b.align, b.list_id,
             re.sub(r"\s+", " ", re.sub(r"(<br/>\s*)+", "<br/>", b.markup)).strip())
            for b in parse_blocks(html) if b.markup
        ]

    return key(first) == key(second)


def unknown_variables(html: str) -> List[str]:
    """Variables escritas en el contenido que el sistema no reconoce."""
    found = {m for b in parse_blocks(html) for m in _VARIABLE_RE.findall(b.markup)}
    return sorted(v for v in found if v.lower() not in VARIABLES)


@dataclass
class FormField:
    name: str
    required: bool


def field_key(name: str) -> str:
    """Los campos con el mismo nombre se diligencian una sola vez."""
    return " ".join(name.split()).casefold()


def _read_field(raw: str) -> FormField:
    name = " ".join(unescape(raw).split())
    return FormField(name.rstrip("* "), name.endswith("*"))


def form_fields(html: str) -> List[FormField]:
    """Campos por diligenciar, en el orden del texto y sin repetir."""
    found: Dict[str, FormField] = {}
    for block in parse_blocks(html):
        for raw in _FIELD_RE.findall(block.markup):
            item = _read_field(raw)
            previous = found.setdefault(field_key(item.name), item)
            previous.required = previous.required or item.required
    return list(found.values())


def invalid_fields(html: str) -> List[str]:
    """Campos mal escritos: sin nombre, con un nombre muy largo o con formato solo en una parte."""
    invalid: List[str] = []
    for block in parse_blocks(html):
        written = re.findall(r"\[\[(.*?)\]\]", re.sub(r"<[^>]*>", "", block.markup))
        valid = _FIELD_RE.findall(block.markup)
        for raw in written:
            if raw in valid and 0 < len(_read_field(raw).name) <= MAX_FIELD_NAME:
                valid.remove(raw)
            else:
                invalid.append(unescape(raw).strip())
    return invalid


def fill_variables(markup: str, values: Dict[str, str], answers: Dict[str, str]) -> str:
    """Reemplaza los datos de la orden y los campos. Los campos vacíos quedan como una línea."""
    def replace(match: re.Match) -> str:
        if match.group(2) is not None:
            answer = answers.get(field_key(_read_field(match.group(2)).name))
            return f"<u>{escape(answer, quote=False)}</u>" if answer else _BLANK_FIELD
        key = match.group(1).lower()
        if key not in VARIABLES:
            return match.group(0)
        return escape(str(values.get(key) or "—"), quote=False)

    return _TOKEN_RE.sub(replace, markup)
