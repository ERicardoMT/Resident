"""Pruebas de la medición guiada (pantallas finales del 24 de noviembre de 2026).

Cada prueba corresponde a una caja del flujo «Medición guiada · flujo de
trabajo de las pantallas» o a una fila de «Qué cambia en cada opción». Las
señales son sintéticas: senos a 60 Hz de muestreo, como las del acelerómetro
de un celular.
"""

import numpy as np
import pytest

from apps.vibration.analysis import analyze_samples
from apps.vibration.guided import (
    MACHINE_TYPES,
    hits_per_minute,
    machine_types_for_template,
    normalize_answers,
    plan_lines,
    summary_text,
)
from apps.vibration.test_dsp import generate_samples, synthetic_audio

FS = 60.0


def accel(freq_hz, amp, seconds=30.0, noise=0.01, seed=1):
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1.0 / FS)
    x = amp * np.sin(2 * np.pi * freq_hz * t) + noise * rng.normal(size=t.size)
    return generate_samples(t, x)


def press(per_minute, seconds=60.0, amp=30.0, seed=1):
    """Prensa: un jalón que se apaga rápido cada 60/per_minute segundos."""

    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1.0 / FS)
    x = 0.1 * rng.normal(size=t.size)
    for start in np.arange(0.7, seconds, 60.0 / per_minute):
        dt = np.clip(t - start, 0.0, None)  # sin desbordar exp antes del golpe
        x = x + (t >= start) * amp * np.exp(-dt * 25) * np.sin(2 * np.pi * 18 * dt)
    return generate_samples(t, x)


def handled(freq_hz=20.0, amp=1.5):
    """La máquina vibra, pero a la mitad tomaron el celular."""

    t = np.arange(0, 10.0, 1.0 / FS)
    slow = np.where((t > 4) & (t < 6), 2.0 * np.sin(2 * np.pi * 0.5 * (t - 4)), 0.0)
    return generate_samples(t, amp * np.sin(2 * np.pi * freq_hz * t) + slow)


def run(samples, **answers):
    answers.setdefault("mic", "not_needed")
    return analyze_samples(samples=samples, guided=normalize_answers(answers))


def run_with_audio(samples, tones, **answers):
    answers["mic"] = "used"
    return analyze_samples(
        samples=samples,
        guided=normalize_answers(answers),
        audio_pcm16=synthetic_audio(tones),
        audio_sample_rate=48000,
    )


def harmonics(f0, count=7):
    return [(k * f0, 0.3 / k) for k in range(1, count + 1)]


# ---------------------------------------------------------------
# Opciones y respuestas
# ---------------------------------------------------------------
def test_34_machines_each_in_one_option():
    machines = [m.casefold() for item in MACHINE_TYPES for m in item["examples"]]
    assert len(machines) == 34
    assert len(set(machines)) == 34


def test_invalid_answers_are_rejected():
    with pytest.raises(ValueError):
        normalize_answers({"machine": "otra"})
    with pytest.raises(ValueError):
        normalize_answers({"machine": "direct", "rpm": 10})
    with pytest.raises(ValueError):
        normalize_answers({"machine": "impact", "hits_per_minute": 0})
    with pytest.raises(ValueError):
        normalize_answers({"machine": "belts", "speed": "fast"})


def test_summary_texts():
    assert summary_text(normalize_answers({"machine": "direct", "rpm": 3450})) == "Motor directo · 3,450 rpm"
    assert summary_text(normalize_answers({"machine": "direct"})) == "Motor directo · No sé"
    assert summary_text(normalize_answers({"machine": "variable", "rpm": 1500})) == "Velocidad variable · 1,500 rpm"
    assert summary_text(normalize_answers({"machine": "belts", "speed": "slow"})) == "Con bandas · Lenta"
    assert summary_text(normalize_answers({"machine": "belts", "speed": "fast", "rpm": 1800})) == "Con bandas · Rápida · 1,800 rpm"
    assert summary_text(normalize_answers({"machine": "belts", "speed": "unknown"})) == "Con bandas · No sé"
    assert summary_text(normalize_answers({"machine": "impact", "hits_per_minute": 54})) == "De golpe · 54 por minuto"
    assert summary_text(normalize_answers({"machine": "impact"})) == "De golpe · No sé"
    assert summary_text(normalize_answers({"machine": "unknown", "rpm": 1750})) == "Otra · 1,750 rpm"


def test_plan_lines_per_option():
    direct = plan_lines(normalize_answers({"machine": "direct", "rpm": 3450}))
    assert direct == [
        "Acelerómetro · 30 s · detecta la frecuencia",
        "Micrófono · 15 s en silencio · comprueba las rpm",
    ]
    slow = plan_lines(normalize_answers({"machine": "belts", "speed": "slow"}))
    assert slow[1].startswith("Sin micrófono: a menos de 1,600 rpm")
    impact = plan_lines(normalize_answers({"machine": "impact", "hits_per_minute": 54}))
    assert impact == [
        "Acelerómetro · 60 s · registra cada jalón",
        "Sin micrófono: un golpe no es un tono",
    ]
    other = plan_lines(normalize_answers({"machine": "unknown", "rpm": 1200}))
    assert other == [
        "Acelerómetro · 60 s · detecta la frecuencia",
        "Micrófono: solo si el acelerómetro no la detecta",
    ]


# ---------------------------------------------------------------
# ¿Tocó «No sé»? → también se mide: el micrófono propone la velocidad y
# el acelerómetro la confirma (aunque la vea reflejada)
# ---------------------------------------------------------------
NO_SE_ANSWERS = [
    {"machine": "direct"},
    {"machine": "variable"},
    {"machine": "belts", "speed": "unknown"},
    {"machine": "unknown"},
]


def motor(freq_hz, fs=FS, seconds=30.0, seed=1):
    """Motor real: 1x fuerte y 2x más débil, leído a fs lecturas por segundo
    (sin filtro: arriba del límite se ve reflejado, como en el celular)."""

    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1.0 / fs)
    x = (
        1.0 * np.sin(2 * np.pi * freq_hz * t)
        + 0.4 * np.sin(2 * np.pi * 2 * freq_hz * t + 0.7)
        + 0.01 * rng.normal(size=t.size)
    )
    return generate_samples(t, x)


@pytest.mark.parametrize("answers", NO_SE_ANSWERS)
def test_no_se_asks_microphone(answers):
    guided = run(accel(20.0, 1.0), **answers)["guided"]
    assert guided["step"] == "mic"
    assert guided["mic_reason"] == "unknown"


@pytest.mark.parametrize("answers", NO_SE_ANSWERS)
def test_no_se_mic_confirms_slow_machine(answers):
    guided = run_with_audio(accel(20.0, 1.0), harmonics(20.0), **answers)["guided"]
    assert guided["status"] == "measured"
    assert guided["sensor"] == "microphone"
    assert guided["value_text"] == "20.0 Hz · 1,200 rpm"
    assert [a["action"] for a in guided["actions"]] == ["pdf", "remeasure"]
    assert guided["summary"].endswith("· No sé")


@pytest.mark.parametrize("rpm", [3450, 2900, 1750])
def test_no_se_fast_motor_confirmed_by_both_sensors(rpm):
    # 3,450 rpm = 57.5 Hz: el acelerómetro a 60 lecturas lo ve en 2.5 Hz
    hz = rpm / 60.0
    guided = run_with_audio(motor(hz), harmonics(hz), machine="direct")["guided"]
    assert guided["status"] == "measured"
    assert guided["sensor"] == "microphone"
    assert abs(guided["frequency_rpm"] - rpm) <= 0.01 * rpm


def test_no_se_mic_hears_other_machine_is_no_reading():
    # El micrófono oye otra máquina (47 Hz) que el acelerómetro no siente
    guided = run_with_audio(motor(20.0), harmonics(47.0), machine="direct")["guided"]
    assert guided["status"] == "no_reading"
    assert guided["frequency_hz"] is None


@pytest.mark.parametrize("mic", ["skipped", "denied", "failed"])
def test_no_se_without_microphone_is_no_reading(mic):
    # El acelerómetro solo no distingue una máquina lenta de una rápida que
    # ve reflejada: sin el micrófono no se da un número
    guided = run(accel(15.0, 1.0), machine="variable", mic=mic)["guided"]
    assert guided["status"] == "no_reading"
    assert guided["frequency_hz"] is None


def test_no_se_mic_hears_nothing_is_no_reading():
    guided = run_with_audio(motor(15.0), [], machine="variable")["guided"]
    assert guided["status"] == "no_reading"


def test_no_se_fast_motor_alone_is_not_reported_slow():
    # 3,022 rpm a 59.8 lecturas se ve como 566 rpm: sin micrófono no se da
    guided = run(motor(3022 / 60, fs=59.8), machine="direct", mic="skipped")["guided"]
    assert guided["status"] == "no_reading"


@pytest.mark.parametrize("answers", NO_SE_ANSWERS)
def test_no_se_without_vibration_is_no_reading(answers):
    guided = run(accel(20.0, 0.05), **answers)["guided"]
    assert guided["step"] == "result"
    assert guided["status"] == "no_reading"


@pytest.mark.parametrize("answers", NO_SE_ANSWERS)
def test_no_se_plan_uses_microphone(answers):
    lines = plan_lines(normalize_answers(answers))
    assert lines[1] == "Micrófono · 15 s en silencio · confirma la velocidad"


# ---------------------------------------------------------------
# Límite del acelerómetro según las lecturas por segundo del celular
# ---------------------------------------------------------------
def test_phone_at_100_readings_measures_2400_rpm_without_mic():
    guided = run(motor(40.0, fs=100.0), machine="direct", rpm=2400)["guided"]
    assert guided["status"] == "measured"
    assert guided["sensor"] == "accelerometer"
    assert guided["value_text"] == "40.0 Hz · 2,400 rpm"


def test_phone_at_60_readings_needs_mic_for_2400_rpm():
    guided = run(motor(40.0), machine="direct", rpm=2400)["guided"]
    assert guided["step"] == "mic"
    assert guided["mic_reason"] == "fast"
    assert "unas 1,600 rpm" in guided["window_text"]


# ---------------------------------------------------------------
# ¿Se movió el celular? → Repite la medición
# ---------------------------------------------------------------
def test_phone_moved_asks_to_repeat():
    guided = run(handled(), machine="variable", rpm=1200)["guided"]
    assert guided["status"] == "repeat"
    assert guided["title"] == "Repite la medición"
    assert guided["lead"] == "El celular se movió mientras medía."
    assert guided["actions"] == [{"action": "remeasure", "label": "Medir de nuevo"}]


def test_steady_machine_did_not_move():
    result = run(accel(20.0, 1.5), machine="variable", rpm=1200)
    assert result["moved"] is False


# ---------------------------------------------------------------
# Detectó la frecuencia → Medida con el celular (verde)
# ---------------------------------------------------------------
def test_variable_detected_by_accelerometer_is_green():
    guided = run(accel(25.2, 1.0), machine="variable", rpm=1500)["guided"]
    assert guided["status"] == "measured"
    assert guided["sensor"] == "accelerometer"
    assert guided["chart"] == "accelerometer"
    assert guided["badge"] == "Medida con el celular"
    assert guided["value_text"] == "25.2 Hz · 1,512 rpm"
    assert [a["action"] for a in guided["actions"]] == ["pdf", "remeasure"]


def test_belts_slow_detected_is_green():
    guided = run(accel(15.8, 1.0), machine="belts", speed="slow")["guided"]
    assert guided["status"] == "measured"
    assert guided["value_text"] == "15.8 Hz · 948 rpm"


def test_belts_slow_without_peak_is_no_reading():
    guided = run(accel(15.8, 0.05, noise=0.05), machine="belts", speed="slow")["guided"]
    assert guided["status"] == "no_reading"
    assert guided["value_text"] == "Sin lectura"
    assert guided["actions"] == [{"action": "remeasure", "label": "Medir de nuevo"}]


# ---------------------------------------------------------------
# No la detectó y dio sus rpm → micrófono
# ---------------------------------------------------------------
def test_fast_motor_goes_to_microphone():
    guided = run(accel(25.0, 1.0), machine="direct", rpm=3450)["guided"]
    assert guided["step"] == "mic"
    assert guided["window_title"] == (
        "Tu máquina gira más rápido de lo que alcanza el acelerómetro"
    )
    assert guided["window_text"] == (
        "Indicaste 3,450 rpm. El acelerómetro de este celular detecta hasta unas 1,600 rpm."
    )


def test_low_vibration_goes_to_microphone():
    guided = run(accel(25.0, 0.05), machine="variable", rpm=1500)["guided"]
    assert guided["step"] == "mic"
    assert guided["window_title"] == "El acelerómetro no alcanzó"
    assert guided["window_text"].startswith("La máquina vibra muy poco")


def test_microphone_confirms_is_green():
    guided = run_with_audio(
        accel(25.0, 0.05), harmonics(57.6), machine="direct", rpm=3450
    )["guided"]
    assert guided["status"] == "measured"
    assert guided["sensor"] == "microphone"
    assert guided["chart"] == "microphone"
    assert guided["value_text"].startswith("57.6 Hz")


def test_microphone_does_not_confirm_is_blue():
    guided = run_with_audio(
        accel(25.0, 0.05), harmonics(41.0), machine="direct", rpm=3450
    )["guided"]
    assert guided["status"] == "declared"
    assert guided["badge"] == "Con tus rpm"
    assert guided["value_text"] == "57.5 Hz · 3,450 rpm"
    assert guided["note"] == (
        "El micrófono no alcanzó a comprobarla. Tu resultado queda con tus rpm."
    )
    assert guided["actions"] == [{"action": "remeasure", "label": "Medir de nuevo"}]


@pytest.mark.parametrize("mic", ["skipped", "denied", "failed"])
def test_without_microphone_is_blue(mic):
    guided = run(accel(25.0, 0.05), machine="variable", rpm=460, mic=mic)["guided"]
    assert guided["status"] == "declared"
    assert guided["value_text"] == "7.7 Hz · 460 rpm"


def test_pdf_never_leaves_a_window():
    result = analyze_samples(
        samples=accel(25.0, 1.0),
        guided=normalize_answers({"machine": "direct", "rpm": 3450}),
        final=True,
    )
    assert result["guided"]["status"] == "declared"
    assert result["dominant_hz"] is None


def test_other_with_rpm_is_measured_like_direct():
    guided = run(accel(20.0, 1.0, seconds=20.0), machine="unknown", rpm=1200)["guided"]
    assert guided["status"] == "measured"


# ---------------------------------------------------------------
# De golpe: 60 s, cuenta jalones (mínimo 3), sin micrófono
# ---------------------------------------------------------------
def test_impact_counted_and_matches_is_green():
    result = run(press(54), machine="impact", hits_per_minute=54)
    guided = result["guided"]
    assert guided["status"] == "measured"
    assert guided["chart"] == "impact"
    assert guided["per_minute"] is True
    assert guided["value_text"] == "0.90 Hz · 54 por minuto"
    assert len(result["impact_times_s"]) >= 17


def test_impact_no_se_counts_hits():
    guided = run(press(54), machine="impact")["guided"]
    assert guided["status"] == "measured"
    assert guided["value_text"].endswith("por minuto")


def test_impact_does_not_match_keeps_customer_data():
    guided = run(press(54), machine="impact", hits_per_minute=30)["guided"]
    assert guided["status"] == "declared"
    assert guided["badge"] == "Con tus datos"
    assert guided["value_text"] == "0.50 Hz · 30 por minuto"
    assert guided["chart"] == "impact"


def test_impact_three_hits_give_result():
    # 3 golpes en el minuto (cada 20 s): el mínimo para medir un ritmo
    guided = run(press(3), machine="impact")["guided"]
    assert guided["status"] == "measured"
    assert guided["value_text"] == "0.05 Hz · 3 por minuto"


@pytest.mark.parametrize("per_minute", [2, 0.5])
def test_impact_no_se_fewer_than_three_hits_repeats(per_minute):
    # Con 1 o 2 golpes no hay ritmo: no se inventa «1 por minuto»
    guided = run(press(per_minute), machine="impact")["guided"]
    assert guided["status"] == "repeat"
    assert guided["lead"] == "Se detectaron menos de 3 golpes."
    assert guided["frequency_hz"] is None


def test_impact_two_hits_keep_customer_data():
    guided = run(press(2), machine="impact", hits_per_minute=2)["guided"]
    assert guided["status"] == "declared"
    assert guided["value_text"] == "0.03 Hz · 2 por minuto"


def test_impact_no_se_without_hits_repeats():
    guided = run(press(54, amp=0.0), machine="impact")["guided"]
    assert guided["status"] == "repeat"
    assert guided["lead"] == "Se detectaron menos de 3 golpes."
    assert not any("al menos" in hint for hint in guided["hints"])


def test_hits_per_minute_uses_median_gap():
    assert hits_per_minute([0.0, 1.0, 2.0, 3.0]) == pytest.approx(60.0)
    assert hits_per_minute([1.0]) is None


# ---------------------------------------------------------------
# Solo el verde guarda frecuencia
# ---------------------------------------------------------------
def test_only_green_keeps_dominant_frequency():
    green = run(accel(25.2, 1.0), machine="variable", rpm=1500)
    blue = run(accel(25.0, 0.05), machine="variable", rpm=460, mic="skipped")
    assert green["dominant_hz"] == pytest.approx(25.2, abs=0.1)
    assert blue["dominant_hz"] is None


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


def test_more_button_tail_words():
    impact = next(o for o in machine_types_for_template() if o["key"] == "impact")
    assert impact["visible_head"] + impact["visible_last"] == impact["visible"]
    assert impact["visible_last"] == "punzonadoras"
    assert impact["hidden_last"] == "impacto"


def test_pausa_del_navegador_pide_repetir():
    samples = accel(20.0, 1.5)
    # 8 s sin eventos (otra app encima o pantalla apagada)
    samples = [s for s in samples if not (8000 <= s["t"] - samples[0]["t"] <= 16000)]
    result = run(samples, machine="variable", rpm=1200)
    assert result["data_gap_s"] > 7
    guided = result["guided"]
    assert guided["status"] == "repeat"
    assert guided["lead"] == "El celular dejó de mandar datos del sensor mientras medía."
