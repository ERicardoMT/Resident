"""Medición guiada: primero se pregunta, después se mide.

Flujo de las pantallas (versión final del 24 de noviembre de 2026), el mismo
camino para las 5 opciones:

1. Elige su máquina · 2. Contesta la pregunta (rpm, velocidad o golpes).
   Si tocó «No sé» también se mide (en «De golpe» el celular cuenta los
   golpes).
3. Listo para medir · 4. Acelerómetro (30 s; 60 s en «De golpe» y en «Otra»).
   - ¿Se movió el celular? → «Repite la medición».
   - ¿Detectó la frecuencia? → «Medida con el celular» (verde) → PDF y folio.
   - Si no: ¿dio sus rpm? → 5. Micrófono 15 s en silencio.
       ¿Comprobó las rpm? → verde; si no → «Con tus rpm» (azul).
     Si no dio rpm («Lenta» sin pico claro) → «Sin lectura».
   - «No sé»: micrófono 15 s y el acelerómetro confirma lo que oyó (aunque la
     máquina gire más rápido de lo que alcanza). ¿Coinciden? → verde; si no,
     o sin micrófono → «Sin lectura».
   - El límite del acelerómetro sale de las lecturas por segundo de cada
     celular (unas 1,600 rpm a 60 lecturas).

`evaluate()` recibe el análisis del acelerómetro (y del micrófono, si se usó)
junto con las respuestas, y devuelve qué sigue: la ventana del micrófono o el
resultado. Pantalla y PDF usan esta misma función, así que siempre dicen lo
mismo. Solo el resultado verde tiene PDF.
"""

from __future__ import annotations

from typing import Any

# Lo que alcanza a leer el acelerómetro del celular: 0.45 de sus lecturas
# por segundo. Casi todos los navegadores dan 60 (unas 1,600 rpm); si el
# celular da más, el límite sube (100 lecturas: unas 2,700 rpm).
ACCEL_RPM_LIMIT = 1600
ACCEL_LIMIT_FRACTION = 0.45

# Menos de esto, el acelerómetro no alcanza a leer la frecuencia
LOW_VIBRATION_MS2 = 0.30

# El micrófono confirma si oye las rpm indicadas dentro de ±4 %
MIC_MATCH_TOLERANCE = 0.04

# «De golpe»: tolerancia contra los golpes por minuto que dio el cliente
HITS_MATCH_TOLERANCE = 0.10
# Con menos golpes contados no hay ritmo que medir (con 1 golpe no hay
# intervalo y con 2 solo uno): no sale verde ni PDF
MIN_HITS_COUNTED = 3
MIN_HITS_PER_MINUTE = 1
MAX_HITS_PER_MINUTE = 2000

# Duración del acelerómetro por opción (s)
ACCEL_DURATION_S = {
    "direct": 30,
    "variable": 30,
    "belts": 30,
    "impact": 60,
    "unknown": 60,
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
            "chillers",
            "inyectoras de plástico",
            "dobladoras",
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

# Opciones que preguntan rpm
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


def rpm_unknown(answers: dict[str, Any]) -> bool:
    """Tocó «No sé» en las rpm o la velocidad: el micrófono propone la
    velocidad y el acelerómetro la confirma."""

    machine = answers["machine"]
    if machine in RPM_MACHINES:
        return answers["rpm"] is None
    if machine == "belts":
        return answers["speed"] not in ("slow", "fast")
    return False


def accel_rpm_limit(analysis: dict[str, Any]) -> float:
    """Hasta cuántas rpm lee directo el acelerómetro de este celular."""

    fs = float(analysis.get("sample_rate_hz") or 0.0)
    if fs <= 0:
        return float(ACCEL_RPM_LIMIT)
    return ACCEL_LIMIT_FRACTION * fs * 60.0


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
    if rpm_unknown(answers):
        return [first, "Micrófono · 15 s en silencio · confirma la velocidad"]
    rpm = declared_rpm(answers)
    if rpm and rpm > ACCEL_RPM_LIMIT:
        return [first, "Micrófono · 15 s en silencio · comprueba las rpm"]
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
}


def _value_text(hz: float, *, per_minute: bool) -> str:
    if per_minute:
        # Dos decimales: 10 golpes por minuto son 0.17 Hz, no «0.2 Hz»
        return f"{hz:.2f} Hz · {_rpm(hz * 60)} por minuto"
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


# Más de esta fracción de la medición sin datos del sensor (el navegador se
# pausó: otra app encima, pantalla apagada, celular muy ocupado) = repetir
MAX_DATA_GAP_FRACTION = 0.15


def gaps_result() -> dict[str, Any]:
    return _repeat(
        "El celular dejó de mandar datos del sensor mientras medía.",
        [
            "No cambies de app ni apagues la pantalla durante la medición.",
            "Cierra las apps que no uses y vuelve a medir.",
        ],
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


def _mic_step(analysis: dict[str, Any], rpm: float | None) -> dict[str, Any]:
    """Ventana del micrófono: el acelerómetro no detectó la frecuencia (o
    no se sabe la velocidad y hay que confirmarla)."""

    rms = float(analysis.get("rms_ms2") or 0.0)
    limit = accel_rpm_limit(analysis)
    if rpm is None:
        reason = "unknown"
        title = "Falta confirmar la velocidad"
        text = (
            "Sin tus rpm, el micrófono escucha la máquina y el acelerómetro "
            "confirma a qué velocidad gira."
        )
    elif rpm > limit:
        reason = "fast"
        title = "Tu máquina gira más rápido de lo que alcanza el acelerómetro"
        text = (
            f"Indicaste {_rpm(rpm)} rpm. El acelerómetro de este celular "
            f"detecta hasta unas {_rpm(round(limit, -2))} rpm."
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


# «No sé»: el micrófono propone la velocidad y el acelerómetro la confirma.
# Arriba de su límite el acelerómetro ve la vibración en otra frecuencia
# (reflejada), pero en dónde la ve se calcula exacto con sus lecturas por
# segundo. Solo cuenta si los dos sensores coinciden:
# - abajo de 0.5*fs (lo ve directo) basta con que coincida el giro (1x);
# - más arriba, o si el giro es f0/2, tienen que coincidir el giro y su
#   doble o triple en picos distintos, para que una coincidencia casual no
#   dé un número;
# - y la vibración más fuerte del acelerómetro tiene que ser el giro, su
#   doble o su triple: si siente otra cosa, el micrófono oyó otra máquina.
CROSS_SUBHARMONICS = (1, 2)         # el giro puede ser f0 o f0/2
CROSS_HARMONICS = (2, 3)            # 2x y 3x del giro
CROSS_TOLERANCE_HZ = 0.2
CROSS_TOLERANCE_REL = 0.005         # la máquina varía un poco entre fases
CROSS_DIRECT_FRACTION = 0.50
CROSS_MIN_SEEN_HZ = 2.0             # abajo de 2 Hz el acelerómetro no ve


def _seen_by_accelerometer(freq_hz: float, fs: float) -> float:
    """En qué frecuencia ve el acelerómetro una vibración de freq_hz."""

    return abs(freq_hz - round(freq_hz / fs) * fs)


def cross_check(analysis: dict[str, Any]) -> tuple[str, float | None]:
    """Velocidad de giro confirmada por los dos sensores.

    Devuelve ("match", hz), ("ambiguous", None) si dos velocidades explican
    igual de bien lo medido, o ("none", None).
    """

    fs = float(analysis.get("sample_rate_hz") or 0.0)
    f0 = analysis.get("acoustic_hz")
    peaks = [float(p) for p in analysis.get("accel_peaks_hz") or []]
    if fs <= 0 or not f0 or not peaks or analysis.get("acoustic_stable") is False:
        return "none", None

    def peak_for(freq_hz: float) -> int | None:
        """El pico del acelerómetro donde debe verse freq_hz (o None)."""
        seen = _seen_by_accelerometer(freq_hz, fs)
        if seen < CROSS_MIN_SEEN_HZ:
            return None
        tolerance = CROSS_TOLERANCE_HZ + CROSS_TOLERANCE_REL * freq_hz
        best = min(range(len(peaks)), key=lambda i: abs(peaks[i] - seen))
        return best if abs(peaks[best] - seen) <= tolerance else None

    scores: dict[float, int] = {}
    for n in CROSS_SUBHARMONICS:
        candidate = float(f0) / n
        first = peak_for(candidate)
        if first is None:
            continue
        used = {first}
        for k in CROSS_HARMONICS:
            other = peak_for(k * candidate)
            if other is not None and other not in used:
                used.add(other)
        # Una sola coincidencia basta solo para lo que oyó el micrófono (f0)
        # y si el acelerómetro lo ve directo (sin reflejo)
        direct = n == 1 and candidate <= CROSS_DIRECT_FRACTION * fs
        needed = 1 if direct else 2
        # peaks[0] es la vibración más fuerte del acelerómetro
        if len(used) >= needed and 0 in used:
            scores[candidate] = len(used)

    if not scores:
        return "none", None
    best = max(scores.values())
    winners = [c for c, score in scores.items() if score == best]
    if len(winners) > 1:
        return "ambiguous", None
    return "match", winners[0]


def _evaluate_rpm_unknown(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    """«No sé»: el acelerómetro y el micrófono confirman la velocidad."""

    rms = float(analysis.get("rms_ms2") or 0.0)
    if rms < LOW_VIBRATION_MS2 or not analysis.get("accel_peaks_hz"):
        # Sin vibración que medir no hay nada que confirmar
        return _no_reading()

    mic = answers["mic"]
    if mic == "not_needed":
        return _mic_step(analysis, None)

    # Solo hay número si los dos sensores coinciden. Sin micrófono, o si no
    # oyó la máquina, no: el acelerómetro solo no distingue una máquina lenta
    # de una rápida que ve reflejada (3,022 rpm se ve igual que 566 rpm).
    if mic == "used":
        outcome, hz = cross_check(analysis)
        if outcome == "match":
            return _measured(hz, "microphone", "microphone")
    return _no_reading()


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
    """Golpes por minuto con la mediana del tiempo entre golpes.

    None si se contaron menos de MIN_HITS_COUNTED golpes.
    """

    times = analysis.get("impact_times_s") or []
    if len(times) < MIN_HITS_COUNTED:
        return None
    return hits_per_minute(times)


def _evaluate_impact(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    """«De golpe»: 60 s, cuenta los jalones (mínimo 3), sin micrófono."""

    declared = answers["hits_per_minute"]
    rate = _impact_rate(analysis)

    if rate and (
        declared is None
        or abs(rate - declared) <= HITS_MATCH_TOLERANCE * declared
    ):
        return _measured(rate / 60.0, "accelerometer", "impact", per_minute=True)

    if declared:
        return _declared(declared / 60.0, per_minute=True, chart="impact")

    # Menos de 3 golpes y sin dato del cliente: no hay ritmo que medir
    return _repeat(
        "Se detectaron menos de 3 golpes.",
        [
            "Mide mientras la máquina está golpeando.",
            "Acuesta el celular en una parte firme que reciba el golpe.",
        ],
    )


def _evaluate(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    machine = answers["machine"]

    # ¿Faltaron datos? Una pausa larga del navegador arruina la medición (y
    # al rellenarla parece que el celular se movió): se revisa primero
    duration = float(analysis.get("duration_s") or 0.0)
    gap = float(analysis.get("data_gap_s") or 0.0)
    if duration > 0 and gap > MAX_DATA_GAP_FRACTION * duration:
        return gaps_result()

    # ¿Se movió el celular?
    if analysis.get("moved"):
        return moved_result()

    if machine == "impact":
        return _evaluate_impact(analysis, answers)

    rms = float(analysis.get("rms_ms2") or 0.0)
    low_vibration = rms < LOW_VIBRATION_MS2

    if rpm_unknown(answers):
        return _evaluate_rpm_unknown(analysis, answers)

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
        rpm <= accel_rpm_limit(analysis)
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
