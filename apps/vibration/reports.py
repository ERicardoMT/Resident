"""Reporte PDF del cliente (diseño final del 24 de noviembre de 2026).

Solo hay PDF con resultado verde («Medida con el celular»). La gráfica sigue
al dato, no a la opción:

- El acelerómetro detectó la frecuencia: picos de frecuencia hasta donde
  alcanza el teléfono, con un punto en el pico.
- El micrófono comprobó las rpm: picos de sonido, con un punto en la
  frecuencia y en cada múltiplo.
- Se contaron golpes: los 60 segundos de la medición, con un punto en cada
  golpe.
"""

from __future__ import annotations

import math
from io import BytesIO
from typing import Any

from django.utils import timezone

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen import canvas

from .guided import STATUS_LABELS  # noqa: F401  (lo usa el tablero)

NAVY = colors.HexColor("#0B2D4F")
TITLE = colors.HexColor("#17385E")
KICKER = colors.HexColor("#1D7FA8")
MUTED = colors.HexColor("#5F7184")
LINE = colors.HexColor("#DDE5EC")
BOX = colors.HexColor("#F3F4F8")
BOX_LINE = colors.HexColor("#E1E5EC")
CURVE = colors.HexColor("#1B5E95")
CURVE_FILL = colors.HexColor("#DCEBF5")
DOT = colors.HexColor("#1F5B3A")
NEXT_BOX = colors.HexColor("#E7F0F9")
NEXT_LINE = colors.HexColor("#B9D2E8")
HEADER_SUB = colors.HexColor("#C9D6E3")

SENSOR_NAMES = {
    "accelerometer": "Acelerómetro",
    "microphone": "Micrófono",
}

FOOTER = (
    "Medición orientativa con el sensor del teléfono. "
    "No sustituye una medición con instrumento."
)


def _spaced(pdf: canvas.Canvas, x: float, y: float, text: str, size: float, spacing: float) -> None:
    """Texto con espacio entre letras (los títulos en mayúsculas del diseño)."""

    obj = pdf.beginText(x, y)
    obj.setFont("Helvetica-Bold", size)
    obj.setCharSpace(spacing)
    obj.textOut(text)
    obj.setCharSpace(0)
    pdf.drawText(obj)


def _round_box(pdf, x, y, w, h, fill, stroke=None, radius=10):
    pdf.setFillColor(fill)
    if stroke is not None:
        pdf.setStrokeColor(stroke)
        pdf.setLineWidth(0.8)
    pdf.roundRect(x, y, w, h, radius, fill=1, stroke=1 if stroke is not None else 0)


def _nice_step(span: float, target: int = 5) -> float:
    raw = span / target
    power = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    for step in (1, 2, 5, 10):
        if raw <= step * power:
            return step * power
    return 10 * power


def _axis_label(value: float, unit: str) -> str:
    if abs(value - round(value)) < 1e-6:
        return f"{int(round(value))} {unit}"
    return f"{value:.1f} {unit}"


# =========================================================
# Gráficas
# =========================================================
class _Plot:
    """Área de una gráfica con eje x, cuadrícula vertical y título del eje y."""

    def __init__(self, pdf, x, y, w, h, x_max, unit, y_title, ticks=None):
        self.pdf, self.x, self.y, self.w, self.h = pdf, x, y, w, h
        self.x_max = x_max or 1.0
        self.unit = unit
        self.ticks = ticks
        self.y_title = y_title

    def px(self, value: float) -> float:
        return self.x + self.w * max(0.0, min(1.0, value / self.x_max))

    def py(self, amp: float) -> float:
        return self.y + self.h * max(0.0, min(1.0, amp))

    def frame(self) -> None:
        pdf = self.pdf
        ticks = self.ticks
        if ticks is None:
            step = _nice_step(self.x_max)
            ticks = [i * step for i in range(int(self.x_max / step) + 1)]
            if self.x_max - ticks[-1] > step * 0.35:
                ticks.append(self.x_max)

        pdf.setStrokeColor(LINE)
        pdf.setLineWidth(0.6)
        for tick in ticks:
            pdf.line(self.px(tick), self.y, self.px(tick), self.y + self.h)

        pdf.setStrokeColor(colors.HexColor("#9AA9B8"))
        pdf.setLineWidth(0.9)
        pdf.line(self.x, self.y, self.x + self.w, self.y)
        pdf.line(self.x, self.y, self.x, self.y + self.h)

        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica-Bold", 7.5)
        for tick in ticks:
            pdf.drawCentredString(self.px(tick), self.y - 11, _axis_label(tick, self.unit))

        pdf.saveState()
        pdf.translate(self.x - 9, self.y + self.h / 2)
        pdf.rotate(90)
        pdf.setFont("Helvetica-Bold", 7)
        pdf.drawCentredString(0, 0, self.y_title)
        pdf.restoreState()

    def curve(self, points: list[tuple[float, float]], *, baseline: float = 0.0, fill: bool = True) -> None:
        pdf = self.pdf
        if len(points) < 2:
            return
        if fill:
            path = pdf.beginPath()
            path.moveTo(self.px(points[0][0]), self.py(baseline))
            for xv, yv in points:
                path.lineTo(self.px(xv), self.py(yv))
            path.lineTo(self.px(points[-1][0]), self.py(baseline))
            path.close()
            pdf.setFillColor(CURVE_FILL)
            pdf.drawPath(path, fill=1, stroke=0)
        path = pdf.beginPath()
        path.moveTo(self.px(points[0][0]), self.py(points[0][1]))
        for xv, yv in points[1:]:
            path.lineTo(self.px(xv), self.py(yv))
        pdf.setStrokeColor(CURVE)
        pdf.setLineWidth(1.1)
        pdf.drawPath(path, fill=0, stroke=1)

    def dot(self, xv: float, yv: float, radius: float = 2.6, label: str = "", label_left: bool = False) -> None:
        pdf = self.pdf
        cx, cy = self.px(xv), self.py(yv) + radius + 2
        pdf.setFillColor(DOT)
        pdf.circle(cx, cy, radius, fill=1, stroke=0)
        if label:
            pdf.setFont("Helvetica-Bold", 8)
            if label_left:
                pdf.drawRightString(cx - radius - 3, cy - 3, label)
            else:
                pdf.drawString(cx + radius + 3, cy - 3, label)


def _peak_near(points: list[tuple[float, float]], target: float, window: float) -> tuple[float, float]:
    near = [p for p in points if abs(p[0] - target) <= window]
    if not near:
        return target, 0.0
    return max(near, key=lambda p: p[1])


def _draw_accelerometer_chart(pdf, plot_box, analysis, hz) -> None:
    x_max = float(analysis.get("f_max_hz") or 0) or max(
        (p["hz"] for p in analysis.get("spectrum") or []), default=30.0
    )
    points = [
        (float(p["hz"]), float(p["amp"]))
        for p in analysis.get("spectrum") or []
        if p["hz"] <= x_max
    ]
    top = max((a for _, a in points), default=1.0) or 1.0
    points = [(f, 0.92 * a / top) for f, a in points]

    step = 5.0 if x_max > 12 else 2.0
    ticks = [i * step for i in range(int(x_max / step) + 1)]
    if x_max - ticks[-1] > step * 0.25:
        ticks.append(float(int(x_max)))

    plot = _Plot(pdf, *plot_box, x_max=x_max, unit="Hz", y_title="Amplitud", ticks=ticks)
    plot.frame()
    plot.curve(points)
    peak_x, peak_y = _peak_near(points, hz, max(0.6, hz * 0.05))
    plot.dot(hz, peak_y, radius=3.2, label=f"{hz:.1f} Hz")


def _draw_microphone_chart(pdf, plot_box, analysis, hz) -> None:
    x_max = float(analysis.get("acoustic_spectrum_max_hz") or 250.0)
    points = [
        (float(p["hz"]), float(p["amp"]))
        for p in analysis.get("acoustic_spectrum") or []
        if p["hz"] <= x_max
    ]
    top = max((a for _, a in points), default=1.0) or 1.0
    points = [(f, 0.9 * a / top) for f, a in points]

    step = 50.0 if x_max > 150 else 25.0
    ticks = [i * step for i in range(int(x_max / step) + 1)]

    plot = _Plot(pdf, *plot_box, x_max=x_max, unit="Hz", y_title="Nivel de sonido", ticks=ticks)
    plot.frame()
    plot.curve(points)

    window = max(1.0, hz * 0.04)
    k = 1
    while k * hz <= x_max * 0.98:
        _, peak_y = _peak_near(points, k * hz, window)
        if k == 1:
            plot.dot(hz, peak_y, radius=3.4, label=f"{hz:.1f} Hz", label_left=True)
        elif peak_y > 0.05:
            plot.dot(k * hz, peak_y, radius=2.4)
        k += 1


def _draw_impact_chart(pdf, plot_box, analysis) -> None:
    waveform = analysis.get("waveform") or []
    duration = float(analysis.get("duration_s") or 0) or (waveform[-1][0] if waveform else 20.0)
    x_max = float(max(5, round(duration / 5.0) * 5))
    ticks = [i * 5.0 for i in range(int(x_max / 5) + 1)]

    plot = _Plot(pdf, *plot_box, x_max=x_max, unit="s", y_title="Amplitud", ticks=ticks)
    plot.frame()

    # La señal va centrada: 0 a la mitad de la altura
    points = [(float(t), 0.46 + 0.42 * float(v)) for t, v in waveform]
    plot.curve(points, fill=False)

    pdf.setFillColor(DOT)
    for t in analysis.get("impact_times_s") or []:
        pdf.circle(plot.px(float(t)), plot.y + plot.h + 6, 2.6, fill=1, stroke=0)


# =========================================================
# Reporte
# =========================================================
def build_measurement_pdf(
    analysis: dict[str, Any],
    *,
    selected_unit: str = "acceleration",
    folio: str = "",
) -> BytesIO:
    """Reporte de medición del cliente (una hoja)."""

    guided = analysis.get("guided") or {}
    answers_rows = guided.get("answers_rows") or []
    sensor = guided.get("sensor") or "accelerometer"
    chart = guided.get("chart") or sensor
    hz = guided.get("frequency_hz") or analysis.get("dominant_hz")
    value_text = guided.get("value_text") or (
        f"{hz:.1f} Hz · {int(round(hz * 60)):,} rpm" if hz else "Sin frecuencia"
    )

    buffer = BytesIO()
    page_w, page_h = LETTER
    pdf = canvas.Canvas(buffer, pagesize=LETTER, pageCompression=1)
    pdf.setTitle("Reporte de medición SMAV INAHER")

    margin = 50
    width = page_w - 2 * margin

    # ---- Encabezado ----
    header_h = 78
    pdf.setFillColor(NAVY)
    pdf.rect(0, page_h - header_h, page_w, header_h, fill=1, stroke=0)

    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 20)
    pdf.drawString(margin, page_h - 36, "Reporte de medición")

    now = timezone.localtime()
    pdf.setFillColor(HEADER_SUB)
    pdf.setFont("Helvetica", 9.5)
    sub = f"Folio {folio} · {now:%d/%m/%Y} · {now:%H:%M}" if folio else f"{now:%d/%m/%Y} · {now:%H:%M}"
    pdf.drawString(margin, page_h - 54, sub)

    pdf.setFillColor(colors.white)
    brand = "INAHER"
    text = pdf.beginText()
    text.setFont("Helvetica-Bold", 13)
    text.setCharSpace(2.2)
    brand_w = pdf.stringWidth(brand, "Helvetica-Bold", 13) + 2.2 * len(brand)
    text.setTextOrigin(page_w - margin - brand_w - 6, page_h - 44)
    text.textOut(brand)
    text.setCharSpace(0)
    pdf.drawText(text)
    pdf.setFont("Helvetica-Bold", 7)
    pdf.drawString(page_w - margin - 5, page_h - 38, "®")

    y = page_h - header_h - 34

    # ---- Lo que indicaste ----
    pdf.setFillColor(KICKER)
    _spaced(pdf, margin, y, "LO QUE INDICASTE", 8.5, 1.2)
    y -= 20
    for label, value in answers_rows:
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 10.5)
        pdf.drawString(margin, y, label)
        pdf.setFillColor(TITLE)
        pdf.setFont("Helvetica-Bold", 10.5)
        pdf.drawString(margin + 135, y, value)
        y -= 17

    # ---- Lo que midió tu celular ----
    y -= 10
    pdf.setFillColor(KICKER)
    _spaced(pdf, margin, y, "LO QUE MIDIÓ TU CELULAR", 8.5, 1.2)
    y -= 12
    box_h = 62
    _round_box(pdf, margin, y - box_h, width, box_h, BOX, BOX_LINE)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawString(margin + 16, y - 20, "Frecuencia medida")
    pdf.setFillColor(TITLE)
    pdf.setFont("Helvetica-Bold", 23)
    pdf.drawString(margin + 16, y - 46, value_text)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica-Bold", 8.5)
    pdf.drawRightString(margin + width - 16, y - 26, "Sensor")
    pdf.setFillColor(TITLE)
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawRightString(margin + width - 16, y - 43, SENSOR_NAMES.get(sensor, "Acelerómetro"))
    y -= box_h + 28

    # ---- Gráfica ----
    if chart == "microphone":
        title = f"GRÁFICA DE LA MEDICIÓN · MICRÓFONO · {hz:.1f} HZ Y SUS MÚLTIPLOS"
        caption = (
            "El punto grande es la frecuencia de tu máquina. Los puntos chicos "
            "son sus múltiplos. Los picos sin punto son ruido eléctrico o de "
            "otras máquinas y no se cuentan."
        )
    elif chart == "impact":
        hits = len(analysis.get("impact_times_s") or [])
        seconds = int(round(float(analysis.get("duration_s") or 20)))
        hits_text = "1 GOLPE" if hits == 1 else f"{hits} GOLPES"
        title = f"GRÁFICA DE LA MEDICIÓN · ACELERÓMETRO · {hits_text} EN {seconds} SEGUNDOS"
        caption = f"Cada punto es un golpe contado en los {seconds} segundos."
    else:
        title = "GRÁFICA DE LA MEDICIÓN · ACELERÓMETRO"
        caption = "El punto marca la frecuencia que detectó el acelerómetro."

    pdf.setFillColor(KICKER)
    _spaced(pdf, margin, y, title, 8.5, 1.0)
    y -= 22
    plot_h = 120
    plot_box = (margin + 18, y - plot_h, width - 22, plot_h - 12)

    if chart == "microphone" and hz:
        _draw_microphone_chart(pdf, plot_box, analysis, hz)
    elif chart == "impact":
        _draw_impact_chart(pdf, plot_box, analysis)
    elif hz:
        _draw_accelerometer_chart(pdf, plot_box, analysis, hz)

    y -= plot_h + 34
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 9.5)
    for line in simpleSplit(caption, "Helvetica", 9.5, width):
        pdf.drawString(margin, y, line)
        y -= 13

    # ---- Siguiente paso ----
    y -= 14
    next_h = 50
    _round_box(pdf, margin, y - next_h, width, next_h, NEXT_BOX, NEXT_LINE)
    pdf.setFillColor(KICKER)
    _spaced(pdf, margin + 16, y - 19, "SIGUIENTE PASO", 8.5, 1.2)
    pdf.setFillColor(TITLE)
    pdf.setFont("Helvetica-Bold", 11.5)
    pdf.drawString(
        margin + 16,
        y - 37,
        "Envía este folio a INAHER para que un ingeniero revise tu caso.",
    )
    y -= next_h + 24

    # ---- Pie ----
    pdf.setStrokeColor(LINE)
    pdf.setLineWidth(0.8)
    pdf.line(margin, y, margin + width, y)
    pdf.setFillColor(MUTED)
    pdf.setFont("Helvetica", 8.5)
    pdf.drawString(margin, y - 16, FOOTER)

    pdf.showPage()
    pdf.save()
    buffer.seek(0)
    return buffer
