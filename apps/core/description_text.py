"""Conversión de la descripción del producto entre HTML y texto normal.

En el Excel la descripción se escribe como texto normal:

- Un renglón "Etiqueta: valor" se convierte en un renglón de la tabla
  de datos del producto.
- Un renglón que empieza con "- " o "• " se convierte en un punto de lista.
- Una dirección web (https://...) se convierte en un enlace
  "Ver información".
- Cualquier otro texto se convierte en un párrafo. Un renglón vacío
  separa párrafos.

Si la celda ya trae HTML, se respeta tal cual (después de limpiarlo).
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser

from .utils import sanitize_catalog_html


_HTML_TAG = re.compile(
    r"<\s*/?\s*(p|br|table|thead|tbody|tfoot|tr|th|td|ul|ol|li|"
    r"strong|b|em|i|a|h2|h3|h4|blockquote|div|span)\b[^>]*>",
    re.IGNORECASE,
)
_TABLE_LINE = re.compile(r"^([^:]{1,80}?):\s+(.+)$")
_LIST_LINE = re.compile(r"^\s*(?:-|•|\*)\s+(.+)$")
_SPACES = re.compile(r"\s+")
_URL = re.compile(r"https?://[^\s<>\"]+")
LINK_TEXT = "Ver información"


def looks_like_html(value: str) -> bool:
    return bool(_HTML_TAG.search(value or ""))


# =====================================================
# HTML -> texto
# =====================================================
class _TextBuilder(HTMLParser):
    """Arma los renglones de texto a partir del HTML del catálogo."""

    BLOCKS = {"p", "h2", "h3", "h4", "blockquote", "div"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.groups: list[tuple[str, list[str]]] = []
        self.buffer: list[str] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.link: tuple[str, int] | None = None

    def _target(self) -> list[str]:
        return self.cell if self.cell is not None else self.buffer

    # -- utilidades
    def _add(self, kind: str, line: str) -> None:
        line = line.strip()
        if not line:
            return
        if kind != "p" and self.groups and self.groups[-1][0] == kind:
            self.groups[-1][1].append(line)
        else:
            self.groups.append((kind, [line]))

    def _flush_paragraph(self) -> None:
        text = "".join(self.buffer)
        self.buffer = []
        lines = [_SPACES.sub(" ", part).strip() for part in text.split("\n")]
        lines = [line for line in lines if line]
        if lines:
            self.groups.append(("p", lines))

    # -- eventos
    def handle_starttag(self, tag, attrs):
        if tag == "br":
            target = self.cell if self.cell is not None else self.buffer
            target.append("\n" if self.cell is None else " ")
        elif tag in self.BLOCKS or tag in ("ul", "ol", "table"):
            self._flush_paragraph()
        elif tag == "li":
            self._flush_paragraph()
        elif tag == "tr":
            self.row = []
        elif tag in ("th", "td"):
            self.cell = []
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self.link = (href, len(self._target()))

    def handle_endtag(self, tag):
        if tag == "a" and self.link is not None:
            href, start = self.link
            self.link = None
            target = self._target()
            text = "".join(target[start:]).strip()
            if href and text in (LINK_TEXT, href):
                del target[start:]
                target.append(href)
            return
        if tag in self.BLOCKS:
            self._flush_paragraph()
        elif tag == "li":
            text = _SPACES.sub(" ", "".join(self.buffer)).strip()
            self.buffer = []
            self._add("li", "- " + text if text else "")
        elif tag in ("th", "td") and self.row is not None and self.cell is not None:
            self.row.append(_SPACES.sub(" ", "".join(self.cell)).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if len(self.row) == 2:
                self._add("tr", f"{self.row[0]}: {self.row[1]}")
            else:
                self._add("tr", " | ".join(self.row))
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        else:
            self.buffer.append(data)

    def text(self) -> str:
        self._flush_paragraph()
        return "\n\n".join("\n".join(lines) for _, lines in self.groups)


def _html_to_plain(value: str) -> str:
    builder = _TextBuilder()
    builder.feed(value)
    builder.close()
    return builder.text()


# =====================================================
# Texto -> HTML
# =====================================================
def _inline(text: str) -> str:
    """Escapa el texto y convierte las direcciones web en enlaces."""

    parts = []
    last = 0
    for match in _URL.finditer(text):
        parts.append(escape(text[last:match.start()]))
        url = match.group(0)
        parts.append(
            f'<a href="{escape(url)}" target="_blank" '
            f'rel="noopener noreferrer">{LINK_TEXT}</a>'
        )
        last = match.end()
    parts.append(escape(text[last:]))
    return "".join(parts)


def _plain_to_html(text: str) -> str:
    parts: list[str] = []
    rows: list[str] = []
    items: list[str] = []
    paragraph: list[str] = []

    def close_rows():
        if rows:
            parts.append("<table><tbody>" + "".join(rows) + "</tbody></table>")
            rows.clear()

    def close_items():
        if items:
            parts.append("<ul>" + "".join(items) + "</ul>")
            items.clear()

    def close_paragraph():
        if paragraph:
            parts.append("<p>" + "<br>".join(paragraph) + "</p>")
            paragraph.clear()

    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()

        if not line:
            close_rows()
            close_items()
            close_paragraph()
            continue

        list_match = _LIST_LINE.match(line)
        table_match = _TABLE_LINE.match(line)

        if list_match:
            close_rows()
            close_paragraph()
            items.append("<li>" + _inline(list_match.group(1).strip()) + "</li>")
        elif table_match:
            close_items()
            close_paragraph()
            rows.append(
                "<tr><th>" + escape(table_match.group(1).strip())
                + "</th><td>" + _inline(table_match.group(2).strip())
                + "</td></tr>"
            )
        else:
            close_rows()
            close_items()
            paragraph.append(_inline(line))

    close_rows()
    close_items()
    close_paragraph()
    return "".join(parts)


# =====================================================
# Comparación (para no perder formato al exportar)
# =====================================================
class _Tokens(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tokens.append(f"<{tag} {sorted(attrs)}>")

    def handle_endtag(self, tag):
        self.tokens.append(f"</{tag}>")

    def handle_data(self, data):
        data = _SPACES.sub(" ", data).strip()
        if data:
            self.tokens.append(data)


def _tokens(value: str) -> list[str]:
    parser = _Tokens()
    parser.feed(value)
    parser.close()
    return parser.tokens


# =====================================================
# API pública
# =====================================================
def description_to_text(value: str | None) -> str:
    """
    Descripción guardada (HTML) -> texto para el Excel.

    Si la descripción usa formato que el texto normal no puede
    representar (negritas, enlaces, títulos...), se exporta el HTML
    original para no perder nada.
    """

    value = (value or "").strip()
    if not value or not looks_like_html(value):
        return value

    text = _html_to_plain(value)
    if _tokens(_plain_to_html(text)) == _tokens(value):
        return text
    return value


def text_to_description(value: str | None) -> str:
    """Texto del Excel -> HTML seguro para guardar en el producto."""

    value = (value or "").strip()
    if not value:
        return ""
    if looks_like_html(value):
        return sanitize_catalog_html(value)
    return _plain_to_html(value)


def same_description(first: str | None, second: str | None) -> bool:
    """True si dos descripciones muestran exactamente lo mismo."""

    return _tokens(first or "") == _tokens(second or "")


# Renglones de la ficha que no se muestran en la página del producto ni salen
# en el Excel: el modelo 3D se ve con el botón de la página y se sube desde
# «Editar producto».
HIDDEN_DESCRIPTION_ROWS = ("3D", "Modelo 3D")


def remove_description_rows(html: str, labels: tuple[str, ...]) -> str:
    """Quita de la tabla de datos los renglones con esas etiquetas.

    Se usa en la ficha del producto: el renglón «3D» trae un enlace al
    archivo del modelo y la página ya tiene su propio botón para verlo.
    """

    if not html or not labels:
        return html or ""
    names = "|".join(re.escape(label) for label in labels)
    row = re.compile(
        r"<tr\b[^>]*>\s*<t[hd]\b[^>]*>\s*(?:<(?:strong|b)>\s*)?"
        rf"(?:{names})\s*:?\s*(?:</(?:strong|b)>\s*)?</t[hd]>.*?</tr>",
        re.IGNORECASE | re.DOTALL,
    )
    return row.sub("", html)
