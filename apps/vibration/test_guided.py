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
    # Punto 8 (17 nov): el PDF va primero, cambiar la respuesta es secundario
    assert guided["action"] == "pdf"
    assert guided["secondary_action"] == "answer"
    assert guided["secondary_label"] == "Cambiar respuesta"
    assert guided["summary"] == "Otra o no sé"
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


# ===============================================================
# Revisión del 17 de noviembre de 2026: los casos que salieron distintos
# ===============================================================
from apps.vibration.acoustic import analyze_audio  # noqa: E402
from apps.vibration.guided import machine_types_for_template  # noqa: E402

AUDIO_RATE = 48000


def harmonics(f0, count, first=1):
    return [(f0 * k, 0.10 / (k - first + 1)) for k in range(first, first + count)]


# ---- Punto 1: de golpe sin golpes ----
def test_impact_without_hits_is_pending():
    result = run(accel(12.0, 0.3), machine="impact")
    guided = result["guided"]
    assert result["impact_count"] == 0
    assert guided["status"] == "pending"
    assert guided["lines"][0]["text"] == "No detectamos golpes durante la medición."
    assert guided["lines"][1]["text"] == "Repite mientras la máquina está golpeando."
    assert guided["action"] == "remeasure"
    assert guided["action_label"] == "Medir de nuevo"


def test_impact_without_hits_is_pending_in_pdf():
    guided = normalize_answers({"machine": "impact"})
    result = analyze_samples(samples=accel(12.0, 0.3), guided=guided, final=True)
    assert result["guided"]["status"] == "pending"


# ---- Punto 2: vibración muy baja sin rpm ----
@pytest.mark.parametrize(
    "answers",
    [
        {"machine": "unknown"},
        {"machine": "belts", "speed": "unknown"},
        {"machine": "direct"},
    ],
)
def test_very_low_vibration_without_rpm_shows_no_reading(answers):
    result = run(accel(18.2, 0.057, noise=0.001), **answers)
    guided = result["guided"]
    assert result["rms_ms2"] < 0.30
    texts = " ".join(line["label"] + " " + line["text"] for line in guided["lines"])
    assert "18.2 Hz" not in texts
    assert "La vibración es muy baja" in texts
    assert "no alcanza a leer la frecuencia" in texts


@pytest.mark.parametrize("amp, shown", [(0.40, False), (0.46, True)])
def test_low_vibration_threshold_without_rpm(amp, shown):
    # 0.40 de amplitud ≈ 0.28 m/s² RMS; 0.46 ≈ 0.33 m/s²
    result = run(accel(18.2, amp, noise=0.001), machine="unknown")
    texts = " ".join(line["text"] for line in result["guided"]["lines"])
    assert ("18.2 Hz" in texts) is shown


# ---- Punto 3: picos de menos de 4 Hz en máquina rápida ----
@pytest.mark.parametrize(
    "freq, amp",
    [
        (57.5, 0.5),   # el celular ve 2.5 Hz
        (57.0, 0.58),  # el celular ve 3.0 Hz
        (3.0, 0.58),   # solo un vaivén de 3.0 Hz
    ],
)
def test_slow_peak_on_fast_machine_goes_to_microphone(freq, amp):
    result = run(accel(freq, amp), machine="direct", rpm=3450)
    guided = result["guided"]
    assert guided["step"] == "mic"
    assert guided["mic_reason"] == "fast"


def test_slow_peak_on_fast_machine_is_not_described_as_slower_vibration():
    result = run(accel(3.0, 0.58), machine="direct", rpm=3450, mic="skipped")
    texts = " ".join(line["text"] for line in result["guided"]["lines"])
    assert "más lenta" not in texts
    assert result["guided"]["status"] == "pending"


def test_slow_peak_on_slow_machine_still_asks_about_belts():
    # La regla de 4 Hz solo aplica arriba de 1,600 rpm
    result = run(accel(3.0, 0.8), machine="direct", rpm=1150)
    assert result["guided"]["step"] == "belts_question"


# ---- Punto 4: el micrófono oye un múltiplo ----
@pytest.mark.parametrize(
    "answers, f0, count, expected_hz",
    [
        ({"machine": "variable", "rpm": 2500}, 83.3, 8, 41.65),   # ÷ 2
        ({"machine": "direct", "rpm": 3450}, 28.75, 10, 57.5),    # × 2
        ({"machine": "direct", "rpm": 1750}, 87.5, 7, 29.17),     # ÷ 3
        ({"machine": "direct", "rpm": 1750}, 116.7, 5, 29.17),    # ÷ 4
        ({"machine": "direct", "rpm": 3450}, 86.25, 6, 57.5),     # × 2 ÷ 3
    ],
)
def test_microphone_multiples_confirm(answers, f0, count, expected_hz):
    result = run_with_audio(accel(expected_hz, 0.05), harmonics(f0, count), **answers)
    guided = result["guided"]
    assert guided["status"] == "confirmed"
    assert guided["frequency_hz"] == pytest.approx(expected_hz, abs=0.3)
    assert any(line["label"] == "Micrófono:" and "=" in line["text"] for line in guided["lines"])


def test_microphone_multiples_known_false_confirmation():
    # Límite conocido de la referencia: motor real de 3,450 rpm, placa de 1,750
    tones = harmonics(58.4, 6)
    result = run_with_audio(accel(29.2, 0.05), tones, machine="direct", rpm=1750)
    assert result["guided"]["status"] == "confirmed"


def test_microphone_unrelated_frequency_is_still_pending():
    tones = harmonics(73.0, 6)
    result = run_with_audio(accel(57.5, 0.05), tones, machine="direct", rpm=3450)
    assert result["guided"]["status"] == "pending"
    assert "oyó 73.0 Hz" in result["guided"]["lines"][1]["text"]


# ---- Punto 5: sonido que cambia a media medición ----
def changing_audio(f_first, f_second, count=6, seconds=10.0):
    rng = np.random.default_rng(0)
    t = np.arange(int(seconds * AUDIO_RATE)) / AUDIO_RATE
    half = t.size // 2
    signal = 0.02 * rng.normal(size=t.size)
    for f0, part in ((f_first, slice(0, half)), (f_second, slice(half, None))):
        for k in range(1, count + 1):
            signal[part] += (0.10 / k) * np.sin(2 * np.pi * f0 * k * t[part])
    pcm = (np.clip(signal, -1.0, 1.0) * 32767).astype("<i2")
    import base64
    return base64.b64encode(pcm.tobytes()).decode("ascii")


def test_changing_sound_is_detected():
    audio = changing_audio(57.5, 73.0)
    assert analyze_audio(audio, AUDIO_RATE)["acoustic_stable"] is False

    guided = normalize_answers({"machine": "direct", "rpm": 3450, "mic": "used"})
    result = analyze_samples(
        samples=accel(57.5, 0.05),
        guided=guided,
        audio_pcm16=audio,
        audio_sample_rate=AUDIO_RATE,
    )
    assert result["acoustic_stable"] is False
    assert result["guided"]["status"] == "pending"
    assert "el sonido cambió" in result["guided"]["lines"][1]["text"]


def test_steady_sound_is_stable():
    audio = synthetic_audio(harmonics(57.5, 6))
    assert analyze_audio(audio, AUDIO_RATE)["acoustic_stable"] is True


# ---- Punto 7: con bandas · rápida · sin rpm ----
def test_belts_fast_without_rpm_is_rejected():
    with pytest.raises(ValueError):
        normalize_answers({"machine": "belts", "speed": "fast", "rpm": None})


def test_api_rejects_belts_fast_without_rpm_with_400():
    # Estas pruebas corren sin Django; esta sí lo necesita (no usa la base)
    import os

    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()

    from rest_framework.test import APIRequestFactory

    from apps.vibration.api import analyze

    request = APIRequestFactory().post(
        "/api/analyze/",
        {
            "samples": accel(18.2, 0.6),
            "guided": {"machine": "belts", "speed": "fast", "rpm": None},
        },
        format="json",
    )
    response = analyze(request)
    assert response.status_code == 400


# ---- Punto 10: «···» pegado a la última palabra ----
def test_more_button_tail_words():
    impact = next(o for o in machine_types_for_template() if o["key"] == "impact")
    assert impact["visible_head"] + impact["visible_last"] == impact["visible"]
    assert impact["visible_last"] == "punzonadoras"
    assert impact["hidden_last"] == "impacto"
