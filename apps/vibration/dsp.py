"""Procesamiento digital de señales (DSP) para acelerómetro en SMAV.

Implementa la especificación técnica de la Sección 7 del Libro Maestro:
- 7.1 Remuestreo temporal uniforme basado en la mediana de delta t.
- 7.2 Filtrado pasa-banda Butterworth orden 4 (2 Hz a 0.45*fs).
- 7.2 Espectro Welch con ventana Hann, traslape 50% y zero-padding a 8*fs.
- 7.2 Detección de picos dominantes con find_peaks (prominencia >= 4x mediana).
- 7.3 Resolución de alias con RPM de placa de motor.
- 7.4 Semáforo por aceleración RMS y detección de impactos (factor de cresta > 4).
- 7.5 Frecuencia por micrófono como resultado aparte (apps.vibration.acoustic).
- 7.6 Respuesta estandarizada del endpoint /api/analyze/.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np
import scipy.signal

from .acoustic import analyze_audio

# Límites defensivos
MIN_SAMPLES = 8
MAX_SAMPLES = 15000
MIN_DURATION_S = 0.5
MAX_DURATION_S = 65.0

# Umbrales del semáforo INAHER (Sección 7.4)
RMS_LEVEL_LOW_MAX = 0.5
RMS_LEVEL_MEDIUM_MAX = 2.0

# 7.3: para confirmar la placa el pico debe tener al menos esta fracción de la
# potencia del pico dominante (-10 dB). Descarta lóbulos laterales de la ventana
# Hann, que en señales limpias pasan el criterio de 4x la mediana.
PLACA_MIN_REL_POWER = 0.10
# Picos para comprobar al micrófono: hasta 3 % de la potencia del mayor
# (el doble del giro suele ser más débil que el giro)
CROSS_MIN_REL_POWER = 0.03

# Separación mínima entre dos golpes contados
IMPACT_MIN_GAP_S = 0.2

# ¿Se movió el celular? Movimiento lento (menos de 1 Hz) mayor a esto. La
# máquina vibra arriba de 2 Hz y casi no pasa este filtro; tomar, deslizar o
# inclinar el celular sí. En máquinas de golpe se compara contra el pico.
MOVED_CUTOFF_HZ = 1.0
MOVED_DRIFT_MS2 = 1.2
MOVED_IMPACT_RATIO = 0.2

# Puntos de las gráficas del reporte
SPECTRUM_POINTS = 160
WAVEFORM_POINTS = 500


def _cross_check_peaks(
    axes: list[np.ndarray],
    valid_slice: slice,
    fs: float,
    f_low: float,
    *,
    nperseg: int,
    noverlap: int,
    nfft: int,
) -> list[float]:
    """Picos fuertes del acelerómetro de f_low a 0.5*fs (en Hz), del más
    fuerte al más débil."""

    variances = [float(np.var(axis[valid_slice])) for axis in axes]
    signal = axes[int(np.argmax(variances))]
    if len(signal) < 8 or max(variances) <= 0:
        return []
    freqs, psd = scipy.signal.welch(
        signal,
        fs=fs,
        window="hann",
        nperseg=min(nperseg, len(signal)),
        noverlap=min(noverlap, len(signal) // 2),
        nfft=max(nfft, min(nperseg, len(signal))),
        scaling="spectrum",
    )
    band = (freqs >= f_low) & (freqs <= 0.5 * fs)
    if not np.any(band):
        return []
    df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0
    peaks, _ = scipy.signal.find_peaks(
        psd,
        prominence=4.0 * float(np.median(psd[band])),
        distance=max(1, int(round(1.0 / df))),
    )
    peaks = [p for p in peaks if band[p]]
    top = max((psd[p] for p in peaks), default=0.0)
    strong = sorted(
        (p for p in peaks if psd[p] >= CROSS_MIN_REL_POWER * top),
        key=lambda p: psd[p],
        reverse=True,
    )
    return [round(float(_parabolic_interpolation(freqs, psd, p)), 2) for p in strong]


def _parabolic_interpolation(
    freqs: np.ndarray,
    psd: np.ndarray,
    peak_idx: int,
) -> float:
    """Afina la frecuencia de un pico usando interpolación parabólica (±0.05 Hz)."""
    if 0 < peak_idx < len(psd) - 1:
        alpha = float(psd[peak_idx - 1])
        beta = float(psd[peak_idx])
        gamma = float(psd[peak_idx + 1])
        denom = alpha - 2.0 * beta + gamma
        if abs(denom) > 1e-12:
            delta = 0.5 * (alpha - gamma) / denom
            df = float(freqs[1] - freqs[0])
            return float(freqs[peak_idx] + delta * df)
    return float(freqs[peak_idx])


# El sensor mide con un reloj fijo (una «rejilla» de tiempos cada T s). Si
# al menos esta fracción de las muestras cae cerca de una rejilla, se usa;
# si no, se confía en los tiempos del navegador tal cual.
LATTICE_MIN_COHERENCE = 0.35
MIN_FS_HZ = 10.0
MAX_FS_HZ = 250.0


def _lattice_coherence(t: np.ndarray, periods: np.ndarray) -> np.ndarray:
    """Qué tanto caen los tiempos sobre una rejilla de cada periodo (0 a 1)."""

    # Por bloques: una matriz completa (periodos x muestras) pesaba ~70 MB
    rows = max(1, 400_000 // max(len(t), 1))
    out = np.empty(len(periods))
    for start in range(0, len(periods), rows):
        block = periods[start:start + rows]
        phases = np.exp(2j * np.pi * t[None, :] / block[:, None])
        out[start:start + rows] = np.abs(phases.mean(axis=1))
    return out


def _find_sensor_period(t: np.ndarray, spacing: float) -> tuple[float, float]:
    """Periodo del reloj del sensor y qué tan claro es.

    El periodo real nunca es mayor que el espaciado promedio (perder eventos
    solo lo agranda) y se busca hasta poco más de la mitad: así las ráfagas
    y los eventos perdidos no lo confunden. Primero en los primeros
    segundos (rejilla gruesa) y luego con toda la medición (fina).
    """

    low, high = 0.55 * spacing, 1.02 * spacing
    head = t[t <= t[0] + 4.0]
    if len(head) < 8:
        head = t
    span = max(float(head[-1] - head[0]), spacing)

    step = spacing * spacing / (2 * np.pi * span) / 4
    grid = np.arange(low, high, max(step, 1e-7))
    if len(grid) > 4000:
        grid = np.linspace(low, high, 4000)
    best = float(grid[int(np.argmax(_lattice_coherence(head, grid)))])

    width = 3 * (grid[1] - grid[0] if len(grid) > 1 else step)
    fine = np.linspace(best - width, best + width, 301)
    fine = fine[fine > 0]
    coherence = _lattice_coherence(t, fine)
    index = int(np.argmax(coherence))
    # Aún más fino si la medición es larga
    width2 = 3 * (fine[1] - fine[0])
    finer = np.linspace(fine[index] - width2, fine[index] + width2, 201)
    coherence2 = _lattice_coherence(t, finer)
    index2 = int(np.argmax(coherence2))
    return float(finer[index2]), float(coherence2[index2])


def _regular_sensor_times(times_s: np.ndarray) -> tuple[np.ndarray, float, float]:
    """Tiempos del sensor a partir de los tiempos del navegador.

    El navegador marca cada evento cuando lo entrega: con variación de unos
    ms, en ráfagas (varios eventos juntos) o saltándose algunos. Se busca la
    rejilla del reloj del sensor y cada muestra se acomoda en su lugar de la
    rejilla; los lugares vacíos (eventos perdidos o pausas) se rellenan al
    remuestrear. Devuelve (tiempos, fs, segundos sin datos).
    """

    n = len(times_s)
    duration = float(times_s[-1] - times_s[0])
    if n < 2 or duration <= 0:
        raise ValueError("Intervalos de tiempo inválidos entre muestras.")

    spacing = duration / (n - 1)
    t = times_s - times_s[0]
    period, coherence = _find_sensor_period(t, spacing)

    if coherence < LATTICE_MIN_COHERENCE or not (
        1.0 / MAX_FS_HZ <= period <= 1.0 / MIN_FS_HZ
    ):
        # Sin rejilla clara: tiempos del navegador, ritmo por el promedio
        fs = float(np.clip(1.0 / spacing, MIN_FS_HZ, MAX_FS_HZ))
        return times_s, fs, 0.0

    # Fase de la rejilla y lugar de cada muestra
    offset = float(
        np.angle(np.mean(np.exp(2j * np.pi * t / period))) / (2 * np.pi) * period
    )
    ticks = np.round((t - offset) / period).astype(np.int64)

    # Ráfagas: varias muestras llegan juntas con el tiempo de la última; se
    # recorren hacia atrás (de la última a la primera) y luego se asegura
    # que ningún lugar se repita
    for i in range(n - 2, -1, -1):
        if ticks[i] >= ticks[i + 1]:
            ticks[i] = ticks[i + 1] - 1
    for i in range(1, n):
        if ticks[i] <= ticks[i - 1]:
            ticks[i] = ticks[i - 1] + 1

    ticks -= ticks[0]
    corrected = times_s[0] + ticks * period
    missing = int(ticks[-1] - (n - 1))
    return corrected, 1.0 / period, max(missing, 0) * period


def _event_peak_time(mag: np.ndarray, t: np.ndarray, start: int, end: int) -> float:
    """Momento del pico de un golpe (entre su primera y última muestra)."""

    segment = mag[start:end + 1]
    return float(t[start + int(np.argmax(segment))])


def _waveform(signal: np.ndarray, t_uniform: np.ndarray) -> list[list[float]]:
    """La señal de la medición reducida a pocos puntos para la gráfica.

    Cada tramo conserva su valor más grande (con signo) para que los golpes
    no se pierdan al reducir.
    """

    if len(signal) == 0:
        return []
    t = t_uniform - t_uniform[0]
    buckets = np.array_split(np.arange(len(signal)), min(WAVEFORM_POINTS, len(signal)))
    scale = float(np.max(np.abs(signal))) or 1.0
    points = []
    for bucket in buckets:
        if len(bucket) == 0:
            continue
        i = bucket[int(np.argmax(np.abs(signal[bucket])))]
        points.append([round(float(t[i]), 3), round(float(signal[i]) / scale, 4)])
    return points


def process_vibration_samples(
    samples: Sequence[dict[str, Any]],
    rpm_placa: float | int | None = None,
    gravity_included: bool = False,
    user_agent: str = "",
    audio_pcm16: str | None = None,
    audio_sample_rate: int | None = None,
) -> dict[str, Any]:
    """Procesa una serie temporal de muestras del acelerómetro y devuelve métricas completas."""
    if not samples or len(samples) < MIN_SAMPLES:
        raise ValueError(
            f"Se necesitan al menos {MIN_SAMPLES} muestras para el análisis."
        )

    if len(samples) > MAX_SAMPLES:
        raise ValueError(
            f"No se pueden procesar más de {MAX_SAMPLES} muestras."
        )

    # 1. Extracción y validación numérica
    raw_times = np.array([float(s["t"]) for s in samples], dtype=float)
    raw_x = np.array([float(s.get("x", 0.0)) for s in samples], dtype=float)
    raw_y = np.array([float(s.get("y", 0.0)) for s in samples], dtype=float)
    raw_z = np.array([float(s.get("z", 0.0)) for s in samples], dtype=float)

    if not all(
        np.all(np.isfinite(arr))
        for arr in (raw_times, raw_x, raw_y, raw_z)
    ):
        raise ValueError("Las muestras contienen valores numéricos inválidos.")

    # Orden temporal estricto
    order = np.argsort(raw_times)
    times = raw_times[order]
    x = raw_x[order]
    y = raw_y[order]
    z = raw_z[order]

    # Tiempo en segundos relativos
    times_s = (times - times[0]) / 1000.0
    duration_s = float(times_s[-1] - times_s[0])

    if duration_s <= 0:
        raise ValueError("La duración de la muestra debe ser mayor a cero.")

    # 7.2.1: Tiempos reales del sensor. El navegador marca cada evento cuando
    # lo entrega, no cuando el sensor midió: con variación de unos ms o con
    # eventos en ráfagas la onda se deforma (la amplitud bajaba hasta 60 %) y
    # la mediana de 1/dt daba 250 Hz en un celular de 60 Hz. El sensor mide a
    # ritmo fijo, así que se reconstruye una línea de tiempo uniforme y los
    # tiempos del navegador solo sirven para encontrar huecos.
    times_s, fs, gap_s = _regular_sensor_times(times_s)
    duration_s = float(times_s[-1] - times_s[0])

    # Malla temporal uniforme
    num_uniform_points = int(round(duration_s * fs)) + 1
    t_uniform = np.linspace(times_s[0], times_s[-1], num_uniform_points)
    x_u = np.interp(t_uniform, times_s, x)
    y_u = np.interp(t_uniform, times_s, y)
    z_u = np.interp(t_uniform, times_s, z)

    # 7.2.2: Quitar media de cada eje
    x_d = x_u - np.mean(x_u)
    y_d = y_u - np.mean(y_u)
    z_d = z_u - np.mean(z_u)

    # 7.2.4: Banda de análisis Butterworth orden 4 (2 Hz a 0.45*fs)
    f_low = 2.0
    f_high = 0.45 * fs

    if f_high > f_low and len(x_d) > 15:
        b, a = scipy.signal.butter(4, [f_low, f_high], btype="bandpass", fs=fs)
        x_filt = scipy.signal.filtfilt(b, a, x_d)
        y_filt = scipy.signal.filtfilt(b, a, y_d)
        z_filt = scipy.signal.filtfilt(b, a, z_d)

        # Amplitud: solo pasa-altos de 2 Hz. El tope de 0.45*fs es para el
        # espectro; aplicado aquí borraría la vibración entre 27 y 30 Hz
        # (taladro a 1,720 rpm) y el semáforo diría "Baja" (decisión 4).
        b_hp, a_hp = scipy.signal.butter(4, f_low, btype="highpass", fs=fs)
        x_amp = scipy.signal.filtfilt(b_hp, a_hp, x_d)
        y_amp = scipy.signal.filtfilt(b_hp, a_hp, y_d)
        z_amp = scipy.signal.filtfilt(b_hp, a_hp, z_d)
    else:
        x_filt, y_filt, z_filt = x_d, y_d, z_d
        x_amp, y_amp, z_amp = x_d, y_d, z_d

    # Margen para descartar transitorios de inicio/fin del filtro IIR (0.5 s)
    transient_margin = min(int(round(0.5 * fs)), len(x_filt) // 4)
    if len(x_filt) > 2 * transient_margin:
        valid_slice = slice(transient_margin, -transient_margin)
    else:
        valid_slice = slice(None)

    # 7.2.5: RMS y pico sobre la señal filtrada (pasa-altos 2 Hz) en 3D
    mag_amp = np.sqrt(x_amp**2 + y_amp**2 + z_amp**2)
    mag_eval = mag_amp[valid_slice]

    rms_ms2 = float(np.sqrt(np.mean(mag_eval**2)))
    peak_ms2 = float(np.max(mag_eval)) if len(mag_eval) > 0 else 0.0

    # 7.2.10: Factor de cresta y detección de golpes
    crest = float(peak_ms2 / rms_ms2) if rms_ms2 > 1e-6 else 0.0
    impacts = bool(crest > 4.0)

    # Golpes en la medición: eventos separados (>= 0.2 s) que pasan de la
    # mitad del pico y de 3x el RMS. Solo se cuentan si hubo golpes.
    impact_count = 0
    impact_times_s: list[float] = []
    t_eval = t_uniform[valid_slice] - t_uniform[0]
    if impacts and len(mag_eval) > 0:
        threshold = max(3.0 * rms_ms2, 0.5 * peak_ms2)
        min_gap = max(1, int(round(IMPACT_MIN_GAP_S * fs)))
        last_index = -min_gap - 1
        event_start = None
        for index in np.flatnonzero(mag_eval > threshold):
            index = int(index)
            if index - last_index > min_gap:
                if event_start is not None:
                    impact_times_s.append(_event_peak_time(mag_eval, t_eval, event_start, last_index))
                impact_count += 1
                event_start = index
            last_index = index
        if event_start is not None:
            impact_times_s.append(_event_peak_time(mag_eval, t_eval, event_start, last_index))

    # ¿Se movió el celular? Movimiento lento en los tres ejes
    moved_drift = 0.0
    if len(x_d) > 15 and fs > 2.5 * MOVED_CUTOFF_HZ:
        b_lp, a_lp = scipy.signal.butter(2, MOVED_CUTOFF_HZ, btype="lowpass", fs=fs)
        # Recorrido de ida y vuelta del movimiento lento en cada eje
        ranges = []
        for axis in (x_d, y_d, z_d):
            slow = scipy.signal.filtfilt(b_lp, a_lp, axis)[valid_slice]
            ranges.append(float(np.ptp(slow)) if len(slow) else 0.0)
        moved_drift = float(np.sqrt(sum(r * r for r in ranges)))
    moved_limit = MOVED_DRIFT_MS2
    if impacts:
        moved_limit = max(moved_limit, MOVED_IMPACT_RATIO * peak_ms2)
    moved = moved_drift > moved_limit

    # 7.4: Semáforo
    if rms_ms2 < RMS_LEVEL_LOW_MAX:
        level = "low"
    elif rms_ms2 <= RMS_LEVEL_MEDIUM_MAX:
        level = "medium"
    else:
        level = "high"

    # 7.2.3: Para el espectro usar el eje de mayor varianza
    variances = [
        float(np.var(x_filt[valid_slice])),
        float(np.var(y_filt[valid_slice])),
        float(np.var(z_filt[valid_slice])),
    ]
    axes_filt = [x_filt, y_filt, z_filt]
    spectral_signal = axes_filt[int(np.argmax(variances))]

    # 7.2.6: Espectro con Welch (Hann, 4 s, traslape 50%, zero-padding 8*fs)
    nperseg = min(len(spectral_signal), int(round(4.0 * fs)))
    if nperseg < 8:
        nperseg = len(spectral_signal)
    noverlap = nperseg // 2
    nfft = max(nperseg, int(round(8.0 * fs)))

    freqs, psd = scipy.signal.welch(
        spectral_signal,
        fs=fs,
        window="hann",
        nperseg=nperseg,
        noverlap=noverlap,
        nfft=nfft,
        scaling="spectrum",
    )

    # 7.2.7: Búsqueda de picos dominantes en banda 2 Hz a 0.45*fs
    band_mask = (freqs >= f_low) & (freqs <= f_high)
    df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0
    min_distance = max(1, int(round(1.0 / df)))

    detected_peaks: list[int] = []
    if np.any(band_mask):
        median_psd = float(np.median(psd[band_mask]))
        prominence = 4.0 * median_psd
        raw_peaks, _ = scipy.signal.find_peaks(
            psd,
            prominence=prominence,
            distance=min_distance,
        )
        detected_peaks = [p for p in raw_peaks if f_low <= freqs[p] <= f_high]

    dominant_hz: float | None = None
    # Pico más fuerte del acelerómetro, sin importar la placa (medición guiada)
    accel_peak_hz: float | None = None
    frequency_status = "unclear"
    frequency_message = "No se detectó una frecuencia clara."
    frequency_note: str | None = None

    if detected_peaks:
        # Pico con mayor potencia espectral
        best_peak = max(detected_peaks, key=lambda p: psd[p])
        f_refined = _parabolic_interpolation(freqs, psd, best_peak)
        if f_refined <= 0.45 * fs:
            accel_peak_hz = round(f_refined, 1)

        # 7.2.8: Cerca del límite (0.40*fs < f <= 0.45*fs)
        if 0.40 * fs < f_refined <= 0.45 * fs:
            dominant_hz = round(f_refined, 1)
            frequency_status = "near_limit"
            frequency_message = "Cerca del límite del celular."
        elif f_refined <= 0.40 * fs:
            dominant_hz = round(f_refined, 1)
            frequency_status = "clear"
            frequency_message = "Frecuencia clara."

            # Nota para f > 0.30*fs si no hay placa
            if f_refined > 0.30 * fs and not rpm_placa:
                reflejo_teorico = abs(f_refined - fs)
                frequency_note = (
                    f"Podría ser reflejo de {reflejo_teorico:.1f} Hz; "
                    "captura las rpm de placa para confirmar."
                )

    # Picos fuertes del acelerómetro (descarta lóbulos de la ventana Hann)
    max_peak_power = max((psd[p] for p in detected_peaks), default=0.0)
    strong_peaks = [
        p for p in detected_peaks
        if psd[p] >= PLACA_MIN_REL_POWER * max_peak_power
    ]

    # Picos fuertes del acelerómetro hasta la mitad de sus lecturas por
    # segundo: sirven para comprobar lo que oye el micrófono (medición guiada
    # con «No sé»). Aquí sí cuenta la franja de 0.45 a 0.50*fs, porque lo que
    # se compara es en dónde debe verse la vibración, no su frecuencia real.
    # Se usa la señal con solo el pasa-altos de 2 Hz (el espectro de arriba
    # tiene el tope de 0.45*fs y borra esa franja).
    accel_peaks_hz = _cross_check_peaks(
        [x_amp, y_amp, z_amp], valid_slice, fs, f_low,
        nperseg=nperseg, noverlap=noverlap, nfft=nfft,
    )

    # 7.5: Frecuencia por micrófono, como resultado aparte.
    # No se cruza con el acelerómetro: la frecuencia, el estado y la
    # amplitud de arriba salen solo del acelerómetro.
    acoustic_hz: float | None = None
    acoustic_harmonics = 0
    acoustic_stable: bool | None = None
    acoustic_chart: list[dict[str, float]] = []
    acoustic_chart_max_hz = 0.0
    if audio_pcm16 and audio_sample_rate:
        acoustic = analyze_audio(audio_pcm16, int(audio_sample_rate))
        acoustic_stable = acoustic["acoustic_stable"]
        acoustic_chart = acoustic["acoustic_spectrum"]
        acoustic_chart_max_hz = acoustic["acoustic_spectrum_max_hz"]
        if acoustic["acoustic_hz"] is not None:
            acoustic_hz = round(acoustic["acoustic_hz"], 1)
            acoustic_harmonics = acoustic["acoustic_harmonics"]

    # 7.3: Verificación y resolución de alias con RPM de placa
    matched_peak_hz: float | None = None
    if rpm_placa and float(rpm_placa) > 0:
        rpm_val = float(rpm_placa)
        fn = rpm_val / 60.0

        # Candidatos esperados por réplica/alias en muestreo discreto
        candidates = [fn, abs(fn - fs), abs(fn - 2.0 * fs), fn + fs]
        # Filtrar candidatos que caen dentro del ancho de banda medible del sensor
        valid_candidates = [
            c for c in candidates if 2.0 <= c <= 0.50 * fs
        ]

        matched_candidate: float | None = None

        # Solo cuentan picos que pasaron el criterio de prominencia (7.2.7).
        # Buscar el máximo local en ±5 % sin ese criterio confirma la placa
        # con fuga espectral aunque la máquina gire a otra velocidad.
        for c in valid_candidates:
            for p in strong_peaks:
                peak_f = _parabolic_interpolation(freqs, psd, p)
                if abs(peak_f - c) / c <= 0.05:
                    matched_candidate = c
                    matched_peak_hz = peak_f
                    break
            if matched_candidate is not None:
                break

        if matched_candidate is not None and matched_peak_hz is not None:
            # Caso 1: Coincide con candidato plegado (alias)
            if abs(matched_candidate - fn) / fn > 0.05:
                dominant_hz = round(fn, 1)
                frequency_status = "aliased_confirmed"
                frequency_message = (
                    f"{fn:.1f} Hz ≈ {int(round(rpm_val))} rpm. "
                    f"El celular lo ve reflejado en {matched_peak_hz:.1f} Hz "
                    "por su límite de muestreo; coincide con la placa."
                )
            # Caso 2: Coincide directamente dentro de rango
            else:
                dominant_hz = round(matched_peak_hz, 1)
                frequency_status = "confirmed"
                frequency_message = "Coincide con la placa."
        else:
            # La frecuencia no se confirma: no se pasa al selector (decisión 2)
            dominant_hz = None
            frequency_note = None
            frequency_status = "not_found"
            frequency_message = (
                "No se detectó la frecuencia de placa. "
                "Revisa que el celular esté bien apoyado."
            )

    # Límite del acelerómetro: llega hasta 0.45*fs (27 Hz = 1,620 rpm a 60 Hz).
    # Más rápido, la frecuencia aparece reflejada (falsa). Se considera que la
    # máquina lo rebasa si la frecuencia está cerca del límite, si podría ser
    # un reflejo (> 0.30*fs) o si hay vibración sin una frecuencia clara.
    accel_limit_exceeded = bool(
        frequency_status == "near_limit"
        or (
            frequency_status == "clear"
            and dominant_hz is not None
            and dominant_hz > 0.30 * fs
        )
        or (frequency_status == "unclear" and level != "low")
    )
    accel_limit_hz = int(math.floor(f_high))

    dominant_rpm = (
        int(round(dominant_hz * 60.0))
        if dominant_hz is not None
        else None
    )

    # Espectro simplificado para la pantalla y la gráfica del reporte
    spectrum_max_points = SPECTRUM_POINTS
    nyquist_mask = (freqs >= 0.0) & (freqs <= 0.5 * fs)
    freqs_sub = freqs[nyquist_mask]
    psd_sub = psd[nyquist_mask]

    if len(freqs_sub) > spectrum_max_points:
        sub_indices = np.linspace(
            0,
            len(freqs_sub) - 1,
            spectrum_max_points,
            dtype=int,
        )
        spec_freqs = freqs_sub[sub_indices]
        spec_mags = psd_sub[sub_indices]
    else:
        spec_freqs = freqs_sub
        spec_mags = psd_sub

    max_val = float(np.max(spec_mags)) if len(spec_mags) > 0 else 1.0
    norm_val = max_val if max_val > 0 else 1.0

    spectrum_points = [
        {
            "hz": round(float(f), 2),
            "amp": round(float(m) / norm_val, 4),
        }
        for f, m in zip(spec_freqs, spec_mags)
    ]

    # Respuesta conforme a Sección 7.6
    # Incluye campos de compatibilidad para el modelo de base de datos VibrationMeasurement
    G_CONST = 9.80665
    rms_g = round(rms_ms2 / G_CONST, 4)
    peak_g = round(peak_ms2 / G_CONST, 4)

    return {
        "sample_rate_hz": round(fs, 1),
        "sample_count": int(len(t_uniform)),
        "duration_s": round(duration_s, 2),
        # Segundos sin datos del sensor (pausas del navegador)
        "data_gap_s": round(gap_s, 2),
        "rms_ms2": round(rms_ms2, 2),
        "rms_g": rms_g,
        "peak_ms2": round(peak_ms2, 2),
        "peak_g": peak_g,
        "crest": round(crest, 2),
        "impacts": impacts,
        "impact_count": impact_count,
        "impact_times_s": [round(t, 3) for t in impact_times_s],
        "waveform": _waveform(spectral_signal, t_uniform),
        "moved": moved,
        "moved_drift_ms2": round(moved_drift, 3),
        "level": level,
        "dominant_hz": dominant_hz,
        "dominant_rpm": dominant_rpm,
        "rpm": dominant_rpm if dominant_rpm is not None else 0.0,
        "frequency_status": frequency_status,
        "frequency_message": frequency_message,
        "frequency_note": frequency_note,
        "accel_peak_hz": accel_peak_hz,
        "accel_peaks_hz": accel_peaks_hz,
        "accel_matched_hz": (
            round(matched_peak_hz, 1)
            if matched_peak_hz is not None
            else None
        ),
        "f_min_hz": round(f_low, 1),
        "f_max_hz": round(f_high, 1),
        "accel_limit_exceeded": accel_limit_exceeded,
        "accel_limit_hz": accel_limit_hz,
        "accel_limit_rpm": accel_limit_hz * 60,
        "rpm_placa": float(rpm_placa) if rpm_placa else None,
        "gravity_included": gravity_included,
        "acoustic_hz": acoustic_hz,
        "acoustic_rpm": (
            int(round(acoustic_hz * 60.0))
            if acoustic_hz is not None
            else None
        ),
        "acoustic_harmonics": acoustic_harmonics,
        "acoustic_stable": acoustic_stable,
        "acoustic_spectrum": acoustic_chart,
        "acoustic_spectrum_max_hz": acoustic_chart_max_hz,
        "acoustic_used": bool(audio_pcm16 and audio_sample_rate),
        "velocity_rms_mms": 0.0,
        "velocity_peak_mms": 0.0,
        "spectrum": spectrum_points,
    }
