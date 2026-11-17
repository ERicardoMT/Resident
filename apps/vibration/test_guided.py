"""Pruebas de la medición guiada (propuesta del 12 de noviembre de 2026).

Cada prueba corresponde a una pantalla del documento «Medición guiada ·
Cómo quedarían las pantallas». Las señales son sintéticas: senos a 60 Hz de
muestreo, como las del acelerómetro de un celular.
"""

import numpy as np
import pytest

from apps.vibration.analysis import analyze_samples
from apps.vibration.guided import MACHINE_TYPES, evaluate, normalize_answers
from apps.vibration.test_dsp import generate_samples, synthetic_audio

FS = 60.0


def accel(freq_hz, amp, seconds=10.0, noise=0.01, seed=1, impulses_every_s=None):
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1.0 / FS)
    x = amp * np.sin(2 * np.pi * freq_hz * t) + noise * rng.normal(size=t.size)
    if impulses_every_s:
        step = int(impulses_every_s * FS)
        x[step // 2::step] += 12.0
    return generate_samples(t, x)


def run(samples, **answers):
    answers.setdefault("mic", "not_needed")
    guided = normalize_answers(answers)
    return analyze_samples(samples=samples, guided=guided)


def run_with_audio(samples, tones, **answers):
    answers["mic"] = "used"
    guided = normalize_answers(answers)
    return analyze_samples(
        samples=samples,
        guided=guided,
        audio_pcm16=synthetic_audio(tones),
        audio_sample_rate=48000,
    )


# ---------------------------------------------------------------
# Opciones
# ---------------------------------------------------------------
def test_36_machines_each_in_one_option():
    machines = [m.casefold() for item in MACHINE_TYPES for m in item["examples"]]
    assert len(machines) == 36
    assert len(set(machines)) == 36


def test_invalid_answers_are_rejected():
    with pytest.raises(ValueError):
        normalize_answers({"machine": "otra"})
    with pytest.raises(ValueError):
        normalize_answers({"machine": "direct", "rpm": 10})


# ---------------------------------------------------------------
# 2.1 → 3.1: motor directo rápido, confirmado por micrófono
# ---------------------------------------------------------------
def test_fast_direct_motor_asks_for_microphone():
    # Bomba de 3,450 rpm con vibración muy baja: el acelerómetro no la ve
    result = run(accel(57.5, 0.05), machine="direct", rpm=3450)
    assert result["guided"]["step"] == "mic"
    assert result["guided"]["mic_reason"] == "fast"
    assert "3,450 rpm" in result["guided"]["window_text"]


def test_microphone_confirms_fast_motor():
    # Armónicos de 57.5 Hz (3,450 rpm)
    tones = [(115.0, 0.10), (172.5, 0.07), (230.0, 0.05)]
    result = run_with_audio(accel(57.5, 0.05), tones, machine="direct", rpm=3450)
    guided = result["guided"]
    assert guided["step"] == "result"
    assert guided["status"] == "confirmed"
    assert guided["frequency_rpm"] == 3450
    assert guided["level_note"] is True
    assert any(line["label"] == "Micrófono:" and line["kind"] == "ok" for line in guided["lines"])
    # La frecuencia que se guarda es la confirmada
    assert result["dominant_hz"] == pytest.approx(57.5, abs=0.2)


# ---------------------------------------------------------------
# 3.2: torno a 2,500 rpm, el acelerómetro reconoce el reflejo
# ---------------------------------------------------------------
def test_accelerometer_reflection_confirms_without_microphone():
    result = run(accel(41.7, 0.6), machine="variable", rpm=2500)
    guided = result["guided"]
    assert guided["status"] == "confirmed"
    assert guided["frequency_hz"] == pytest.approx(41.7, abs=0.1)
    assert "reflejo" in guided["lines"][1]["text"]
    assert guided["lines"][2]["text"] == "No hizo falta el micrófono."


def test_slow_direct_motor_confirmed_by_accelerometer():
    result = run(accel(19.4, 0.8), machine="direct", rpm=1150)
    guided = result["guided"]
    assert guided["status"] == "confirmed"
    assert guided["frequency_rpm"] == pytest.approx(1164, abs=10)
    assert guided["advice"]  # frecuencia baja


# ---------------------------------------------------------------
# 2.2: dentro del límite pero vibra muy poco
# ---------------------------------------------------------------
def test_low_vibration_asks_for_microphone():
    result = run(accel(19.2, 0.1), machine="direct", rpm=1150)
    assert result["guided"]["step"] == "mic"
    assert result["guided"]["mic_reason"] == "low"


# ---------------------------------------------------------------
# 2.3 → 3.3 / 4.2: motor directo con vibración más lenta
# ---------------------------------------------------------------
def test_slower_vibration_asks_about_belts():
    result = run(accel(15.8, 1.6), machine="direct", rpm=1750)
    guided = result["guided"]
    assert guided["step"] == "belts_question"
    assert guided["reading_hz"] == pytest.approx(15.8, abs=0.1)
    assert guided["motor_rpm"] == 1750


def test_belts_yes_is_measured_by_accelerometer():
    result = run(accel(15.8, 1.6), machine="direct", rpm=1750, belts="yes")
    guided = result["guided"]
    assert guided["status"] == "accel"
    assert guided["frequency_hz"] == pytest.approx(15.8, abs=0.1)
    assert "parte lenta" in guided["lines"][2]["text"]


def test_belts_no_goes_to_microphone_then_two_readings():
    result = run(accel(15.8, 1.6), machine="direct", rpm=1750, belts="no")
    assert result["guided"]["step"] == "mic"

    # El micrófono oye 77.9 Hz: no corresponde a 1,750 rpm (29.2 Hz)
    tones = [(155.8, 0.10), (233.7, 0.07), (311.6, 0.05)]
    result = run_with_audio(accel(15.8, 1.6), tones, machine="direct", rpm=1750, belts="no")
    guided = result["guided"]
    assert guided["status"] == "pending"
    assert guided["frequency_rpm"] == 1750
    assert guided["action"] == "mic"
    texts = " ".join(line["text"] for line in guided["lines"])
    assert "77.9 Hz" in texts and "15.8 Hz" in texts
    # Sin comprobar no se guarda frecuencia
    assert result["dominant_hz"] is None


# ---------------------------------------------------------------
# 4.1: micrófono sin resultado / sin micrófono
# ---------------------------------------------------------------
def test_microphone_without_harmonics_is_pending():
    result = run_with_audio(accel(29.2, 0.05), [], machine="direct", rpm=1750)
    guided = result["guided"]
    assert guided["status"] == "pending"
    assert "el sonido cambió" in guided["lines"][1]["text"]
    assert guided["action_label"] == "Repetir en silencio"


def test_skipped_microphone_is_pending():
    result = run(accel(57.5, 0.05), machine="direct", rpm=3450, mic="skipped")
    guided = result["guided"]
    assert guided["status"] == "pending"
    assert guided["frequency_caption"] == "Según lo que indicaste, sin comprobar"


def test_pdf_never_returns_a_window():
    guided = normalize_answers({"machine": "direct", "rpm": 3450})
    result = analyze_samples(samples=accel(57.5, 0.05), guided=guided, final=True)
    assert result["guided"]["step"] == "result"
    assert result["guided"]["status"] == "pending"


# ---------------------------------------------------------------
# 3.3: con bandas y lenta
# ---------------------------------------------------------------
def test_belts_slow_measured_by_accelerometer():
    result = run(accel(15.8, 1.2), machine="belts", speed="slow")
    guided = result["guided"]
    assert guided["status"] == "accel"
    assert guided["frequency_hz"] == pytest.approx(15.8, abs=0.1)
    assert guided["advice"].startswith("Tu equipo vibra en frecuencia baja")


def test_belts_slow_with_very_low_vibration():
    result = run(accel(15.8, 0.05), machine="belts", speed="slow")
    guided = result["guided"]
    assert guided["status"] == "pending"
    assert guided["action"] == "remeasure"


def test_belts_fast_works_like_variable_speed():
    result = run(accel(41.7, 0.6), machine="belts", speed="fast", rpm=2500)
    assert result["guided"]["status"] == "confirmed"


# ---------------------------------------------------------------
# 3.4: de golpe
# ---------------------------------------------------------------
def test_impact_machine_counts_hits_without_frequency():
    result = run(accel(5.0, 0.2, impulses_every_s=1.25), machine="impact")
    guided = result["guided"]
    assert guided["status"] == "impact"
    assert guided["frequency_hz"] is None
    assert guided["frequency_caption"] == "No aplica: máquina de golpe"
    assert result["impact_count"] == 8
    assert "8 golpes" in guided["lines"][0]["text"]


# ---------------------------------------------------------------
# 4.3: el cliente no sabe
# ---------------------------------------------------------------
def test_unknown_machine_asks_for_data():
    result = run(accel(18.2, 0.6), machine="unknown")
    guided = result["guided"]
    assert guided["status"] == "pending"
    assert guided["frequency_caption"] == "Todavía sin frecuencia"
    assert guided["action"] == "answer"
    assert "18.2 Hz" in guided["lines"][0]["text"]


def test_belts_unknown_speed_variant():
    result = run(accel(18.2, 0.6), machine="belts", speed="unknown")
    guided = result["guided"]
    assert guided["action"] == "speed"
    assert guided["action_label"] == "Indicar la velocidad"
    assert "Vale si la máquina gira a menos de 1,600 rpm" in guided["lines"][0]["text"]


def test_direct_without_plate_asks_for_rpm():
    result = run(accel(18.2, 0.6), machine="direct")
    assert result["guided"]["action"] == "rpm"


# ---------------------------------------------------------------
# Sin respuestas: la API responde como antes
# ---------------------------------------------------------------
def test_without_answers_nothing_changes():
    result = analyze_samples(samples=accel(14.4, 1.0))
    assert "guided" not in result
    assert result["dominant_hz"] == pytest.approx(14.4, abs=0.1)


def test_evaluate_adds_summary():
    answers = normalize_answers({"machine": "belts", "speed": "slow"})
    guided = evaluate({"rms_ms2": 1.0, "dominant_hz": 15.8}, answers)
    assert guided["summary"] == "Con bandas · menos de 1,600 rpm"
