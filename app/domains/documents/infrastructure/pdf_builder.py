"""
PDF de los documentos: vista previa (sin firma) y versión firmada.

- EDITOR: el contenido con los datos de la orden y las firmas, al final del texto o
  en la página y posición configuradas. El texto les hace espacio.
- PDF: las páginas del archivo cargado más una página final de constancia. Las firmas
  van en la constancia o, si se ubicaron, sobre las páginas del archivo.

Las páginas que genera el sistema llevan la cabecera del formato y el logo como
marca de agua.
"""
import base64
import binascii
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Dict, List, Optional

from PIL import Image as PILImage
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.fonts import addMapping
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate, Flowable, Frame, Image, KeepInFrame, KeepTogether, PageTemplate, Paragraph, Spacer,
    Table, TableStyle,
)
from html import escape

from app.domains.documents.infrastructure.rich_text import fill_variables, parse_blocks

MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 12_000_000
_WATERMARK_ALPHA = 0.08

# Medidas en puntos. El visor usa las mismas (signature-layout.ts): cámbielas en ambos
SIGN_W, SIGN_GAP, FINGER_W, BOX_H = 175, 20, 80, 120
_TEXT_H = 42    # espacio del texto bajo la línea
_BOX_GAP = 40   # separación entre firmas al final del texto
_NOTE_H = 16
_MIN_TEXT_H = 40       # espacio mínimo para poner texto encima o debajo de una firma
MAX_EDITOR_PAGE = 20   # documentos redactados: última página donde se puede ubicar una firma

# Tipo de letra del editor -> fuente del PDF. Vera viene con reportlab y es similar a Verdana:
# ninguna depende de las fuentes instaladas en el servidor
_PDF_FONTS = {"Arial": "Helvetica", "Times New Roman": "Times-Roman", "Courier New": "Courier", "Verdana": "Vera"}
for _bold, _italic, _file in ((0, 0, "Vera"), (1, 0, "VeraBd"), (0, 1, "VeraIt"), (1, 1, "VeraBI")):
    pdfmetrics.registerFont(TTFont(_file, f"{_file}.ttf"))
    addMapping("Vera", _bold, _italic, _file)

_INK = colors.HexColor("#1e293b")
_MUTED = colors.HexColor("#64748b")
_LINE = colors.HexColor("#cbd5e1")
_ANNULLED = colors.HexColor("#be123c")
_ALIGN = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY}

# Interlineado sencillo. Entre párrafos solo van los renglones en blanco que tenga el texto;
# los títulos se separan un poco del texto anterior.
_STYLES = {
    "p": ParagraphStyle("p", fontName="Helvetica", fontSize=10, leading=12, textColor=_INK, alignment=TA_JUSTIFY,
                        allowOrphans=1),   # junto a una firma puede caber un solo renglón
    "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=13, leading=15.5, spaceBefore=6, textColor=_INK),
    "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=11.5, leading=14, spaceBefore=6, textColor=_INK),
    "h3": ParagraphStyle("h3", fontName="Helvetica-Bold", fontSize=10.5, leading=12.5, spaceBefore=6, textColor=_INK),
}
_STYLES["ul"] = ParagraphStyle("ul", parent=_STYLES["p"], leftIndent=16, bulletIndent=4)
_STYLES["ol"] = ParagraphStyle("ol", parent=_STYLES["p"], leftIndent=20, bulletIndent=2)
_DATA = ParagraphStyle("data", parent=_STYLES["p"], alignment=TA_LEFT)
_TITLE = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=11, leading=13.5, alignment=TA_CENTER, textColor=_INK)
_CONTROL = ParagraphStyle("control", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=_INK)
_NOTE = ParagraphStyle("note", fontName="Helvetica", fontSize=8.5, leading=11.5, alignment=TA_CENTER, textColor=_INK)
_ANNUL_NOTE = ParagraphStyle("annul", fontName="Helvetica-Bold", fontSize=8, leading=10, alignment=TA_CENTER,
                             textColor=_ANNULLED)
_LABEL = ParagraphStyle("label", fontName="Helvetica-Bold", fontSize=10, leading=12, alignment=TA_CENTER, textColor=_INK)

_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
           "septiembre", "octubre", "noviembre", "diciembre")

# Símbolos frecuentes al pegar desde Word que la fuente del PDF no incluye
_SYMBOLS = str.maketrans({
    "☐": "[  ]", "□": "[  ]", "☑": "[X]", "☒": "[X]", "✓": "X", "✔": "X",
    "≥": ">=", "≤": "<=", "→": "->", "●": "•", "▪": "•", "​": "", "﻿": "",
})


class InvalidImage(ValueError):
    """La firma o la huella recibida no es una imagen utilizable."""


class InvalidPdf(ValueError):
    """El archivo cargado no es un PDF utilizable."""


@dataclass
class SignatureField:
    """Quién firma y dónde. Sin posición, la firma va al final."""
    role: str
    label: str
    fingerprint: bool = False
    page: int = 1
    x: float = 0
    y: float = 0
    placed: bool = False

    @classmethod
    def from_config(cls, config: dict) -> "SignatureField":
        position = config.get("position")
        return cls(config["role"], config["label"], config["fingerprint"], **(position or {}), placed=bool(position))


@dataclass
class DocumentData:
    code: str
    name: str
    version: int
    source: str
    content: Optional[str] = None
    file: Optional[bytes] = None
    valid_from: Optional[date] = None
    signatures: List[SignatureField] = field(default_factory=list)
    answers: Dict[str, str] = field(default_factory=dict)   # campos diligenciados, por field_key


@dataclass
class Capture:
    """Lo que se tomó de un firmante. El nombre se pide si no es el paciente."""
    signature: Optional[bytes] = None
    fingerprint: Optional[bytes] = None
    name: Optional[str] = None


@dataclass
class Signature:
    signed_at: datetime
    signed_by: str
    captures: Dict[str, Capture]   # por rol del firmante


def decode_image(value: Optional[str]) -> Optional[bytes]:
    """Valida la imagen en base64 de la tableta y la devuelve como PNG con el fondo transparente."""
    if not value or not value.strip():
        return None
    raw = value.strip()
    if raw.startswith("data:"):
        raw = raw.partition(",")[2]
    if len(raw) > MAX_IMAGE_BYTES * 4 // 3 + 1024:
        raise InvalidImage("La imagen supera el tamaño permitido.")
    try:
        data = base64.b64decode("".join(raw.split()), validate=True)
        img = PILImage.open(io.BytesIO(data), formats=["PNG", "JPEG", "BMP"])
        if img.width * img.height > MAX_IMAGE_PIXELS:
            raise InvalidImage("La imagen supera el tamaño permitido.")
        img = img.convert("RGBA")
    except InvalidImage:
        raise
    except (binascii.Error, ValueError, OSError, SyntaxError) as exc:
        raise InvalidImage("La imagen capturada no es válida.") from exc

    white = PILImage.new("RGBA", img.size, "white")
    flat = PILImage.alpha_composite(white, img).convert("RGB")
    low, high = flat.convert("L").getextrema()
    if high - low < 16:
        raise InvalidImage("La imagen capturada está en blanco.")
    out = io.BytesIO()
    # Solo el fondo blanco queda transparente (no tapa la marca de agua); los trazos no cambian
    flat.putalpha(flat.convert("L").point(lambda v: 0 if v >= 250 else 255))
    flat.save(out, format="PNG")
    return out.getvalue()


def validate_pdf(data: bytes) -> int:
    """Comprueba que el archivo se pueda leer y devuelve su número de páginas."""
    if not data.lstrip()[:5] == b"%PDF-":
        raise InvalidPdf("El archivo no es un PDF válido.")
    try:
        reader = PdfReader(io.BytesIO(data))
        encrypted = reader.is_encrypted
        pages = 0 if encrypted else len(reader.pages)
    except Exception as exc:
        raise InvalidPdf("El archivo PDF está dañado o no se puede leer.") from exc
    if encrypted:
        raise InvalidPdf("El PDF está protegido. Cárguelo sin contraseña ni restricciones.")
    if not pages:
        raise InvalidPdf("El PDF no tiene páginas.")
    return pages


def _text(value: Optional[str]) -> str:
    return escape(str(value or "—").translate(_SYMBOLS), quote=False)


def _image(data: bytes, max_w: float, max_h: float) -> Image:
    w, h = ImageReader(io.BytesIO(data)).getSize()
    scale = min(max_w / w, max_h / h)
    return Image(io.BytesIO(data), width=w * scale, height=h * scale, mask="auto")


def long_date(value: datetime) -> str:
    return f"{value.day} de {_MONTHS[value.month - 1]} de {value.year}"


def _prepare_logo(data: Optional[bytes]) -> Optional[bytes]:
    """Logo sin bordes vacíos y con un tamaño moderado. Si no sirve, el documento sale sin él."""
    if not data:
        return None
    try:
        img = PILImage.open(io.BytesIO(data)).convert("RGBA")
        white = PILImage.new("RGBA", img.size, "white")
        flat = PILImage.alpha_composite(white, img).convert("L")
        box = flat.point(lambda v: 255 if v < 245 else 0).getbbox()
        if not box:
            return None
        img = img.crop(box)
        img.thumbnail((900, 900))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception:
        return None


def _page_header(title: str, doc: DocumentData, logo: Optional[bytes], width: float) -> Table:
    """Cabecera de formato: código, versión y vigencia | título | logo."""
    valid_from = doc.valid_from.strftime("%d/%m/%Y") if doc.valid_from else ""
    cols = [width * 0.29, width * 0.43, width * 0.28]
    table = Table(
        [[Paragraph(f"Código: {_text(doc.code)}", _CONTROL), Paragraph(_text(title.upper()), _TITLE),
          _image(logo, cols[2] - 16, 54) if logo else ""],
         [Paragraph(f"Versión N.°: {doc.version}", _CONTROL), "", ""],
         [Paragraph(f"Vigente desde: {valid_from}", _CONTROL), "", ""]],
        colWidths=cols,
    )
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.9, _INK),
        ("SPAN", (1, 0), (1, -1)),
        ("SPAN", (2, 0), (2, -1)),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def _patient_data(values: Dict[str, str]) -> List:
    """Datos de la orden para la constancia de los PDF cargados, que no usan variables."""
    fields = (("Paciente", "paciente"), ("Documento", "documento"), ("Orden", "orden"), ("Fecha", "fecha_larga"))
    # El nombre puede pasar al renglón siguiente; los demás datos no se parten
    data = "&nbsp;&nbsp;&nbsp; ".join(
        f"<b>{label}:</b>&nbsp;" + (_text(values.get(key)) if key == "paciente"
                                    else _text(values.get(key)).replace(" ", "&nbsp;"))
        for label, key in fields
    )
    return [Paragraph(data, _DATA), Spacer(1, 12)]


def _body(content: str, values: Dict[str, str], answers: Dict[str, str]) -> List:
    flow: List = []
    numbers: Dict[int, int] = {}
    for block in parse_blocks(content):
        style = _STYLES[block.kind]
        if block.align:
            style = ParagraphStyle(f"{block.kind}-{block.align}", parent=style, alignment=_ALIGN[block.align])
        if not block.markup:
            flow.append(Paragraph("&nbsp;", style))
            continue
        bullet = None
        if block.kind == "ul":
            bullet = "•"
        elif block.kind == "ol":
            numbers[block.list_id] = numbers.get(block.list_id, 0) + 1
            bullet = f"{numbers[block.list_id]}."
        markup = block.markup
        for name, pdf_font in _PDF_FONTS.items():
            markup = markup.replace(f'<font face="{name}">', f'<font face="{pdf_font}">')
        markup = fill_variables(markup, values, answers).translate(_SYMBOLS)
        flow.append(Paragraph(markup, style, bulletText=bullet))
    return flow


class _SignatureBox(Flowable):
    """Una firma y, si se configuró, su huella al lado. Cada una va sobre su línea y el texto, debajo."""

    def __init__(self, field: SignatureField, capture: Optional[Capture]):
        super().__init__()
        self.field = field
        self.capture = capture or Capture()
        self.width = SIGN_W + (SIGN_GAP + FINGER_W if field.fingerprint else 0)
        self.height = BOX_H

    def wrap(self, *_):
        return self.width, self.height

    def draw(self):
        sign, finger = self.capture.signature, self.capture.fingerprint
        if not sign and not self.field.fingerprint:
            sign = finger   # firmó solo con huella y el documento no tiene espacio aparte para ella
        texts = [Paragraph(_text(self.field.label), _LABEL)]
        if self.capture.name:
            texts.append(Paragraph(_text(self.capture.name), _NOTE))
        self._slot(0, SIGN_W, sign, texts)
        if self.field.fingerprint:
            x = SIGN_W + SIGN_GAP
            self._slot(x, FINGER_W, finger, [Paragraph("Huella dactilar", _LABEL)])
            if not finger:
                self.canv.saveState()
                self.canv.setStrokeColor(_LINE)
                self.canv.setDash(3, 2)
                self.canv.rect(x + (FINGER_W - 58) / 2, _TEXT_H + 8, 58, 58)
                self.canv.restoreState()

    def _slot(self, x: float, width: float, image: Optional[bytes], texts: List) -> None:
        c = self.canv
        c.saveState()
        c.setStrokeColor(_MUTED)
        c.setLineWidth(0.75)
        c.line(x, _TEXT_H + 2, x + width, _TEXT_H + 2)
        c.restoreState()
        if image:
            img = _image(image, width - 8, BOX_H - _TEXT_H - 10)
            img.drawOn(c, x + (width - img.drawWidth) / 2, _TEXT_H + 4)
        frame = KeepInFrame(width, _TEXT_H, texts, mode="shrink")
        _, h = frame.wrapOn(c, width, _TEXT_H)
        frame.drawOn(c, x, _TEXT_H - h)


def _text_areas(spots: List[tuple], bottom: float, top: float) -> List[tuple]:
    """Espacios libres (abajo, arriba) de una página con firmas: el texto nunca queda debajo de ellas."""
    areas: List[tuple] = []
    for y in sorted((y for _, _, y in spots), reverse=True):
        areas.append((min(top, y + BOX_H), top))
        top = min(top, y - 4)
    areas.append((bottom, top))
    usable = [a for a in areas if a[1] - a[0] >= _MIN_TEXT_H]
    # Con muchas firmas en una página, el texto usa el espacio más grande que quede
    return usable or [max(areas, key=lambda a: a[1] - a[0])]


def _boxes(doc: DocumentData, sig: Optional[Signature]) -> List[_SignatureBox]:
    return [_SignatureBox(f, sig.captures.get(f.role) if sig else None) for f in doc.signatures]


def _place(box: _SignatureBox, page_h: float, page_w: float, left: float, right: float,
           bottom: float, top: float) -> tuple:
    """Convierte la posición (fracción desde arriba a la izquierda) y la mantiene dentro del área."""
    x = max(left, min(box.field.x * page_w, right - box.width))
    y = max(bottom, min(page_h - box.field.y * page_h, top) - BOX_H)
    return box, x, y


def _note(sig: Optional[Signature]) -> Paragraph:
    if not sig:
        return Paragraph("Documento pendiente de firma.", _NOTE)
    taken = "Firmas tomadas" if len(sig.captures) > 1 else "Firma tomada"
    return Paragraph(
        f"{taken} el {sig.signed_at.strftime('%d/%m/%Y a las %H:%M')} por {_text((sig.signed_by or '').strip())}.", _NOTE)


def _signatures_at_end(boxes: List[_SignatureBox], note: Paragraph, width: float) -> KeepTogether:
    """Firmas después del texto, una junto a la otra mientras quepan."""
    rows: List[List[_SignatureBox]] = []
    for box in boxes:
        if rows and sum(b.width + _BOX_GAP for b in rows[-1]) + box.width <= width:
            rows[-1].append(box)
        else:
            rows.append([box])
    flow: List = [Spacer(1, 12)]
    for row in rows:
        cells: List = []
        widths: List[float] = []
        for box in row:
            if cells:
                cells.append("")
                widths.append(_BOX_GAP)
            cells.append(box)
            widths.append(box.width)
        table = Table([cells], colWidths=widths, style=[
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ])
        flow.append(table)
    return KeepTogether(flow + [note])


def _draw_over(page, draw: Callable[[Canvas, float, float], None]) -> None:
    """Dibuja sobre una página existente tal como se ve en pantalla, aunque esté girada o recortada."""
    media, crop = page.mediabox, page.cropbox
    x0, y0 = max(float(media.left), float(crop.left)), max(float(media.bottom), float(crop.bottom))
    w = min(float(media.right), float(crop.right)) - x0
    h = min(float(media.top), float(crop.top)) - y0
    rotation = page.rotation % 360
    view_w, view_h = (h, w) if rotation in (90, 270) else (w, h)

    out = io.BytesIO()
    canvas = Canvas(out, pagesize=(view_w, view_h))
    draw(canvas, view_w, view_h)
    canvas.save()

    # De la página como se ve (ya girada) a las coordenadas internas del archivo
    a, b, c, d, e, f = {
        90: (0, 1, -1, 0, w, 0),
        180: (-1, 0, 0, -1, w, h),
        270: (0, -1, 1, 0, 0, h),
    }.get(rotation, (1, 0, 0, 1, 0, 0))
    page.merge_transformed_page(
        PdfReader(io.BytesIO(out.getvalue())).pages[0], (a, b, c, d, e + x0, f + y0))


def mark_annulled(pdf: bytes, detail: str) -> bytes:
    """Copia del PDF firmado con la marca ANULADO. El archivo guardado no se modifica."""
    def draw(canvas: Canvas, w: float, h: float) -> None:
        canvas.saveState()
        canvas.setFillColor(_ANNULLED)
        canvas.setFillAlpha(0.28)
        size = min(w, h) / 6
        canvas.translate(w / 2, h / 2)
        canvas.rotate(45)
        canvas.setFont("Helvetica-Bold", size)
        canvas.drawCentredString(0, -size / 3, "ANULADO")
        canvas.restoreState()
        # En la franja superior, por encima de la cabecera
        frame = KeepInFrame(w - 40, 26, [Paragraph(_text(detail), _ANNUL_NOTE)], mode="shrink")
        _, height = frame.wrapOn(canvas, w - 40, 26)
        canvas.setFillColor(colors.white)
        canvas.rect(16, h - height - 6, w - 32, height + 4, stroke=0, fill=1)
        frame.drawOn(canvas, 20, h - height - 4)

    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(pdf)).pages:
        writer.add_page(page)
    for page in writer.pages:
        _draw_over(page, draw)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _stamp_signatures(writer: PdfWriter, boxes: List[_SignatureBox]) -> None:
    """Dibuja las firmas sobre las páginas del PDF cargado, tal como se ven en pantalla."""
    last = len(writer.pages)
    by_page: Dict[int, List[_SignatureBox]] = {}
    for box in boxes:
        by_page.setdefault(min(box.field.page, last), []).append(box)

    for number, items in by_page.items():
        def draw(canvas: Canvas, w: float, h: float, items=items) -> None:
            for item in items:
                box, x, y = _place(item, h, w, 0, w, 0, h)
                box.wrapOn(canvas, w, h)
                box.drawOn(canvas, x, y)

        _draw_over(writer.pages[number - 1], draw)


class _Document(BaseDocTemplate):
    """Cada página usa su plantilla por número; las siguientes a la última repiten esa."""

    def afterPage(self):
        # No se usa autoNextPageTemplate: reportlab se atrasa una página desde la tercera
        self.handle_nextPageTemplate(min(self.canv.getPageNumber(), len(self.pageTemplates) - 1))


def _render(
    flow: List, title: str, doc: DocumentData, values: Dict[str, str], logo: Optional[bytes],
    boxes: List[_SignatureBox], note: Paragraph, placed: bool,
) -> bytes:
    logo = _prepare_logo(logo)
    watermark = ImageReader(io.BytesIO(logo)) if logo else None
    footer = f"Orden {values.get('orden') or '—'}".translate(_SYMBOLS)
    page_w, page_h = letter
    margin, top = 20 * mm, 12 * mm
    width = page_w - 2 * margin
    # La altura depende del largo del título: el texto empieza debajo de la cabecera
    header_h = _page_header(title, doc, logo, width).wrap(width, page_h)[1]
    top_margin, bottom_margin = top + header_h + 8, 18 * mm
    text_bottom, text_top = bottom_margin + 6, page_h - top_margin - 6
    by_page: Dict[int, List[tuple]] = {}
    if placed:
        for box in boxes:
            by_page.setdefault(min(box.field.page, MAX_EDITOR_PAGE), []).append(
                _place(box, page_h, page_w, margin, page_w - margin, text_bottom + _NOTE_H, text_top))
    last_signed = max(by_page, default=0)

    def draw_page(canvas, _template):
        canvas.saveState()
        if watermark:
            w, h = watermark.getSize()
            scale = min(130 * mm / w, 130 * mm / h)
            canvas.setFillAlpha(_WATERMARK_ALPHA)
            canvas.drawImage(watermark, (page_w - w * scale) / 2, (page_h - h * scale) / 2,
                             w * scale, h * scale, mask="auto")
            canvas.setFillAlpha(1)
        header = _page_header(title, doc, logo, width)
        header.wrapOn(canvas, width, page_h)
        header.drawOn(canvas, margin, page_h - top - header_h)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(_MUTED)
        canvas.drawString(margin, 10 * mm, footer)
        canvas.drawRightString(page_w - margin, 10 * mm, f"Página {canvas.getPageNumber()}")
        canvas.restoreState()
        for box, x, y in by_page.get(canvas.getPageNumber(), []):
            box.wrapOn(canvas, box.width, BOX_H)
            box.drawOn(canvas, x, y)
        if canvas.getPageNumber() == last_signed:
            note.wrapOn(canvas, width, _NOTE_H)
            note.drawOn(canvas, margin, text_bottom)

    class PagesCanvas(Canvas):
        def save(self):
            # El texto puede terminar antes de la página donde se ubicó una firma
            while self.getPageNumber() <= last_signed:
                draw_page(self, None)
                self.showPage()
            super().save()

    def page_template(number: int) -> PageTemplate:
        """Las páginas con firmas tienen su propio espacio para el texto; las demás usan toda el área."""
        spots = by_page.get(number)
        areas = _text_areas(spots, text_bottom + _NOTE_H, text_top) if spots else [(text_bottom, text_top)]
        frames = [Frame(margin, low, width, high - low, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
                  for low, high in areas]
        return PageTemplate(str(number), frames, onPage=draw_page)

    out = io.BytesIO()
    if placed:
        tail: List = []
    elif boxes:
        tail = [_signatures_at_end(boxes, note, width)]
    else:
        tail = [Spacer(1, 24), note]
    _Document(
        out, pagesize=letter, title=doc.name, author="",
        pageTemplates=[page_template(n) for n in range(1, last_signed + 2)],
    ).build(flow + tail, canvasmaker=PagesCanvas)
    return out.getvalue()


def build_pdf(
    doc: DocumentData,
    values: Dict[str, str],
    signature: Optional[Signature] = None,
    logo: Optional[bytes] = None,
) -> bytes:
    boxes, note = _boxes(doc, signature), _note(signature)
    placed = bool(boxes) and all(f.placed for f in doc.signatures)
    if doc.source == "EDITOR":
        # Sin datos automáticos: los que se necesiten se insertan en el texto como variables
        flow = _body(doc.content or "", values, doc.answers)
        return _render(flow, doc.name, doc, values, logo, boxes, note, placed)

    # PDF cargado: páginas originales + constancia. Las firmas van en la constancia o,
    # si se ubicaron, sobre las páginas del archivo.
    pages = validate_pdf(doc.file or b"")
    statement = (
        f"Esta constancia hace parte del documento <b>{_text(doc.name)}</b> "
        f"(código {_text(doc.code)}, versión {doc.version}), contenido en "
        f"{'la página anterior' if pages == 1 else f'las {pages} páginas anteriores'}."
    )
    if placed and signature:
        statement += " Las firmas están dentro del documento."
    flow = _patient_data(values) + [Paragraph(statement, _STYLES["p"])]
    certificate = _render(
        flow, "Constancia de firma", doc, values, logo, [] if placed else boxes, note, False)

    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(doc.file)).pages:
        writer.add_page(page)
    if placed:
        _stamp_signatures(writer, boxes)
    for page in PdfReader(io.BytesIO(certificate)).pages:
        writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
