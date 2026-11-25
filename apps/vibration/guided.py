"""Medición guiada: primero se pregunta, después se mide.

Flujo de las pantallas (versión final del 24 de noviembre de 2026), el mismo
camino para las 5 opciones:

1. Elige su máquina · 2. Contesta la pregunta (rpm, velocidad o golpes).
   Si tocó «No sé» → «Falta un dato» y no se mide (en «De golpe» sí se mide:
   el celular cuenta los golpes).
3. Listo para medir · 4. Acelerómetro (10 s; 60 s en «De golpe»; 20 s en «Otra»).
   - ¿Se movió el celular? → «Repite la medición».
   - ¿Detectó la frecuencia? → «Medida con el celular» (verde) → PDF y folio.
   - Si no: ¿dio sus rpm? → 5. Micrófono 10 s en silencio.
       ¿Comprobó las rpm? → verde; si no → «Con tus rpm» (azul).
     Si no dio rpm («Lenta» sin pico claro) → «Sin lectura».

`evaluate()` recibe el análisis del acelerómetro (y del micrófono, si se usó)
junto con las respuestas, y devuelve qué sigue: la ventana del micrófono o el
resultado. Pantalla y PDF usan esta misma función, así que siempre dicen lo
mismo. Solo el resultado verde tiene PDF.
"""

from __future__ import annotations

from typing import Any

# Lo que alcanza a leer el acelerómetro del celular (unas 1,600 rpm)
ACCEL_RPM_LIMIT = 1600

# Menos de esto, el acelerómetro no alcanza a leer la frecuencia
LOW_VIBRATION_MS2 = 0.30

# El micrófono confirma si oye las rpm indicadas dentro de ±4 %
MIC_MATCH_TOLERANCE = 0.04

# «De golpe»: tolerancia contra los golpes por minuto que dio el cliente
# (sin mínimo de golpes contados)
HITS_MATCH_TOLERANCE = 0.10
MIN_HITS_PER_MINUTE = 1
MAX_HITS_PER_MINUTE = 2000

# Duración del acelerómetro por opción (s)
ACCEL_DURATION_S = {
    "direct": 10,
    "variable": 10,
    "belts": 10,
    "impact": 60,
    "unknown": 20,
}

# Lo que el micrófono puede oír en lugar de la frecuencia de giro (visto en
# planta): el doble, la mitad, la tercera o cuarta parte y dos tercios.
# Cada entrada: (factor que se aplica a lo oído, cómo se escribe).
# Límite conocido: con 1,750 rpm indicadas, un motor real de 3,450 rpm
# (57.5 Hz) pasa como «58.4 ÷ 2» y se confirma en falso.
MIC_MULTIPLES: tuple[tuple[float, str], ...] = (
    (1.0, ""),
    (0.5, "÷ 2"),
    (2.0, "× 2"),
    (1.0 / 3.0, "÷ 3"),
    (0.25, "÷ 4"),
    (2.0 / 3.0, "× 2 ÷ 3"),
)

MIN_RPM = 60
MAX_RPM = 30000

# Atajos de la pantalla 1.2: las rpm más comunes en placas de motor
PLATE_RPM_OPTIONS = (870, 1150, 1750, 3450)

# =====================================================
# Opciones de la primera pregunta.
# Cada máquina está en una sola opción. Las primeras cuatro
# se ven siempre; las demás aparecen al tocar «···».
# =====================================================
MACHINE_TYPES: list[dict[str, Any]] = [
    {
        "key": "direct",
        "title": "Motor directo",
        "subtitle": "Gira igual que el motor.",
        "examples": [
            "Bombas centrífugas",
            "esmeriles de banco",
            "unidades hidráulicas",
            "ventiladores sin banda",
            "pulidoras de banco",
            "sopladores regenerativos",
            "mesas vibratorias",
        ],
    },
    {
        "key": "variable",
        "title": "Husillo o velocidad variable",
        "subtitle": "Tú eliges las rpm.",
        "examples": [
            "Tornos",
            "fresadoras",
            "taladros de columna",
            "centros de maquinado",
            "rectificadoras",
            "roscadoras",
            "routers CNC",
            "motores con variador",
        ],
    },
    {
        "key": "belts",
        "title": "Con bandas, poleas o pistones",
        "subtitle": "Gira distinto al motor.",
        "examples": [
            "Compresores de pistón",
            "molinos",
            "manejadoras de aire con banda",
            "transportadores",
            "trituradoras",
            "cepillos de carpintería",
        ],
    },
    {
        "key": "impact",
        "title": "De golpe",
        "subtitle": "Golpea o corta.",
        "examples": [
            "Prensas troqueladoras",
            "cizallas",
            "guillotinas",
            "punzonadoras",
            "suajadoras",
            "remachadoras de impacto",
        ],
    },
    {
        "key": "unknown",
        "title": "Otra o no sé",
        "subtitle": "No gira o tiene varias partes.",
        "examples": [
            "Láser CNC",
            "chillers",
            "inyectoras de plástico",
            "dobladoras",
            "plasma CNC",
            "punteadoras",
            "extrusoras",
            "transformadores",
            "envasadoras",
        ],
    },
]

VISIBLE_EXAMPLES = 4



def machine_types_for_template() -> list[dict[str, Any]]:
    """Las opciones con los ejemplos ya separados en visibles y ocultos."""

    def split_last_word(text: str) -> tuple[str, str]:
        # La última palabra va pegada al botón «···» para que no baje solo
        head, _, last = text.rpartition(" ")
        return (head + " " if head else ""), last

    options = []
    for item in MACHINE_TYPES:
        visible = ", ".join(item["examples"][:VISIBLE_EXAMPLES])
        hidden = ", ".join(item["examples"][VISIBLE_EXAMPLES:])
        visible_head, visible_last = split_last_word(visible)
        hidden_head, hidden_last = split_last_word(hidden)
        options.append({
            **item,
            "visible": visible,
            "hidden": hidden,
            "visible_head": visible_head,
            "visible_last": visible_last,
            "hidden_head": hidden_head,
            "hidden_last": hidden_last,
        })
    return options


# =====================================================
# Respuestas
# =====================================================
MACHINE_KEYS = {item["key"] for item in MACHINE_TYPES}
SPEEDS = {"slow", "fast", "unknown"}
MIC_STATES = {"not_needed", "used", "skipped", "denied", "failed"}

# Opciones que preguntan rpm (con «No sé» no se mide)
RPM_MACHINES = ("direct", "variable", "unknown")


def normalize_answers(raw: Any) -> dict[str, Any] | None:
    """Valida las respuestas que manda el navegador. None si no hay."""

    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError("Las respuestas de la máquina no son válidas.")

    machine = raw.get("machine")
    if machine not in MACHINE_KEYS:
        raise ValueError("Elige cómo trabaja tu máquina.")

    rpm = _number(raw.get("rpm"), "Las rpm deben ser un número.")
    if rpm is not None and not MIN_RPM <= rpm <= MAX_RPM:
        raise ValueError(f"Las rpm deben estar entre {MIN_RPM:,} y {MAX_RPM:,}.")

    hits = _number(
        raw.get("hits_per_minute"),
        "Los golpes por minuto deben ser un número.",
    )
    if hits is not None and not MIN_HITS_PER_MINUTE <= hits <= MAX_HITS_PER_MINUTE:
        raise ValueError(
            f"Los golpes por minuto deben estar entre {MIN_HITS_PER_MINUTE} "
            f"y {MAX_HITS_PER_MINUTE:,}."
        )

    speed = raw.get("speed") or None
    if speed is not None and speed not in SPEEDS:
        raise ValueError("La velocidad indicada no es válida.")

    mic = raw.get("mic") or "not_needed"
    if mic not in MIC_STATES:
        raise ValueError("El estado del micrófono no es válido.")

    # Solo se conserva lo que aplica a la opción elegida
    if machine != "belts":
        speed = None
    elif speed != "fast":
        rpm = None
    if machine == "impact":
        rpm = None
    else:
        hits = None

    if machine == "belts" and speed == "fast" and rpm is None:
        raise ValueError("Indica las rpm de la máquina o elige «No sé».")

    return {
        "machine": machine,
        "rpm": rpm,
        "speed": speed,
        "hits_per_minute": hits,
        "mic": mic,
    }


def _number(value: Any, message: str) -> float | None:
    if value in ("", None):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(message) from exc
    if number != number:  # NaN
        raise ValueError(message)
    return number


def declared_rpm(answers: dict[str, Any] | None) -> float | None:
    """Las rpm que indicó el cliente, si las dio."""

    if not answers:
        return None
    if answers["machine"] in RPM_MACHINES:
        return answers["rpm"]
    if answers["machine"] == "belts" and answers["speed"] == "fast":
        return answers["rpm"]
    return None


def missing_data(answers: dict[str, Any]) -> bool:
    """Tocó «No sé» donde hace falta el dato: no se mide."""

    machine = answers["machine"]
    if machine in RPM_MACHINES:
        return answers["rpm"] is None
    if machine == "belts":
        return answers["speed"] not in ("slow", "fast")
    return False


def _rpm(value: float) -> str:
    return f"{int(round(value)):,}"


def _hz(value: float) -> str:
    return f"{value:.1f}"


SUMMARY_TITLES = {
    "direct": "Motor directo",
    "variable": "Velocidad variable",
    "belts": "Con bandas",
    "impact": "De golpe",
    "unknown": "Otra",
}


def summary_text(answers: dict[str, Any]) -> str:
    """El renglón que resume las respuestas («Motor directo · 3,450 rpm»)."""

    machine = answers["machine"]
    title = SUMMARY_TITLES[machine]

    if machine == "belts":
        speed = answers["speed"]
        if speed == "slow":
            return f"{title} · Lenta"
        if speed == "fast" and answers["rpm"]:
            return f"{title} · Rápida · {_rpm(answers['rpm'])} rpm"
        return f"{title} · No sé"
    if machine == "impact":
        hits = answers["hits_per_minute"]
        return f"{title} · {_rpm(hits)} por minuto" if hits else f"{title} · No sé"
    rpm = answers["rpm"]
    return f"{title} · {_rpm(rpm)} rpm" if rpm else f"{title} · No sé"


def answers_rows(answers: dict[str, Any]) -> list[tuple[str, str]]:
    """«Lo que indicaste» del PDF: (etiqueta, valor)."""

    titles = {item["key"]: item["title"] for item in MACHINE_TYPES}
    machine = answers["machine"]
    rows = [("Máquina", titles[machine])]
    rpm = answers["rpm"]

    if machine == "direct":
        rows.append(("rpm de la placa", f"{_rpm(rpm)} rpm" if rpm else "No sé"))
    elif machine == "variable":
        rows.append(("rpm de trabajo", f"{_rpm(rpm)} rpm" if rpm else "No sé"))
    elif machine == "unknown":
        rows.append(("rpm de la máquina", f"{_rpm(rpm)} rpm" if rpm else "No sé"))
    elif machine == "belts":
        speed = answers["speed"]
        rows.append((
            "Velocidad",
            {"slow": "Lenta", "fast": "Rápida"}.get(speed, "No sé"),
        ))
        if speed == "fast" and rpm:
            rows.append(("rpm de la máquina", f"{_rpm(rpm)} rpm"))
    elif machine == "impact":
        hits = answers["hits_per_minute"]
        rows.append(("Golpes por minuto", _rpm(hits) if hits else "No sé"))
    return rows


def answers_text(answers: dict[str, Any]) -> str:
    """Las respuestas en un renglón (tablero de mediciones)."""

    return " · ".join(f"{label}: {value}" for label, value in answers_rows(answers))


def plan_lines(answers: dict[str, Any]) -> list[str]:
    """«Así la vamos a medir»: los dos renglones."""

    machine = answers["machine"]
    seconds = ACCEL_DURATION_S[machine]

    if machine == "impact":
        return [
            f"Acelerómetro · {seconds} s · registra cada jalón",
            "Sin micrófono: un golpe no es un tono",
        ]
    first = f"Acelerómetro · {seconds} s · detecta la frecuencia"
    if machine == "belts" and answers["speed"] == "slow":
        return [
            first,
            "Sin micrófono: a menos de 1,600 rpm el acelerómetro detecta "
            "la frecuencia",
        ]
    rpm = declared_rpm(answers)
    if rpm and rpm > ACCEL_RPM_LIMIT:
        return [first, "Micrófono · 10 s en silencio · comprueba las rpm"]
    return [first, "Micrófono: solo si el acelerómetro no la detecta"]


# =====================================================
# Resultados
# =====================================================
FOOTER = "Medición orientativa con el sensor de tu teléfono."

STATUS_LABELS = {
    "measured": "Medida con el celular",
    "declared": "Con tus rpm",
    "no_reading": "Sin lectura",
    "repeat": "Repite la medición",
    "missing": "Falta un dato",
}


def _value_text(hz: float, *, per_minute: bool) -> str:
    if per_minute:
        return f"{_hz(hz)} Hz · {_rpm(hz * 60)} por minuto"
    return f"{_hz(hz)} Hz · {_rpm(hz * 60)} rpm"


def _result(status: str, **fields: Any) -> dict[str, Any]:
    hz = fields.pop("frequency_hz", None)
    per_minute = fields.pop("per_minute", False)
    result = {
        "step": "result",
        "status": status,
        "sensor": None,
        "chart": None,
        "kicker": "RESULTADO DE LA MEDICIÓN",
        "title": "Resultado de tu medición",
        "lead": "",
        "hints": [],
        "frequency_hz": round(hz, 2) if hz else None,
        "frequency_rpm": int(round(hz * 60)) if hz else None,
        "per_minute": per_minute,
        "value_text": _value_text(hz, per_minute=per_minute) if hz else "",
        "badge": STATUS_LABELS.get(status, "") if status in ("measured", "declared") else "",
        "note": "",
        "actions": [{"action": "remeasure", "label": "Medir de nuevo"}],
        "footer": FOOTER,
    }
    result.update(fields)
    return result


def _measured(hz: float, sensor: str, chart: str, *, per_minute: bool = False) -> dict[str, Any]:
    """Resultado verde: el único con gráfica, PDF y folio."""

    return _result(
        "measured",
        frequency_hz=hz,
        per_minute=per_minute,
        sensor=sensor,
        chart=chart,
        actions=[
            {"action": "pdf", "label": "PDF y folio"},
            {"action": "remeasure", "label": "Medir de nuevo"},
        ],
    )


def _declared(hz: float, *, per_minute: bool = False, chart: str | None = None) -> dict[str, Any]:
    """Resultado azul: el celular no comprobó; queda el dato del cliente."""

    if per_minute:
        badge = "Con tus datos"
        note = (
            "El celular no alcanzó a comprobarla. Tu resultado queda con "
            "tus datos."
        )
    else:
        badge = "Con tus rpm"
        note = (
            "El micrófono no alcanzó a comprobarla. Tu resultado queda con "
            "tus rpm."
        )
    return _result(
        "declared",
        frequency_hz=hz,
        per_minute=per_minute,
        chart=chart,
        badge=badge,
        note=note,
    )


def _repeat(lead: str, hints: list[str]) -> dict[str, Any]:
    return _result(
        "repeat",
        title="Repite la medición",
        lead=lead,
        hints=hints,
    )


def moved_result() -> dict[str, Any]:
    return _repeat(
        "El celular se movió mientras medía.",
        [
            "Acuéstalo en una parte firme de la máquina.",
            "Suéltalo antes de que empiece a contar y no lo toques.",
        ],
    )


def missing_result() -> dict[str, Any]:
    """Tocó «No sé»: no se mide (Falta un dato)."""

    return _result(
        "missing",
        kicker="ANTES DE MEDIR",
        title="Falta un dato",
        lead=(
            "Sin ese dato, el celular no puede confirmar la frecuencia de "
            "tu máquina."
        ),
        hints=[
            "Búscalo en la placa del motor o en el tablero de la máquina.",
            "Si no lo encuentras, un ingeniero te ayuda por WhatsApp.",
        ],
        actions=[{"action": "answer", "label": "Regresar a la pregunta"}],
        whatsapp=True,
        footer="",
    )


def _no_reading() -> dict[str, Any]:
    return _result(
        "no_reading",
        value_text="Sin lectura",
        note=(
            "El celular no pudo confirmar la frecuencia de esta máquina. "
            "Un ingeniero la define con tus datos."
        ),
    )


def _mic_step(analysis: dict[str, Any], rpm: float) -> dict[str, Any]:
    """Ventana del micrófono: el acelerómetro no detectó la frecuencia."""

    rms = float(analysis.get("rms_ms2") or 0.0)
    if rpm > ACCEL_RPM_LIMIT:
        reason = "fast"
        title = "Tu máquina gira más rápido de lo que alcanza el acelerómetro"
        text = (
            f"Indicaste {_rpm(rpm)} rpm. El acelerómetro del celular detecta "
            f"hasta unas {ACCEL_RPM_LIMIT:,} rpm."
        )
    elif rms < LOW_VIBRATION_MS2:
        reason = "low"
        title = "El acelerómetro no alcanzó"
        text = (
            "La máquina vibra muy poco en este punto para detectar la "
            "frecuencia."
        )
    else:
        reason = "other"
        title = "El acelerómetro no alcanzó"
        text = (
            f"No encontró la frecuencia de {_rpm(rpm)} rpm en este punto "
            "de la máquina."
        )
    return {
        "step": "mic",
        "mic_reason": reason,
        "window_title": title,
        "window_text": text,
    }


def _mic_match(acoustic_hz: float | None, expected_hz: float) -> tuple[float, str] | None:
    """Si lo que oyó el micrófono corresponde a las rpm indicadas.

    Devuelve (frecuencia de giro, operación) o None. Primero se prueba lo oído
    tal cual; después sus múltiplos.
    """

    if not acoustic_hz:
        return None
    for factor, label in MIC_MULTIPLES:
        candidate = acoustic_hz * factor
        if abs(candidate - expected_hz) <= MIC_MATCH_TOLERANCE * expected_hz:
            return candidate, label
    return None


def hits_per_minute(impact_times_s: list[float]) -> float | None:
    """Golpes por minuto con la mediana del tiempo entre golpes."""

    times = sorted(float(t) for t in impact_times_s or [])
    if len(times) < 2:
        return None
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    if not gaps:
        return None
    middle = len(gaps) // 2
    median = gaps[middle] if len(gaps) % 2 else (gaps[middle - 1] + gaps[middle]) / 2
    return 60.0 / median if median > 0 else None


def _impact_rate(analysis: dict[str, Any]) -> float | None:
    """Golpes por minuto sin mínimo de golpes.

    Con 2 o más se usa la mediana del tiempo entre golpes; con uno solo, los
    golpes contados en la duración de la medición.
    """

    times = analysis.get("impact_times_s") or []
    hits = len(times) if times else int(analysis.get("impact_count") or 0)
    if hits <= 0:
        return None
    rate = hits_per_minute(times)
    if rate:
        return rate
    duration = float(analysis.get("duration_s") or ACCEL_DURATION_S["impact"])
    return hits * 60.0 / duration if duration > 0 else None


def _evaluate_impact(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    """«De golpe»: 60 s, cuenta los jalones (sin mínimo), sin micrófono."""

    declared = answers["hits_per_minute"]
    rate = _impact_rate(analysis)

    if rate and (
        declared is None
        or abs(rate - declared) <= HITS_MATCH_TOLERANCE * declared
    ):
        return _measured(rate / 60.0, "accelerometer", "impact", per_minute=True)

    if declared:
        return _declared(declared / 60.0, per_minute=True, chart="impact")

    # Solo si no se detectó ningún golpe: no hay nada que medir
    return _repeat(
        "No se detectó ningún golpe.",
        [
            "Mide mientras la máquina está golpeando.",
            "Acuesta el celular en una parte firme que reciba el golpe.",
        ],
    )


def _evaluate(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    machine = answers["machine"]

    if missing_data(answers):
        return missing_result()

    # ¿Se movió el celular?
    if analysis.get("moved"):
        return moved_result()

    if machine == "impact":
        return _evaluate_impact(analysis, answers)

    rms = float(analysis.get("rms_ms2") or 0.0)
    low_vibration = rms < LOW_VIBRATION_MS2

    # «Con bandas · Lenta»: sin rpm, el acelerómetro detecta la frecuencia
    if machine == "belts" and answers["speed"] == "slow":
        hz = analysis.get("dominant_hz")
        if hz and not low_vibration:
            return _measured(hz, "accelerometer", "accelerometer")
        return _no_reading()

    rpm = declared_rpm(answers)
    expected_hz = rpm / 60.0

    # ¿Detectó la frecuencia? Solo hasta 1,600 rpm y en las rpm indicadas
    if (
        rpm <= ACCEL_RPM_LIMIT
        and analysis.get("frequency_status") == "confirmed"
        and analysis.get("dominant_hz")
        and not low_vibration
    ):
        return _measured(analysis["dominant_hz"], "accelerometer", "accelerometer")

    mic = answers["mic"]

    # ¿Comprobó las rpm el micrófono?
    if mic == "used":
        stable = analysis.get("acoustic_stable", True) is not False
        match = _mic_match(analysis.get("acoustic_hz"), expected_hz) if stable else None
        if match:
            return _measured(match[0], "microphone", "microphone")
        return _declared(expected_hz)

    # Eligió ver el resultado sin comprobar o no se pudo usar el micrófono
    if mic in ("skipped", "denied", "failed"):
        return _declared(expected_hz)

    return _mic_step(analysis, rpm)


def evaluate(
    analysis: dict[str, Any],
    answers: dict[str, Any],
    *,
    final: bool = False,
) -> dict[str, Any]:
    """
    Decide qué sigue con las respuestas del cliente.

    final=True (PDF): nunca devuelve una ventana; si faltaba el micrófono,
    el resultado queda con las rpm del cliente.
    """

    guided = _evaluate(analysis, answers)
    if final and guided["step"] != "result":
        guided = _evaluate(analysis, {**answers, "mic": "skipped"})

    guided["summary"] = summary_text(answers)
    guided["answers_text"] = answers_text(answers)
    guided["answers_rows"] = answers_rows(answers)
    guided["answers"] = answers
    return guided
