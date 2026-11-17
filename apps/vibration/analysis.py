"""Módulo de análisis de vibraciones para SMAV.

Delega el procesamiento digital de señales al motor en apps.vibration.dsp,
conforme a la Sección 7 del Libro Maestro de SMAV.
"""

from __future__ import annotations

from typing import Any, Sequence

from .dsp import process_vibration_samples
from .guided import declared_rpm, evaluate


def analyze_samples(
    samples: Sequence[dict[str, Any]],
    rpm_placa: float | int | None = None,
    gravity_included: bool = False,
    user_agent: str = "",
    audio_pcm16: str | None = None,
    audio_sample_rate: int | None = None,
    guided: dict[str, Any] | None = None,
    final: bool = False,
) -> dict[str, Any]:
    """
    Procesa muestras de acelerómetro ({t, x, y, z}) mediante remuestreo uniforme,
    filtrado Butterworth 2 Hz - 0.45*fs, espectro Welch, factor de cresta,
    resolución de alias con RPM de placa y, si llega audio, la frecuencia
    por micrófono como resultado aparte (Sección 7.5).

    Con `guided` (respuestas de la medición guiada) agrega "guided": qué
    sigue y, al final, el resultado con su etiqueta.
    """
    # Medición guiada: las rpm que indicó el cliente son las que se comprueban
    if guided:
        rpm_placa = declared_rpm(guided)

    result = process_vibration_samples(
        samples=samples,
        rpm_placa=rpm_placa,
        gravity_included=gravity_included,
        user_agent=user_agent,
        audio_pcm16=audio_pcm16,
        audio_sample_rate=audio_sample_rate,
    )

    if not guided:
        return result

    outcome = evaluate(result, guided, final=final)
    result["guided"] = outcome

    # La frecuencia que se guarda y se imprime es la del resultado guiado:
    # solo cuenta si quedó confirmada o medida con el acelerómetro.
    if outcome["step"] == "result":
        hz = (
            outcome["frequency_hz"]
            if outcome["status"] in ("confirmed", "accel")
            else None
        )
        result["dominant_hz"] = hz
        result["dominant_rpm"] = outcome["frequency_rpm"] if hz else None
        result["rpm"] = result["dominant_rpm"] or 0.0

    return result
