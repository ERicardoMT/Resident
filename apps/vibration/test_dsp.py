"""Pruebas automáticas mínimas del motor DSP conforme a la Sección 7.7 del Libro Maestro.

Valida:
1. Seno 14.4 Hz, 1.0 m/s² pico a 60 Hz -> RMS 0.707 +- 2%, pico 1.0 +- 2%, f = 14.4 +- 0.1, status 'clear'.
2. Seno 41.7 Hz a 60 Hz con rpm_placa = 2500 -> 'aliased_confirmed', dominant 41.7 +- 0.5.
3. Ruido blanco -> 'unclear', dominant None.
4. Seno + impulsos cada 1 s -> impacts = True.
5. Seno 1 Hz de 1 m/s² -> RMS filtrado < 0.05 (la banda lo elimina).
6. Cerca del límite (0.40*fs < f <= 0.45*fs) -> 'near_limit'.
7. Coincidencia directa con placa en rango -> 'confirmed'.
8. Placa que no coincide con el espectro -> 'not_found', dominant None.
9. Seno 28.7 Hz (arriba de 0.45*fs) -> la amplitud sí se mide.
10-14. Micrófono (7.5): audio con armónicos 83.4/125.1/166.8 + red 60/120 -> 41.7 Hz;
       solo red o ruido -> nada; el micrófono da su propio resultado y no cambia el del acelerómetro.
15. Límite del acelerómetro: cerca del límite o posible reflejo -> accel_limit_exceeded.
"""

import base64
import unittest
import numpy as np
import pytest

from apps.vibration.acoustic import analyze_audio
from apps.vibration.dsp import process_vibration_samples

AUDIO_RATE = 48000


def synthetic_audio(tones, mains=(), noise=0.02, seconds=10.0, seed=0):
    """Audio PCM 16 bits en base64: tonos [(Hz, amplitud)], red eléctrica y ruido."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * AUDIO_RATE)) / AUDIO_RATE
    signal = noise * rng.normal(size=t.size)
    for freq, amp in list(tones) + list(mains):
        signal += amp * np.sin(2.0 * np.pi * freq * t)
    pcm = (np.clip(signal, -1.0, 1.0) * 32767).astype("<i2")
    return base64.b64encode(pcm.tobytes()).decode("ascii")


# Torno a 2,500 rpm: armónicos 2, 3 y 4 de 41.7 Hz (la fundamental no suena)
LATHE_TONES = [(83.4, 0.10), (125.1, 0.07), (166.8, 0.05)]
MAINS_HUM = [(60.0, 0.15), (120.0, 0.09)]


def generate_samples(
    times: np.ndarray,
    x: np.ndarray,
    y: np.ndarray | None = None,
    z: np.ndarray | None = None,
) -> list[dict]:
    """Convierte arrays de tiempo y aceleración a la estructura esperada de muestras."""
    if y is None:
        y = np.zeros_like(x)
    if z is None:
        z = np.zeros_like(x)

    return [
        {
            "t": float(t * 1000.0),
            "x": float(vx),
            "y": float(vy),
            "z": float(vz),
        }
        for t, vx, vy, vz in zip(times, x, y, z)
    ]


class DspMinimumAutomatedTests(unittest.TestCase):
    """Casos de prueba de la Sección 7.7 del Libro Maestro."""

    def setUp(self):
        self.fs = 60.0
        self.duration = 10.0
        self.times = np.arange(int(round(self.fs * self.duration))) / self.fs

    def test_1_sine_14_4_hz(self):
        """Seno 14.4 Hz, 1.0 m/s² pico a 60 Hz -> RMS 0.707 +- 2%, pico 1.0 +- 2%, f = 14.4 +- 0.1, clear."""
        f0 = 14.4
        # Señal aplicada en el eje Z (perpendicular al chasis)
        z = 1.0 * np.sin(2.0 * np.pi * f0 * self.times)
        samples = generate_samples(self.times, x=np.zeros_like(z), z=z)

        res = process_vibration_samples(samples)

        # RMS 0.707 +- 2%
        expected_rms = 1.0 / np.sqrt(2.0)
        self.assertAlmostEqual(res["rms_ms2"], expected_rms, delta=expected_rms * 0.02)

        # Pico 1.0 +- 2%
        self.assertAlmostEqual(res["peak_ms2"], 1.0, delta=0.02)

        # Frecuencia 14.4 +- 0.1 Hz
        self.assertIsNotNone(res["dominant_hz"])
        self.assertAlmostEqual(res["dominant_hz"], f0, delta=0.1)

        # Estado 'clear'
        self.assertEqual(res["frequency_status"], "clear")
        self.assertEqual(res["level"], "medium")
        self.assertFalse(res["impacts"])

    def test_2_alias_with_rpm_placa(self):
        """Seno 41.7 Hz a 60 Hz con rpm_placa = 2500 -> aliased_confirmed, dominant 41.7 +- 0.5."""
        f_real = 41.7
        # A 60 Hz de muestreo, 41.7 Hz aparece reflejada en |41.7 - 60| = 18.3 Hz
        z = 1.0 * np.sin(2.0 * np.pi * f_real * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples, rpm_placa=2500)

        self.assertEqual(res["frequency_status"], "aliased_confirmed")
        self.assertIsNotNone(res["dominant_hz"])
        self.assertAlmostEqual(res["dominant_hz"], 41.7, delta=0.5)
        self.assertIn("coincide con la placa", res["frequency_message"].lower())

    def test_3_white_noise_unclear(self):
        """Ruido blanco -> unclear, dominant null."""
        np.random.seed(42)
        noise = np.random.normal(0, 0.05, len(self.times))
        samples = generate_samples(self.times, z=noise, x=np.zeros_like(noise))

        res = process_vibration_samples(samples)

        self.assertEqual(res["frequency_status"], "unclear")
        self.assertIsNone(res["dominant_hz"])
        self.assertIsNone(res["dominant_rpm"])

    def test_4_impacts_crest_factor(self):
        """Seno + impulsos cada 1 s -> impacts = true."""
        z = 1.0 * np.sin(2.0 * np.pi * 14.4 * self.times)
        # Inyectar golpes fuertes cada 1 segundo
        for i in range(1, int(self.duration)):
            idx = int(round(i * self.fs))
            z[idx] += 10.0

        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))
        res = process_vibration_samples(samples)

        self.assertTrue(res["impacts"])
        self.assertGreater(res["crest"], 4.0)

    def test_5_sine_1_hz_eliminated_by_filter(self):
        """Seno 1 Hz de 1 m/s² -> RMS filtrado < 0.05 (la banda 2 Hz lo elimina)."""
        z = 1.0 * np.sin(2.0 * np.pi * 1.0 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples)

        self.assertLess(res["rms_ms2"], 0.05)

    def test_6_near_limit_frequency(self):
        """Frecuencia entre 0.40*fs y 0.45*fs (ej. 25.5 Hz a 60 Hz) -> near_limit."""
        f_near = 25.5
        z = 1.0 * np.sin(2.0 * np.pi * f_near * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples)

        self.assertEqual(res["frequency_status"], "near_limit")
        self.assertAlmostEqual(res["dominant_hz"], f_near, delta=0.2)

    def test_7_confirmed_in_range_with_placa(self):
        """Frecuencia directa dentro de rango con placa (ej. 14.4 Hz, rpm 864) -> confirmed."""
        f_direct = 14.4
        z = 1.0 * np.sin(2.0 * np.pi * f_direct * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples, rpm_placa=864)

        self.assertEqual(res["frequency_status"], "confirmed")
        self.assertAlmostEqual(res["dominant_hz"], 14.4, delta=0.1)

    def test_8_placa_does_not_match(self):
        """Seno 14.4 Hz con rpm_placa = 2500 (esperado 18.3 reflejado) -> not_found, dominant null."""
        z = 1.0 * np.sin(2.0 * np.pi * 14.4 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples, rpm_placa=2500)

        self.assertEqual(res["frequency_status"], "not_found")
        self.assertIsNone(res["dominant_hz"])
        self.assertIsNone(res["dominant_rpm"])

    def test_9_amplitude_above_band_is_measured(self):
        """Seno 28.7 Hz (taladro 1,720 rpm) a 60 Hz -> la frecuencia no se reporta, la vibración sí (RMS 0.707 +- 5%)."""
        z = 1.0 * np.sin(2.0 * np.pi * 28.7 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(samples)

        expected_rms = 1.0 / np.sqrt(2.0)
        self.assertAlmostEqual(res["rms_ms2"], expected_rms, delta=expected_rms * 0.05)
        self.assertEqual(res["level"], "medium")
        self.assertNotIn(res["frequency_status"], ("clear", "confirmed"))


    def test_10_acoustic_harmonics_find_fundamental(self):
        """Audio con armónicos 83.4, 125.1, 166.8 Hz y 60/120 Hz de red -> acoustic_hz = 41.7 +- 0.3 (7.7)."""
        res = analyze_audio(synthetic_audio(LATHE_TONES, MAINS_HUM), AUDIO_RATE)

        self.assertIsNotNone(res["acoustic_hz"])
        self.assertAlmostEqual(res["acoustic_hz"], 41.7, delta=0.3)
        self.assertGreaterEqual(res["acoustic_harmonics"], 3)

    def test_11_acoustic_mains_or_noise_only(self):
        """Solo red eléctrica (60/120/180/240) o solo ruido -> no se identifica frecuencia."""
        mains = [(60.0, 0.2), (120.0, 0.12), (180.0, 0.08), (240.0, 0.06)]
        self.assertIsNone(analyze_audio(synthetic_audio([], mains), AUDIO_RATE)["acoustic_hz"])
        self.assertIsNone(analyze_audio(synthetic_audio([], noise=0.1), AUDIO_RATE)["acoustic_hz"])

    def test_12_acoustic_does_not_change_accelerometer(self):
        """Torno: el acelerómetro ve 18.3 Hz (alias de 41.7) y el sonido 41.7 -> cada uno da lo suyo, sin mezclarse."""
        z = 1.0 * np.sin(2.0 * np.pi * 41.7 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        with_audio = process_vibration_samples(
            samples,
            audio_pcm16=synthetic_audio(LATHE_TONES, MAINS_HUM),
            audio_sample_rate=AUDIO_RATE,
        )
        without_audio = process_vibration_samples(samples)

        # Acelerómetro: idéntico con o sin micrófono
        for key in ("frequency_status", "dominant_hz", "dominant_rpm", "rms_ms2", "peak_ms2", "level", "frequency_note"):
            self.assertEqual(with_audio[key], without_audio[key], key)
        self.assertAlmostEqual(with_audio["dominant_hz"], 18.3, delta=0.3)

        # Micrófono: su propio resultado
        self.assertAlmostEqual(with_audio["acoustic_hz"], 41.7, delta=0.3)
        self.assertEqual(with_audio["acoustic_rpm"], int(round(with_audio["acoustic_hz"] * 60)))
        self.assertGreaterEqual(with_audio["acoustic_harmonics"], 3)

    def test_13_different_readings_are_both_reported(self):
        """Acelerómetro 14.4 Hz y sonido 41.7 Hz -> cada uno reporta el suyo, sin nota de cruce."""
        z = 1.0 * np.sin(2.0 * np.pi * 14.4 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(
            samples,
            audio_pcm16=synthetic_audio(LATHE_TONES, MAINS_HUM),
            audio_sample_rate=AUDIO_RATE,
        )

        self.assertEqual(res["frequency_status"], "clear")
        self.assertAlmostEqual(res["dominant_hz"], 14.4, delta=0.1)
        self.assertAlmostEqual(res["acoustic_hz"], 41.7, delta=0.3)
        self.assertIsNone(res["frequency_note"])

    def test_14_same_frequency_does_not_confirm(self):
        """Compresor 14.4 Hz en los dos: el estado sigue siendo del acelerómetro ('clear', no 'confirmed')."""
        tones = [(14.4 * k, 0.1 / k) for k in (2, 3, 4, 5)]
        z = 1.0 * np.sin(2.0 * np.pi * 14.4 * self.times)
        samples = generate_samples(self.times, z=z, x=np.zeros_like(z))

        res = process_vibration_samples(
            samples,
            audio_pcm16=synthetic_audio(tones, MAINS_HUM),
            audio_sample_rate=AUDIO_RATE,
        )

        self.assertEqual(res["frequency_status"], "clear")
        self.assertAlmostEqual(res["dominant_hz"], 14.4, delta=0.1)
        self.assertAlmostEqual(res["acoustic_hz"], 14.4, delta=0.1)


    def test_15_accelerometer_limit_exceeded(self):
        """Torno a 41.7 Hz (se ve en 18.3) y taladro a 25.5 Hz rebasan el límite; el compresor a 14.4 no."""
        def check(freq, amp=1.0):
            z = amp * np.sin(2.0 * np.pi * freq * self.times)
            return process_vibration_samples(generate_samples(self.times, z=z, x=np.zeros_like(z)))

        self.assertTrue(check(41.7)["accel_limit_exceeded"])
        self.assertTrue(check(25.5, 0.3)["accel_limit_exceeded"])
        compressor = check(14.4)
        self.assertFalse(compressor["accel_limit_exceeded"])
        self.assertEqual(compressor["accel_limit_hz"], 27)
        self.assertEqual(compressor["accel_limit_rpm"], 1620)

if __name__ == "__main__":
    unittest.main()



# ---------------------------------------------------------------------------
# Tiempos del navegador: cada teléfono entrega el sensor distinto
# ---------------------------------------------------------------------------

def _phone_samples(rate=60.0, seconds=30.0, f=20.0, jitter_ms=0.0, burst=1, drop=0.0, gap=None, seed=1):
    """El sensor mide a ritmo fijo; el navegador marca cuando entrega."""
    rng = np.random.default_rng(seed)
    n = int(rate * seconds)
    true_t = np.arange(n) / rate
    value = 0.6 * np.sin(2 * np.pi * f * true_t)
    recv = true_t.copy()
    if burst > 1:  # varios eventos juntos con el tiempo del último
        recv = np.repeat(true_t[burst - 1::burst], burst)[:n] + np.tile(np.arange(burst) * 1e-4, n)[:n]
    recv = recv + rng.normal(0, jitter_ms / 1000.0, n)
    keep = rng.random(n) >= drop
    if gap:
        keep &= ~((true_t > gap[0]) & (true_t < gap[1]))
    return [
        {"t": float(recv[i] * 1000 + 5000), "x": float(value[i]), "y": 0.0, "z": 0.0}
        for i in range(n) if keep[i]
    ]


@pytest.mark.parametrize(
    "case",
    [
        dict(jitter_ms=3.0),             # Chrome Android
        dict(burst=2),                   # eventos en ráfagas de 2
        dict(burst=3),                   # ráfagas de 3
        dict(drop=0.10),                 # 10 % de eventos perdidos
        dict(rate=100.0, f=35.0, jitter_ms=2.0),  # iPhone a 100 Hz
    ],
)
def test_tiempos_irregulares_no_cambian_amplitud_ni_muestreo(case):
    rate = case.get("rate", 60.0)
    f = case.get("f", 20.0)
    result = process_vibration_samples(_phone_samples(**case))
    assert result["dominant_hz"] == pytest.approx(f, abs=0.3)
    assert result["sample_rate_hz"] == pytest.approx(rate, rel=0.02)
    # 0.6 / sqrt(2) = 0.42 (antes salía 0.16 a 0.31 con ráfagas o jitter)
    assert result["rms_ms2"] == pytest.approx(0.42, abs=0.03)


def test_hueco_se_reporta():
    result = process_vibration_samples(_phone_samples(gap=(10.0, 16.0)))
    assert result["data_gap_s"] == pytest.approx(6.0, abs=0.2)
    assert result["dominant_hz"] == pytest.approx(20.0, abs=0.3)


def test_microfono_15_s_llega_completo():
    # El celular graba 15 s (a 48 kHz como máximo): caben en el límite del
    # serializer y el servidor no los recorta
    from apps.vibration.acoustic import decode_pcm16
    from apps.vibration.serializers import AnalyzeRequestSerializer

    audio = synthetic_audio([(30.0, 0.3)], seconds=15.0)
    assert len(audio) <= AnalyzeRequestSerializer().fields["audio_pcm16"].max_length
    assert len(decode_pcm16(audio, AUDIO_RATE)) == 15 * AUDIO_RATE
