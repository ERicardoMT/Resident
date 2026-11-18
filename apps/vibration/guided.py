"""Medición guiada: primero se pregunta, después se mide.

Las respuestas del cliente deciden con qué sensor se saca la frecuencia:

- Hasta 1,600 rpm: acelerómetro.
- Más de 1,600 rpm: micrófono (se ahorra si el acelerómetro reconoce el reflejo).
- Máquina de golpe: nivel, pico y golpes, sin frecuencia.
- Si no sabe: lectura sin comprobar ("Por confirmar").

`evaluate()` recibe el análisis del acelerómetro (y del micrófono, si se usó)
junto con las respuestas, y devuelve qué sigue: una ventana (micrófono o la
pregunta de bandas) o el resultado con su etiqueta. Pantalla y PDF usan esta
misma función, así que siempre dicen lo mismo.
"""

from __future__ import annotations

from typing import Any

# Lo que alcanza a leer el acelerómetro del celular (unas 1,600 rpm)
ACCEL_RPM_LIMIT = 1600

# Menos de esto, el acelerómetro no alcanza a leer la frecuencia
LOW_VIBRATION_MS2 = 0.30

# El micrófono confirma si oye las rpm indicadas dentro de ±4 %
MIC_MATCH_TOLERANCE = 0.04

# Un pico "más lento que el motor" está al menos 5 % abajo
SLOWER_PEAK_RATIO = 0.95

# Frecuencias bajas: el aviso para que el ingeniero revise el caso
LOW_FREQUENCY_HZ = 25.0

# Debajo de esto el pico del acelerómetro se confunde con el movimiento de la
# mano o el vaivén de la máquina. En una máquina de más de 1,600 rpm no
# confirma por reflejo ni abre la pregunta de bandas: pasa al micrófono.
MIN_RELIABLE_PEAK_HZ = 4.0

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

MACHINE_KEYS = {item["key"] for item in MACHINE_TYPES}
SPEEDS = {"slow", "fast", "unknown"}
BELTS_ANSWERS = {"yes", "no"}
MIC_STATES = {"not_needed", "used", "skipped", "denied", "failed"}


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
def normalize_answers(raw: Any) -> dict[str, Any] | None:
    """Valida las respuestas que manda el navegador. None si no hay."""

    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise ValueError("Las respuestas de la máquina no son válidas.")

    machine = raw.get("machine")
    if machine not in MACHINE_KEYS:
        raise ValueError("Elige cómo trabaja tu máquina.")

    rpm = raw.get("rpm")
    if rpm in ("", None):
        rpm = None
    else:
        try:
            rpm = float(rpm)
        except (TypeError, ValueError) as exc:
            raise ValueError("Las rpm deben ser un número.") from exc
        if not MIN_RPM <= rpm <= MAX_RPM:
            raise ValueError(
                f"Las rpm deben estar entre {MIN_RPM:,} y {MAX_RPM:,}."
            )

    speed = raw.get("speed") or None
    if speed is not None and speed not in SPEEDS:
        raise ValueError("La velocidad indicada no es válida.")

    belts = raw.get("belts") or None
    if belts is not None and belts not in BELTS_ANSWERS:
        raise ValueError("La respuesta de bandas no es válida.")

    mic = raw.get("mic") or "not_needed"
    if mic not in MIC_STATES:
        raise ValueError("El estado del micrófono no es válido.")

    # Solo se conserva lo que aplica a la opción elegida
    if machine in ("impact", "unknown"):
        rpm = None
        speed = None
    if machine == "belts":
        if speed != "fast":
            rpm = None
    else:
        speed = None
    if machine != "direct":
        belts = None

    if machine == "belts" and speed == "fast" and rpm is None:
        raise ValueError(
            "Indica las rpm de la máquina o elige «No sé» en la velocidad."
        )

    return {
        "machine": machine,
        "rpm": rpm,
        "speed": speed,
        "belts": belts,
        "mic": mic,
    }


def declared_rpm(answers: dict[str, Any] | None) -> float | None:
    """Las rpm que indicó el cliente, si las dio."""

    if not answers:
        return None
    if answers["machine"] in ("direct", "variable"):
        return answers["rpm"]
    if answers["machine"] == "belts" and answers["speed"] == "fast":
        return answers["rpm"]
    return None


def _rpm(value: float) -> str:
    return f"{int(round(value)):,}"


def _hz(value: float) -> str:
    return f"{value:.1f}"


def _ms2(value: float) -> str:
    return f"{value:.2f}"


def summary_text(answers: dict[str, Any]) -> str:
    """El renglón que resume las respuestas («Motor directo · 3,450 rpm»)."""

    machine = answers["machine"]
    rpm = answers["rpm"]

    if machine == "direct":
        return "Motor directo · " + (_rpm(rpm) + " rpm" if rpm else "rpm sin dato")
    if machine == "variable":
        return "Velocidad variable · " + (_rpm(rpm) + " rpm" if rpm else "rpm sin dato")
    if machine == "belts":
        if answers["speed"] == "slow":
            return "Con bandas · menos de 1,600 rpm"
        if answers["speed"] == "fast" and rpm:
            return "Con bandas · " + _rpm(rpm) + " rpm"
        return "Con bandas · velocidad sin dato"
    if machine == "impact":
        return "De golpe"
    return "Otra o no sé"


def answers_text(answers: dict[str, Any]) -> str:
    """Las respuestas completas, para el PDF del ingeniero."""

    titles = {item["key"]: item["title"] for item in MACHINE_TYPES}
    machine = answers["machine"]
    rpm = answers["rpm"]
    parts = [titles[machine]]

    if machine == "direct":
        parts.append(
            f"rpm de placa: {_rpm(rpm)}" if rpm else "rpm de placa: no la encontró"
        )
        if answers["belts"] == "yes":
            parts.append("después indicó que sí tiene bandas, poleas o pistones")
        elif answers["belts"] == "no":
            parts.append("después indicó que es directa")
    elif machine == "variable":
        parts.append(f"rpm de trabajo: {_rpm(rpm)}" if rpm else "rpm de trabajo: no sabe")
    elif machine == "belts":
        speed = answers["speed"]
        if speed == "slow":
            parts.append("lenta, menos de 1,600 rpm")
        elif speed == "fast":
            parts.append(f"rápida, {_rpm(rpm)} rpm" if rpm else "rápida, rpm sin dato")
        else:
            parts.append("velocidad: no sabe")

    return " · ".join(parts)


# =====================================================
# Evaluación
# =====================================================
def _line(kind: str, label: str, text: str) -> dict[str, str]:
    """Un renglón de «Cómo la comprobamos». kind: info | ok | fail."""

    return {"kind": kind, "label": label, "text": text}


def _declared_line(answers: dict[str, Any], rpm: float | None) -> dict[str, str]:
    machine = answers["machine"]
    if machine == "direct":
        return _line("info", "Tú indicaste:", f"{_rpm(rpm)} rpm (placa del motor).")
    if machine == "variable":
        return _line("info", "Tú indicaste:", f"{_rpm(rpm)} rpm (rpm de trabajo).")
    if answers["speed"] == "slow":
        return _line(
            "info",
            "Tú indicaste:",
            "gira a menos de 1,600 rpm (con bandas, poleas o pistones).",
        )
    return _line(
        "info",
        "Tú indicaste:",
        f"{_rpm(rpm)} rpm de la máquina (con bandas, poleas o pistones).",
    )


def _accel_line(analysis: dict[str, Any], rpm: float) -> dict[str, str]:
    """Qué leyó el acelerómetro cuando no confirmó las rpm indicadas."""

    rms = float(analysis.get("rms_ms2") or 0.0)
    peak_hz = analysis.get("accel_peak_hz")
    expected_hz = rpm / 60.0

    if rms < LOW_VIBRATION_MS2:
        return _line(
            "fail",
            "Acelerómetro:",
            f"vibración muy baja ({_ms2(rms)} m/s²), no alcanza a leer la frecuencia.",
        )
    if (
        peak_hz
        and peak_hz < SLOWER_PEAK_RATIO * expected_hz
        and not _unreliable_peak(peak_hz, rpm)
    ):
        return _line(
            "info",
            "Acelerómetro:",
            f"hay una vibración fuerte más lenta, en {_hz(peak_hz)} Hz "
            f"({_rpm(peak_hz * 60)} rpm). Para elegir soporte, el ingeniero "
            "toma la más baja.",
        )
    if rpm > ACCEL_RPM_LIMIT:
        return _line(
            "info",
            "Acelerómetro:",
            "tu máquina gira más rápido de lo que alcanza a leer "
            f"(unas {ACCEL_RPM_LIMIT:,} rpm).",
        )
    if peak_hz:
        return _line(
            "info",
            "Acelerómetro:",
            f"el pico está en {_hz(peak_hz)} Hz, no en las rpm que indicaste.",
        )
    return _line("info", "Acelerómetro:", "no encontró una frecuencia clara.")


def _unreliable_peak(peak_hz: float | None, rpm: float | None) -> bool:
    """Pico de menos de 4 Hz en una máquina de más de 1,600 rpm."""

    return bool(
        peak_hz
        and rpm
        and rpm > ACCEL_RPM_LIMIT
        and peak_hz < MIN_RELIABLE_PEAK_HZ
    )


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


def _result(
    status: str,
    *,
    frequency_hz: float | None,
    caption: str = "",
    lines: list[dict[str, str]],
    lines_title: str = "Cómo la comprobamos",
    action: str = "pdf",
    action_label: str = "PDF y folio",
    secondary_action: str = "",
    secondary_label: str = "",
    advice: str = "",
) -> dict[str, Any]:
    # Botón secundario por defecto: el que no es el principal
    if not secondary_action:
        if action == "pdf":
            secondary_action, secondary_label = "remeasure", "Medir de nuevo"
        else:
            secondary_action, secondary_label = "pdf", "PDF y folio"
    return {
        "step": "result",
        "status": status,
        "frequency_hz": round(frequency_hz, 1) if frequency_hz else None,
        "frequency_rpm": (
            int(round(frequency_hz * 60)) if frequency_hz else None
        ),
        "frequency_caption": caption,
        "lines_title": lines_title,
        "lines": lines,
        "action": action,
        "action_label": action_label,
        "secondary_action": secondary_action,
        "secondary_label": secondary_label,
        "advice": advice,
    }


def _low_frequency_advice(hz: float | None) -> str:
    if hz and hz < LOW_FREQUENCY_HZ:
        return (
            "Tu equipo vibra en frecuencia baja. Guarda tu folio y escríbenos: "
            "nuestro equipo revisa tu caso contigo."
        )
    return ""


REPEAT_HINT = _line(
    "info",
    "",
    "Repite en silencio o genera tu PDF: un ingeniero de INAHER lo revisa.",
)


def _evaluate(analysis: dict[str, Any], answers: dict[str, Any]) -> dict[str, Any]:
    machine = answers["machine"]
    rpm = declared_rpm(answers)
    rms = float(analysis.get("rms_ms2") or 0.0)
    low_vibration = rms < LOW_VIBRATION_MS2
    peak_hz = analysis.get("accel_peak_hz")

    # ---- De golpe: nivel, pico y golpes, sin frecuencia (3.4) ----
    if machine == "impact":
        hits = int(analysis.get("impact_count") or 0)
        if hits == 0:
            return _result(
                "pending",
                frequency_hz=None,
                caption="No aplica: máquina de golpe",
                lines_title="Qué leyó el celular",
                lines=[
                    _line(
                        "fail",
                        "",
                        "No detectamos golpes durante la medición.",
                    ),
                    _line(
                        "info",
                        "",
                        "Repite mientras la máquina está golpeando.",
                    ),
                ],
                action="remeasure",
                action_label="Medir de nuevo",
            )
        return _result(
            "impact",
            frequency_hz=None,
            caption="No aplica: máquina de golpe",
            lines_title="Qué leyó el celular",
            lines=[
                _line(
                    "info",
                    "Acelerómetro:",
                    f"pico de {_ms2(float(analysis.get('peak_ms2') or 0))} m/s² "
                    f"y {hits} {'golpe' if hits == 1 else 'golpes'} en la medición.",
                ),
                _line(
                    "info",
                    "",
                    "En una máquina de golpe no se calcula frecuencia: "
                    "cuentan el pico y los golpes.",
                ),
                _line(
                    "info",
                    "",
                    "Genera tu PDF: un ingeniero de INAHER revisa tu caso.",
                ),
            ],
        )

    # ---- Con bandas y lenta: la lee el acelerómetro directo (3.3) ----
    if machine == "belts" and answers["speed"] == "slow":
        declared = _declared_line(answers, None)
        if low_vibration:
            return _result(
                "pending",
                frequency_hz=None,
                caption="Todavía sin frecuencia",
                lines_title="Qué leyó el celular",
                lines=[
                    declared,
                    _line(
                        "fail",
                        "La vibración es muy baja",
                        f"({_ms2(rms)} m/s²): el acelerómetro no alcanza a leer "
                        "la frecuencia.",
                    ),
                    _line(
                        "info",
                        "",
                        "Apoya el celular más cerca de la base o del cabezal y "
                        "repite con la máquina trabajando.",
                    ),
                ],
                action="remeasure",
                action_label="Medir de nuevo",
            )
        hz = analysis.get("dominant_hz")
        if hz:
            return _result(
                "accel",
                frequency_hz=hz,
                lines=[
                    declared,
                    _line(
                        "ok",
                        "Acelerómetro:",
                        f"{_hz(hz)} Hz con vibración clara ({_ms2(rms)} m/s²).",
                    ),
                    _line(
                        "info",
                        "",
                        "No hizo falta el micrófono: a esa velocidad el "
                        "acelerómetro lee directo.",
                    ),
                ],
                advice=_low_frequency_advice(hz),
            )
        return _result(
            "pending",
            frequency_hz=None,
            caption="Todavía sin frecuencia",
            lines_title="Qué leyó el celular",
            lines=[
                declared,
                _line("fail", "Acelerómetro:", "no encontró una frecuencia clara."),
                _line(
                    "info",
                    "",
                    "Apoya el celular más cerca de la base o del cabezal y "
                    "repite con la máquina trabajando.",
                ),
            ],
            action="remeasure",
            action_label="Medir de nuevo",
        )

    # ---- Sin rpm: lectura sin comprobar, se pide el dato (4.3) ----
    if rpm is None:
        secondary_action = secondary_label = ""
        if machine == "belts":
            reading = (
                f"{_hz(peak_hz)} Hz. Vale si la máquina gira a menos de 1,600 rpm; "
                "si gira más rápido, es un reflejo."
                if peak_hz
                else "sin una frecuencia clara."
            )
            ask = (
                "Indica a qué velocidad gira tu máquina y la comprobamos con "
                "esta misma medición."
            )
            action, action_label = "speed", "Indicar la velocidad"
        else:
            reading = (
                f"{_hz(peak_hz)} Hz. Si tu máquina gira a más de 1,600 rpm, "
                "puede ser un reflejo."
                if peak_hz
                else "sin una frecuencia clara."
            )
            if machine == "unknown":
                # Una máquina que no gira no tiene qué contestar: el PDF va
                # primero y cambiar la respuesta queda como opción.
                ask = (
                    "Genera tu PDF: un ingeniero de INAHER revisa tu caso. Si "
                    "sabes cómo se mueve, cambia tu respuesta y la comprobamos "
                    "con esta misma medición."
                )
                action, action_label = "pdf", "PDF y folio"
                secondary_action, secondary_label = "answer", "Cambiar respuesta"
            else:
                ask = "Indica las rpm y la comprobamos con esta misma medición."
                action, action_label = "rpm", "Indicar las rpm"

        if low_vibration:
            # Debajo de 0.30 m/s² el ruido da lecturas falsas: no se muestran
            reading_line = _line(
                "fail",
                "La vibración es muy baja",
                f"({_ms2(rms)} m/s²): el acelerómetro no alcanza a leer la "
                "frecuencia.",
            )
        else:
            reading_line = _line("info", "Lectura del acelerómetro:", reading)

        return _result(
            "pending",
            frequency_hz=None,
            caption="Todavía sin frecuencia",
            lines_title="Qué leyó el celular",
            lines=[
                reading_line,
                _line("info", "", ask),
            ],
            action=action,
            action_label=action_label,
            secondary_action=secondary_action,
            secondary_label=secondary_label,
        )

    # ---- Con rpm indicadas ----
    expected_hz = rpm / 60.0
    declared = _declared_line(answers, rpm)
    status = analysis.get("frequency_status")
    if status == "aliased_confirmed" and _unreliable_peak(
        analysis.get("accel_matched_hz") or peak_hz, rpm
    ):
        status = None

    # El acelerómetro las reconoce (directo o por su reflejo): 3.2
    if status in ("confirmed", "aliased_confirmed") and not low_vibration:
        if status == "aliased_confirmed":
            matched = analysis.get("accel_matched_hz") or peak_hz or 0.0
            accel = _line(
                "ok",
                "Acelerómetro:",
                f"el pico de {_hz(matched)} Hz es el reflejo de {_hz(expected_hz)} Hz "
                "por el límite del celular. Coincide.",
            )
            hz = expected_hz
            mic_note = "No hizo falta el micrófono."
        else:
            hz = analysis.get("dominant_hz") or expected_hz
            accel = _line(
                "ok",
                "Acelerómetro:",
                f"{_hz(hz)} Hz con vibración clara ({_ms2(rms)} m/s²). Coincide.",
            )
            mic_note = (
                "No hizo falta el micrófono: a esa velocidad el acelerómetro "
                "lee directo."
            )
        return _result(
            "confirmed",
            frequency_hz=hz,
            lines=[declared, accel, _line("info", "", mic_note)],
            advice=_low_frequency_advice(hz),
        )

    mic = answers["mic"]

    # Ya se midió con el micrófono: 3.1, 4.1 o 4.2
    if mic == "used":
        acoustic_hz = analysis.get("acoustic_hz")
        stable = analysis.get("acoustic_stable", True) is not False
        match = _mic_match(acoustic_hz, expected_hz) if stable else None
        if match:
            hz, operation = match
            harmonics = int(analysis.get("acoustic_harmonics") or 0)
            heard = f"{_hz(acoustic_hz)} Hz con {harmonics} armónicos"
            if operation:
                heard += f"; {_hz(acoustic_hz)} {operation} = {_hz(hz)} Hz"
            return _result(
                "confirmed",
                frequency_hz=hz,
                lines=[
                    declared,
                    _line("ok", "Micrófono:", f"{heard}. Coincide."),
                    _accel_line(analysis, rpm),
                ],
                advice=_low_frequency_advice(hz),
            )
        if acoustic_hz and stable:
            reason = (
                f"el micrófono oyó {_hz(acoustic_hz)} Hz, que no corresponde a "
                "esas rpm."
            )
        else:
            reason = (
                "el sonido cambió durante la medición (música, voces u otra "
                "máquina)."
            )
        return _pending_declared(analysis, answers, rpm, declared, reason)

    # Eligió ver el resultado sin micrófono o no se pudo usar
    if mic in ("skipped", "denied", "failed"):
        reason = {
            "skipped": "elegiste ver el resultado sin el micrófono.",
            "denied": "el navegador no dio permiso de micrófono.",
            "failed": "no se grabó el sonido. Intenta de nuevo.",
        }[mic]
        return _pending_declared(analysis, answers, rpm, declared, reason)

    # ---- Falta comprobar: qué ventana sale ----
    slower_peak = bool(
        not low_vibration
        and peak_hz
        and peak_hz < SLOWER_PEAK_RATIO * expected_hz
        and not _unreliable_peak(peak_hz, rpm)
    )

    # 2.3: motor directo con una vibración fuerte más lenta que el motor.
    # Va primero: un compresor con motor de 1,750 rpm cae aquí.
    if machine == "direct" and slower_peak:
        if answers["belts"] is None:
            return {
                "step": "belts_question",
                "reading_hz": peak_hz,
                "reading_rpm": int(round(peak_hz * 60)),
                "motor_rpm": int(round(rpm)),
            }
        if answers["belts"] == "yes":
            # Variante de 3.3: la vibración la genera la parte lenta
            return _result(
                "accel",
                frequency_hz=peak_hz,
                lines=[
                    declared,
                    _line(
                        "ok",
                        "Acelerómetro:",
                        f"{_hz(peak_hz)} Hz con vibración clara ({_ms2(rms)} m/s²).",
                    ),
                    _line(
                        "info",
                        "",
                        f"Es más lenta que el motor ({_rpm(rpm)} rpm): la vibración "
                        "la genera la parte lenta de la máquina.",
                    ),
                ],
                advice=_low_frequency_advice(peak_hz),
            )

    # 2.1: más rápida de lo que lee el acelerómetro
    if rpm > ACCEL_RPM_LIMIT:
        return _mic_step(
            "fast",
            "Tu máquina gira más rápido de lo que alcanza el acelerómetro",
            f"Indicaste {_rpm(rpm)} rpm. El acelerómetro del celular lee hasta "
            f"unas {ACCEL_RPM_LIMIT:,} rpm.",
        )

    # 2.2: dentro del límite, pero vibra muy poco
    if low_vibration:
        return _mic_step(
            "low",
            "La vibración es muy baja",
            f"El acelerómetro midió {_ms2(rms)} m/s². Con tan poca vibración "
            "no alcanza a leer la frecuencia.",
        )

    # Tercer caso: vibración fuerte en otra frecuencia
    if peak_hz:
        text = f"Indicaste {_rpm(rpm)} rpm y el pico está en {_hz(peak_hz)} Hz."
    else:
        text = f"Indicaste {_rpm(rpm)} rpm y no apareció una frecuencia clara."
    return _mic_step("other", "El acelerómetro encontró otra frecuencia", text)


def _mic_step(reason: str, title: str, text: str) -> dict[str, Any]:
    return {
        "step": "mic",
        "mic_reason": reason,
        "window_title": title,
        "window_text": text,
    }


def _pending_declared(
    analysis: dict[str, Any],
    answers: dict[str, Any],
    rpm: float,
    declared: dict[str, str],
    reason: str,
) -> dict[str, Any]:
    """4.1 y 4.2: rpm indicadas que no se pudieron comprobar."""

    used_mic = answers["mic"] == "used"
    return _result(
        "pending",
        frequency_hz=rpm / 60.0,
        caption="Según lo que indicaste, sin comprobar",
        lines_title="Qué leyó el celular",
        lines=[
            declared,
            _line("fail", "No se pudo comprobar:", reason),
            _accel_line(analysis, rpm),
            REPEAT_HINT,
        ],
        action="mic",
        action_label="Repetir en silencio" if used_mic else "Comprobar con micrófono",
    )


def evaluate(
    analysis: dict[str, Any],
    answers: dict[str, Any],
    *,
    final: bool = False,
) -> dict[str, Any]:
    """
    Decide qué sigue con las respuestas del cliente.

    final=True (PDF): nunca devuelve una ventana; si faltaba comprobar con
    el micrófono, el resultado sale «Por confirmar».
    """

    guided = _evaluate(analysis, answers)
    if final and guided["step"] != "result":
        guided = _evaluate(analysis, {**answers, "mic": "skipped"})

    guided["summary"] = summary_text(answers)
    guided["answers_text"] = answers_text(answers)
    rpm = declared_rpm(answers)
    # «El celular mide el nivel hasta 27 Hz…» en máquinas rápidas
    guided["level_note"] = bool(rpm and rpm > ACCEL_RPM_LIMIT)
    guided["answers"] = answers
    return guided


STATUS_LABELS = {
    "confirmed": "Confirmada",
    "accel": "Medida con el acelerómetro",
    "impact": "Medición de golpes",
    "pending": "Por confirmar",
}
