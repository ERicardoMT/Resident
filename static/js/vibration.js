// Medicion de vibraciones en el navegador (Android / iOS).
// Captura muestras del acelerometro con la API DeviceMotion.
// La señal se envía en UN SOLO POST al terminar los 10 s (Sección 7.1 del Libro Maestro).
// No se envían peticiones intermedias al servidor durante la captura.

(function () {
  "use strict";
  function cssColor(variableName, fallback) {
  var value = getComputedStyle(document.documentElement)
    .getPropertyValue(variableName)
    .trim();

  return value || fallback;
}

var COLORS = {
  primary: cssColor("--primary", "#063b68"),
  accent: cssColor("--accent", "#18a6d9"),
  muted: cssColor("--muted", "#64798b"),
  grid: cssColor("--line", "#d8e3eb"),
};

  var ANALYZE_URL = "/api/analyze/";
  // Sección 7.1: Sin POSTs intermedios. El análisis se realiza en un único
  // POST al finalizar la captura completa de 10 s.
  var WINDOW_MS = 3000; // ventana del osciloscopio en vivo (sin servidor)
  var MAX_SCOPE_POINTS = 300;
  var SIMPLE_MEASUREMENT_DURATION_MS = 10000;
  // Mínimo de muestras requeridas antes de enviar al servidor (Sección 7.1)
  var MIN_SAMPLES_TO_SEND = 400;
  // Frecuencia en vivo calculada en el celular (sin servidor), cada 500 ms
  var LIVE_TICK_MS = 500;

  var samples = []; // {t, x, y, z}
  // -----------------------------------------------------
// Medición completa de 10 segundos
// -----------------------------------------------------
  var measurementSamples = [];
  var completedMeasurementSamples = [];
  var isMeasurementCapturing = false;
  var measurementStartedAt = null;
  var scopeBuffer = []; // magnitud - 9.81 aprox, para el osciloscopio
  var running = false;
  var motionHandler = null;
  var measurementUnit = "acceleration";
  var latestAnalysis = null;

  // wakeLock: evita que la pantalla se apague durante la captura (Sección 7.1)
  var wakeLockSentinel = null;

  // Timer del contador en vivo (calculado en JS, sin peticiones al servidor)
  var liveReadoutTimer = null;

  // Bandera: indica si el sensor incluye gravedad estática (fallback en iOS)
  var gravityIncluded = false;

  // RPM de placa opcionales ingresadas por el usuario
  function getRpmPlaca() {
    var input = document.getElementById("rpm-placa-input");
    if (!input) return null;
    var val = parseFloat(input.value);
    return (isFinite(val) && val > 0) ? val : null;
  }

  // Adquiere o libera el wakeLock de pantalla
  function acquireWakeLock() {
    if (!("wakeLock" in navigator)) return;
    navigator.wakeLock.request("screen").then(function (lock) {
      wakeLockSentinel = lock;
    }).catch(function () {
      // El wakeLock es opcional; si falla, la medición continúa igual
    });
  }

  function releaseWakeLock() {
    if (wakeLockSentinel) {
      wakeLockSentinel.release().catch(function () {});
      wakeLockSentinel = null;
    }
  }

  // ---- Micrófono : solo aporta frecuencia ----
  // Graba los 10 s de la medición con el celular apoyado en el chasis y se envía
  // en el mismo POST final. Sin permiso de micrófono la medición sigue igual.
  var ACOUSTIC_DURATION_S = 10;
  var ACOUSTIC_MIN_S = 2;
  var acoustic = null;
  var lastAcousticPayload = null;

  // El AudioContext se crea dentro del clic: iOS lo exige para poder sonar/grabar
  function createAudioContextInGesture() {
    var AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (
      !AudioCtx
      || !navigator.mediaDevices
      || typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      return null;
    }
    try {
      var ctx = new AudioCtx();
      if (ctx.resume) ctx.resume().catch(function () {});
      return ctx;
    } catch (error) {
      return null;
    }
  }

  // Pide el micrófono antes de medir, para que el aviso de permiso
  // no aparezca a mitad de la medición y mueva el celular.
  function requestMicrophone(ctx) {
    if (!ctx) return Promise.resolve(null);
    return navigator.mediaDevices
      .getUserMedia({
        audio: {
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
        video: false,
      })
      .catch(function (error) {
        console.warn("[SMAV MIC] Sin micrófono:", error);
        return null;
      });
  }

  function startAcousticCapture(ctx, stream) {
    stopAcousticCapture();
    acoustic = { ctx: ctx, stream: stream, chunks: [], length: 0, rate: 0 };
    if (!ctx || !stream) return;

    acoustic.rate = ctx.sampleRate;
    var target = Math.round(ctx.sampleRate * ACOUSTIC_DURATION_S);

    // ScriptProcessor: funciona en Safari, Chrome y Firefox sin módulos extra
    var source = ctx.createMediaStreamSource(stream);
    var processor = ctx.createScriptProcessor(4096, 1, 1);
    var mute = ctx.createGain();
    mute.gain.value = 0;

    processor.onaudioprocess = function (event) {
      if (!acoustic || acoustic.length >= target) return;
      var data = event.inputBuffer.getChannelData(0);
      var take = Math.min(data.length, target - acoustic.length);
      acoustic.chunks.push(new Float32Array(data.subarray(0, take)));
      acoustic.length += take;
      if (acoustic.length >= target) stopAcousticCapture();
    };

    source.connect(processor);
    processor.connect(mute);
    mute.connect(ctx.destination);

    acoustic.source = source;
    acoustic.processor = processor;
    acoustic.mute = mute;
  }

  // Apaga el micrófono; conserva lo grabado para el envío
  function stopAcousticCapture() {
    if (!acoustic) return;
    try {
      if (acoustic.processor) {
        acoustic.processor.onaudioprocess = null;
        acoustic.processor.disconnect();
      }
      if (acoustic.source) acoustic.source.disconnect();
      if (acoustic.mute) acoustic.mute.disconnect();
    } catch (error) {
      // ya desconectado
    }
    if (acoustic.stream) {
      acoustic.stream.getTracks().forEach(function (track) { track.stop(); });
      acoustic.stream = null;
    }
    if (acoustic.ctx && acoustic.ctx.state !== "closed" && acoustic.ctx.close) {
      acoustic.ctx.close().catch(function () {});
    }
    acoustic.processor = null;
    acoustic.source = null;
    acoustic.mute = null;
  }

  // ---- Lectura en vivo del micrófono (solo para el círculo) ----
  // Misma idea que el servidor (acoustic.py): picos entre 10 y 700 Hz y la
  // fundamental con más armónicos. El resultado final lo sigue dando el
  // servidor con los 10 s completos.
  var LIVE_AC_WINDOW_S = 3;
  var LIVE_AC_RATE = 2000;
  var LIVE_AC_NFFT = 16384;
  var LIVE_AC_F_MIN = 10;
  var LIVE_AC_F_MAX = 700;

  function fftInPlace(re, im) {
    var n = re.length;
    for (var i = 1, j = 0; i < n; i++) {
      var bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        var tr = re[i]; re[i] = re[j]; re[j] = tr;
        var ti = im[i]; im[i] = im[j]; im[j] = ti;
      }
    }
    for (var len = 2; len <= n; len <<= 1) {
      var ang = -2 * Math.PI / len;
      var wr = Math.cos(ang);
      var wi = Math.sin(ang);
      for (var k = 0; k < n; k += len) {
        var cr = 1;
        var ci = 0;
        for (var m = 0; m < len / 2; m++) {
          var a = k + m;
          var b = a + len / 2;
          var xr = re[b] * cr - im[b] * ci;
          var xi = re[b] * ci + im[b] * cr;
          re[b] = re[a] - xr; im[b] = im[a] - xi;
          re[a] += xr; im[a] += xi;
          var ncr = cr * wr - ci * wi;
          ci = cr * wi + ci * wr;
          cr = ncr;
        }
      }
    }
  }

  function isMainsHz(f) {
    var k = Math.round(f / 60);
    return k >= 1 && Math.abs(f - k * 60) <= 0.5;
  }

  function liveFundamental(peaks) {
    var harmonics = peaks.filter(function (p) { return !isMainsHz(p); });
    var best = null;
    var bestCount = 0;
    var candidates = [];
    harmonics.forEach(function (p) {
      [1, 2, 3, 4].forEach(function (n) {
        var c = p / n;
        if (c >= LIVE_AC_F_MIN && c <= LIVE_AC_F_MAX && !isMainsHz(c)) {
          candidates.push(c);
        }
      });
    });
    candidates.sort(function (x, y) { return x - y; });
    candidates.forEach(function (c) {
      var matched = {};
      var count = 0;
      harmonics.forEach(function (p) {
        var k = Math.round(p / c);
        if (k >= 1 && k <= 11 && !matched[k] && Math.abs(p - k * c) <= 0.01 * k * c) {
          matched[k] = p;
          count += 1;
        }
      });
      if (count >= 3 && count >= bestCount) {
        var sum = 0;
        Object.keys(matched).forEach(function (k) { sum += matched[k] / Number(k); });
        best = sum / count;
        bestCount = count;
      }
    });
    return best;
  }

  // {hz, db}: hz es null si todavía no hay una fundamental clara
  function liveAcousticReading() {
    if (!acoustic || !acoustic.rate || !acoustic.chunks.length) return null;

    var rate = acoustic.rate;
    var need = Math.min(acoustic.length, Math.round(rate * LIVE_AC_WINDOW_S));
    if (need < rate) return null;

    // Últimas muestras del audio grabado
    var raw = new Float32Array(need);
    var pos = need;
    for (var c = acoustic.chunks.length - 1; c >= 0 && pos > 0; c--) {
      var chunk = acoustic.chunks[c];
      var take = Math.min(chunk.length, pos);
      raw.set(chunk.subarray(chunk.length - take), pos - take);
      pos -= take;
    }

    // Nivel de sonido del último medio segundo (dB respecto al máximo)
    var tail = Math.min(raw.length, Math.round(rate / 2));
    var energy = 0;
    for (var e = raw.length - tail; e < raw.length; e++) energy += raw[e] * raw[e];
    var db = 10 * Math.log10(energy / tail + 1e-12);

    // Promedio por bloques: baja a ~2 kHz (sobra para 10–700 Hz)
    var step = Math.max(1, Math.floor(rate / LIVE_AC_RATE));
    var fs = rate / step;
    var n = Math.min(Math.floor(raw.length / step), LIVE_AC_NFFT);
    var re = new Float64Array(LIVE_AC_NFFT);
    var im = new Float64Array(LIVE_AC_NFFT);
    var mean = 0;
    for (var i = 0; i < n; i++) {
      var s = 0;
      for (var q = 0; q < step; q++) s += raw[i * step + q];
      re[i] = s / step;
      mean += re[i];
    }
    mean /= n;
    for (var h = 0; h < n; h++) {
      re[h] = (re[h] - mean) * (0.5 - 0.5 * Math.cos(2 * Math.PI * h / (n - 1)));
    }
    fftInPlace(re, im);

    var df = fs / LIVE_AC_NFFT;
    var lo = Math.ceil(LIVE_AC_F_MIN / df);
    var hi = Math.min(Math.floor(LIVE_AC_F_MAX / df), LIVE_AC_NFFT / 2 - 2);
    var mag = new Float64Array(hi + 2);
    var band = [];
    var maxMag = 0;
    for (var b = lo - 1; b <= hi + 1; b++) {
      mag[b] = Math.sqrt(re[b] * re[b] + im[b] * im[b]);
      if (b >= lo && b <= hi) {
        band.push(mag[b]);
        if (mag[b] > maxMag) maxMag = mag[b];
      }
    }
    if (maxMag <= 0) return { hz: null, db: db };

    band.sort(function (x, y) { return x - y; });
    var floor = 4 * band[Math.floor(band.length / 2)];
    var minDist = Math.max(1, Math.round(1 / df));

    var found = [];
    for (var p = lo; p <= hi; p++) {
      if (
        mag[p] > mag[p - 1] && mag[p] >= mag[p + 1]
        && mag[p] >= floor && mag[p] >= 0.01 * maxMag
      ) {
        found.push(p);
      }
    }
    found.sort(function (x, y) { return mag[y] - mag[x]; });

    var chosen = [];
    found.forEach(function (idx) {
      if (chosen.length >= 11) return;
      for (var z = 0; z < chosen.length; z++) {
        if (Math.abs(chosen[z] - idx) < minDist) return;
      }
      chosen.push(idx);
    });

    var peaks = chosen.map(function (idx) {
      var a = mag[idx - 1], bb = mag[idx], cc = mag[idx + 1];
      var den = a - 2 * bb + cc;
      var delta = Math.abs(den) > 1e-12 ? 0.5 * (a - cc) / den : 0;
      return (idx + delta) * df;
    });

    return { hz: liveFundamental(peaks), db: db };
  }

  // PCM 16 bits little-endian en base64, como lo espera el servidor
  function buildAcousticPayload() {
    if (!acoustic || !acoustic.rate || acoustic.length < acoustic.rate * ACOUSTIC_MIN_S) {
      return null;
    }

    var pcm = new Int16Array(acoustic.length);
    var offset = 0;
    acoustic.chunks.forEach(function (chunk) {
      for (var i = 0; i < chunk.length; i++) {
        var s = Math.max(-1, Math.min(1, chunk[i]));
        pcm[offset++] = s < 0 ? s * 32768 : s * 32767;
      }
    });

    var bytes = new Uint8Array(pcm.buffer);
    var binary = "";
    for (var j = 0; j < bytes.length; j += 0x8000) {
      binary += String.fromCharCode.apply(null, bytes.subarray(j, j + 0x8000));
    }

    return {
      audio_pcm16: btoa(binary),
      audio_sample_rate: Math.round(acoustic.rate),
    };
  }

  // Frecuencia en vivo calculada en el celular con los últimos 3 s.
  // Solo anima el contador; el resultado final lo calcula el servidor
  // con las muestras completas (sin POSTs durante la captura, decisión 11).
  var LIVE_MIN_HZ = 2;
  var LIVE_STEP_HZ = 0.25;

  function computeLiveFrequency(sampleSet) {
    var n = sampleSet.length;
    if (n < 30) return null;

    var spanS = (sampleSet[n - 1].t - sampleSet[0].t) / 1000;
    if (spanS <= 0) return null;
    var maxHz = 0.45 * ((n - 1) / spanS);

    // Eje de mayor varianza, sin la media (gravedad y offset)
    var axes = ["x", "y", "z"];
    var best = null;
    var bestVar = -1;
    axes.forEach(function (axis) {
      var mean = 0;
      sampleSet.forEach(function (s) { mean += s[axis]; });
      mean /= n;
      var v = 0;
      sampleSet.forEach(function (s) { v += (s[axis] - mean) * (s[axis] - mean); });
      if (v > bestVar) {
        bestVar = v;
        best = sampleSet.map(function (s) { return s[axis] - mean; });
      }
    });
    if (bestVar <= 0) return null;

    // DFT directa con los tiempos reales de cada muestra
    var t0 = sampleSet[0].t;
    var peakHz = null;
    var peakPower = 0;
    for (var f = LIVE_MIN_HZ; f <= maxHz; f += LIVE_STEP_HZ) {
      var re = 0;
      var im = 0;
      for (var i = 0; i < n; i++) {
        var phase = 2 * Math.PI * f * (sampleSet[i].t - t0) / 1000;
        re += best[i] * Math.cos(phase);
        im -= best[i] * Math.sin(phase);
      }
      var power = re * re + im * im;
      if (power > peakPower) {
        peakPower = power;
        peakHz = f;
      }
    }
    return peakHz;
  }

  function updateLiveReadout() {
    if (!els.hz) return;
    var hz = computeLiveFrequency(samples);
    els.hz.textContent = hz === null ? "0.0" : hz.toFixed(1);
  }

  function startLiveReadout() {
    stopLiveReadout();
    if (els.hz) els.hz.textContent = "0.0";
    liveReadoutTimer = setInterval(updateLiveReadout, LIVE_TICK_MS);
  }

  function stopLiveReadout() {
    if (liveReadoutTimer !== null) {
      clearInterval(liveReadoutTimer);
      liveReadoutTimer = null;
    }
  }

  function startFullMeasurementCapture() {
    measurementSamples = [];
    completedMeasurementSamples = [];

    measurementStartedAt = null;
    isMeasurementCapturing = true;
}


function stopFullMeasurementCapture() {
    isMeasurementCapturing = false;

    if (!measurementSamples.length) {
        completedMeasurementSamples = [];
        measurementStartedAt = null;

        return [];
    }

    var startTime = measurementSamples[0].t;

    completedMeasurementSamples =
        measurementSamples.filter(function (sample) {
            return (
                sample.t - startTime
                <= SIMPLE_MEASUREMENT_DURATION_MS
            );
        });

    measurementStartedAt = null;

    return completedMeasurementSamples.slice();
}


function cancelFullMeasurementCapture() {
    isMeasurementCapturing = false;

    measurementStartedAt = null;
    measurementSamples = [];
    completedMeasurementSamples = [];
}

  var els = {
    hz: document.getElementById("hz-value"),
    rpm: document.getElementById("stat-rpm"),
    fs: document.getElementById("stat-fs"),
    rms: document.getElementById("stat-rms"),
    peak: document.getElementById("stat-peak"),

    rmsLabel: document.getElementById(
  "stat-rms-label"
),

peakLabel: document.getElementById(
  "stat-peak-label"
),

unitDescription: document.getElementById(
  "measurement-unit-description"
),

unitButtons: document.querySelectorAll(
  "[data-vibration-unit]"
),
    dot: document.getElementById("status-dot"),
    statusText: document.getElementById("status-text"),
    start: document.getElementById("btn-start"),
    stop: document.getElementById("btn-stop"),
    pdf:
      document.getElementById(
        "btn-pdf"
      ),
  
    scope:
      document.getElementById(
        "scope"
    ),
    spectrum: document.getElementById("spectrum"),
        // Nueva vista sencilla
    simpleCard: document.getElementById(
      "measurement-simple-card"
    ),

    simpleKicker: document.getElementById(
      "measurement-simple-kicker"
    ),

    simpleHelp: document.getElementById(
      "measurement-simple-help"
    ),

    simpleProgressBarFill: document.getElementById(
      "measurement-simple-progressbar-fill"
    ),

    advancedPanel: document.getElementById(
      "measurement-advanced"
    ),
  };

  var scopeCtx = els.scope.getContext("2d");
  var specCtx = els.spectrum.getContext("2d");

  function setStatus(text, live) {
    els.statusText.textContent = text;
    els.dot.classList.toggle("live", !!live);
  }

  function now() {
    return performance.now();
  }


var SMAV_SIMPLE_TICK_MS =
  100;

var smavSimpleTimer =
  null;

var smavSimpleStartedAt =
  0;

  
function smavSetSimpleMeasuring() {

  if (els.simpleKicker) {

    els.simpleKicker.textContent =
      "MIDIENDO...";

  }


  if (els.simpleHelp) {

    els.simpleHelp.textContent =
      "Mantén el teléfono quieto · 10 segundos";

  }
}

function smavSetSimpleError(
  message
) {

  if (els.simpleKicker) {

    els.simpleKicker.textContent =
      "MEDICIÓN NO VÁLIDA";

  }


  if (els.simpleHelp) {

    els.simpleHelp.textContent =
      message
      ||
      "No se pudo completar la medición.";

  }


  if (els.simpleProgressBarFill) {

    els.simpleProgressBarFill.style.width =
      "0%";

  }

  setRingProgress(0);
}




function smavSetSimpleFinished() {

  if (els.simpleKicker) {

    els.simpleKicker.textContent =
      "MEDICIÓN COMPLETADA";

  }


  if (els.simpleHelp) {

    els.simpleHelp.textContent =
      "Resultado obtenido en 10 segundos";

  }


  if (els.simpleProgressBarFill) {

    els.simpleProgressBarFill.style.width =
      "100%";

  }

  setRingProgress(1);
}


// Anillo de progreso de los 10 s (circunferencia 2·π·64 ≈ 402)
var RING_LENGTH = 402;

function setRingProgress(fraction) {

  var ring =
    document.getElementById(
      "measurement-simple-ring-progress"
    );

  if (!ring) {
    return;
  }

  // Con unidad "px": Safari ignora números sin unidad en el estilo
  ring.style.strokeDashoffset =
    (RING_LENGTH * (1 - Math.max(0, Math.min(1, fraction)))) + "px";
}


function smavStopSimpleMeasurementUi() {

  if (
    smavSimpleTimer !== null
  ) {

    clearInterval(
      smavSimpleTimer
    );

    smavSimpleTimer =
      null;
  }
}

function smavStartSimpleMeasurementUi() {

  smavStopSimpleMeasurementUi();



  var bar =
    els.simpleProgressBarFill;

  var help =
    els.simpleHelp;


  smavSimpleStartedAt =
    Date.now();


  if (bar) {

    bar.style.width =
      "0%";

  }

  setRingProgress(0);


  smavSetSimpleMeasuring();


  smavSimpleTimer =
    setInterval(
      function () {

        var elapsed =
          Date.now()
          -
          smavSimpleStartedAt;


        var progress =
          elapsed
          /
          SIMPLE_MEASUREMENT_DURATION_MS


        progress =
          Math.max(
            0,
            Math.min(
              1,
              progress
            )
          );


        var percentage =
          progress * 100;


        if (bar) {

          bar.style.width =
            percentage + "%";

        }

        setRingProgress(progress);


        var remainingMilliseconds =
          Math.max(
            0,
            SIMPLE_MEASUREMENT_DURATION_MS
            -
            elapsed
          );


        var remainingSeconds =
          Math.ceil(
            remainingMilliseconds
            /
            1000
          );


        if (
          help
          &&
          progress < 1
        ) {

          help.textContent =
            "Mantén el teléfono quieto · "
            +
            remainingSeconds
            +
            (
              remainingSeconds === 1
                ? " segundo"
                : " segundos"
            );

        }


if (progress >= 1) {

  smavStopSimpleMeasurementUi();


  if (bar) {

    bar.style.width =
      "100%";

  }

  finalizeFullMeasurement();

}

      },
      SMAV_SIMPLE_TICK_MS
    );
}

  // =====================================================
  // VISTA SENCILLA DE MEDICIÓN
  // =====================================================

  function formatMeasurement(
  value,
  decimals,
  unit
) {
  if (
    typeof value !== "number"
    || !Number.isFinite(value)
  ) {
    return "— " + unit;
  }

  return (
    value.toFixed(decimals)
    + " "
    + unit
  );
}


function renderMeasurementUnit() {
  els.unitButtons.forEach(
    function (button) {
      var buttonUnit =
        button.getAttribute(
          "data-vibration-unit"
        );

      var isActive =
        buttonUnit === measurementUnit;

      button.classList.toggle(
        "is-active",
        isActive
      );

      button.setAttribute(
        "aria-pressed",
        isActive ? "true" : "false"
      );
    }
  );


  if (measurementUnit === "velocity") {
    els.rmsLabel.textContent =
      "RMS velocidad";

    els.peakLabel.textContent =
      "Pico velocidad";

    els.unitDescription.textContent =
      "Velocidad vibratoria integrada desde la aceleración";

    els.rms.textContent =
      formatMeasurement(
        latestAnalysis
          ? latestAnalysis.velocity_rms_mms
          : 0,
        3,
        "mm/s"
      );

    els.peak.textContent =
      formatMeasurement(
        latestAnalysis
          ? latestAnalysis.velocity_peak_mms
          : 0,
        3,
        "mm/s"
      );

    return;
  }


  els.rmsLabel.textContent =
    "RMS aceleración";

  els.peakLabel.textContent =
    "Pico aceleración";

  els.unitDescription.textContent =
    "Aceleración vibratoria";

  els.rms.textContent =
    formatMeasurement(
      latestAnalysis
        ? latestAnalysis.rms_ms2
        : 0,
      3,
      "m/s²"
    );

  els.peak.textContent =
    formatMeasurement(
      latestAnalysis
        ? latestAnalysis.peak_ms2
        : 0,
      3,
      "m/s²"
    );
}


function setMeasurementUnit(unit) {
  measurementUnit = (
    unit === "velocity"
      ? "velocity"
      : "acceleration"
  );

  renderMeasurementUnit();
}

  // ---- Captura de muestras reales ----
  function onMotion(event) {
    var a = event.acceleration;
    var incGravity = event.accelerationIncludingGravity;
    var hasLinear = !!(a && a.x !== null && a.x !== undefined);
    var hasGravity = !!(incGravity && incGravity.x !== null && incGravity.x !== undefined);

    // Calentamiento: el sensor recién encendido a veces manda las primeras
    // lecturas sin la aceleración lineal. Se espera a que se estabilice y
    // después se usa SIEMPRE el mismo tipo de lectura (mezclar las dos mete
    // un salto de 9.8 m/s² que arruinaba la primera medición).
    if (sensorWarmup) {
      noteWarmupSample(hasLinear, hasGravity);
      return;
    }

    var src;
    if (useLinearAcceleration) {
      if (!hasLinear) return;
      src = a;
    } else {
      if (!hasGravity) return;
      src = incGravity;
      gravityIncluded = true;
    }
    // Tiempo real del evento del sensor (Sección 7.1); el servidor remuestrea.
    // Solo se usa si está en la misma base que performance.now(): algunos
    // navegadores (Safari antiguo) lo dan en otra base o en cero, y mezclar
    // relojes vacía la ventana de muestras y congela el contador.
    var t = now();
    var ts = event.timeStamp;
    if (typeof ts === "number" && ts > 0 && Math.abs(t - ts) < 1000) {
      t = ts;
    }
    pushSample(src.x || 0, src.y || 0, src.z || 0, t);
  }

  function pushSample(x, y, z, t) {
    var sample = { t: t, x: x, y: y, z: z };
    samples.push(sample);
    // Guardar también la muestra en la medición
// completa de 10 segundos.
if (isMeasurementCapturing) {

    if (measurementStartedAt === null) {
        measurementStartedAt = t;
    }

    var measurementElapsed =
        t - measurementStartedAt;

    if (
        measurementElapsed
        <= SIMPLE_MEASUREMENT_DURATION_MS
    ) {
        measurementSamples.push(sample);
    }
}
    var mag = Math.sqrt(x * x + y * y + z * z);
    scopeBuffer.push(mag);
    if (scopeBuffer.length > MAX_SCOPE_POINTS) scopeBuffer.shift();
    // Descartamos muestras fuera de la ventana.
    var cutoff = t - WINDOW_MS;
    while (samples.length && samples[0].t < cutoff) samples.shift();
  }

  // ---- Dibujo del osciloscopio ----
  function drawScope() {
    var c = scopeCtx;
    var w = els.scope.width;
    var h = els.scope.height;
    c.clearRect(0, 0, w, h);
    // linea central
    c.strokeStyle = COLORS.grid;
    c.lineWidth = 1;
    c.beginPath();
    c.moveTo(0, h / 2);
    c.lineTo(w, h / 2);
    c.stroke();

    if (scopeBuffer.length < 2) return;
    // Normalizamos alrededor de la media.
    var mean = 0;
    for (var i = 0; i < scopeBuffer.length; i++) mean += scopeBuffer[i];
    mean /= scopeBuffer.length;
    var maxDev = 0.5;
    for (var j = 0; j < scopeBuffer.length; j++) {
      var d = Math.abs(scopeBuffer[j] - mean);
      if (d > maxDev) maxDev = d;
    }

    c.strokeStyle = COLORS.accent;
    c.lineWidth = 2;
    c.beginPath();
    for (var k = 0; k < scopeBuffer.length; k++) {
      var x = (k / (MAX_SCOPE_POINTS - 1)) * w;
      var norm = (scopeBuffer[k] - mean) / maxDev; // -1..1
      var y = h / 2 - norm * (h / 2 - 8);
      if (k === 0) c.moveTo(x, y);
      else c.lineTo(x, y);
    }
    c.stroke();
  }

  function drawSpectrum(spectrum, dominantHz) {
    var c = specCtx;
    var w = els.spectrum.width;
    var h = els.spectrum.height;
    c.clearRect(0, 0, w, h);
    if (!spectrum || !spectrum.length) return;

    var n = spectrum.length;
    var gap = 3;
    var barW = (w - gap * (n + 1)) / n;

    for (var i = 0; i < n; i++) {
      var amp = spectrum[i].amp; // 0..1
      var barH = Math.max(2, amp * (h - 26));
      var x = gap + i * (barW + gap);
      var y = h - barH - 18;
      var isPeak = Math.abs(spectrum[i].hz - dominantHz) < 0.01;
      c.fillStyle = isPeak ? COLORS.accent : COLORS.primary;
      c.globalAlpha = isPeak ? 1 : 0.55;
      c.fillRect(x, y, barW, barH);
    }
    c.globalAlpha = 1;

    // Sin frecuencia clara no hay etiqueta de pico.
    if (typeof dominantHz !== "number") return;

    // Etiqueta del pico.
    c.fillStyle = COLORS.muted;
    c.font = "12px Montserrat, sans-serif";
    c.textAlign = "center";
    c.fillText(dominantHz.toFixed(1) + " Hz", w / 2, h - 4);
  }

// =====================================================
// RESULTADOS VISUALES DE LA MEDICIÓN
// =====================================================

var currentMeasurementFolio = "";

var currentMeasurementToken = "";

function createMeasurementToken() {

  if (
    window.crypto
    &&
    typeof window.crypto.randomUUID
      === "function"
  ) {

    return window.crypto.randomUUID();

  }


  return (
    "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx"
  ).replace(
    /[xy]/g,
    function (character) {

      var random =
        Math.random() * 16 | 0;

      var value =
        character === "x"
          ? random
          : (
              random & 0x3
            ) | 0x8;

      return value.toString(16);

    }
  );
}


function hideMeasurementResult() {

  var result =
    document.getElementById(
      "measurement-result"
    );

  if (result) {
    result.hidden = true;
  }
}


function updateMeasurementFolioDisplay() {

  var folio =
    document.getElementById(
      "measurement-result-folio"
    );

  if (folio) {
    folio.textContent =
      currentMeasurementFolio
        ? "Folio " + currentMeasurementFolio
        : "Genera el PDF para obtener tu folio";
  }
}


// Miles con coma: 2502 -> "2,502"
function formatThousands(value) {

  return String(
    Math.round(value)
  ).replace(
    /\B(?=(\d{3})+(?!\d))/g,
    ","
  );
}


function setResultText(id, text) {

  var element =
    document.getElementById(id);

  if (!element) {
    return null;
  }

  element.textContent =
    text || "";

  element.hidden =
    !text;

  return element;
}


var RESULT_LEVELS = {
  low: { label: "BAJA", cls: "is-low" },
  medium: { label: "MEDIA", cls: "is-medium" },
  high: { label: "ALTA", cls: "is-high" },
};


// =====================================================
// MEDICIÓN GUIADA
// Primero se pregunta, después se mide. Las respuestas deciden
// el sensor; el servidor decide qué sigue (apps/vibration/guided.py)
// y esta pantalla solo lo muestra.
// =====================================================

var ACCEL_RPM_LIMIT = 1600;
var MIN_RPM = 60;
var MAX_RPM = 30000;

var guidedAnswers = {
  machine: null,
  rpm: null,          // rpm escritas (placa, rpm de trabajo o bandas rápida)
  rpmUnknown: false,  // «No la encuentro» / «No sé»
  speed: null,        // bandas: slow | fast | unknown
  belts: null,        // respuesta a la pregunta de bandas (2.3)
};

// La opción con la que se llenó el segundo dato
var guidedConfirmedMachine = null;

// "not_needed" | "used" | "skipped" | "denied" | "failed"
var micStatus = "not_needed";

// Muestras y análisis del acelerómetro de la medición actual
var pendingAccelSamples = null;
var pendingAccelData = null;

var micPhaseTimer = null;
var micPhaseStartedAt = 0;
var isMicPhaseRunning = false;

var guidedEls = {
  root: document.getElementById("guided"),
  summaryText: document.getElementById("guided-summary-text"),
  change: document.getElementById("guided-change"),
  machineContinue: document.getElementById("guided-machine-continue"),
  secondContinue: document.getElementById("guided-second-continue"),
  secondTitle: document.getElementById("guided-second-title-text"),
  speed: document.getElementById("guided-speed"),
  rpmBlock: document.getElementById("guided-rpm"),
  rpmInput: document.getElementById("guided-rpm-input"),
  rpmLabel: document.getElementById("guided-rpm-label"),
  rpmHelp: document.getElementById("guided-rpm-help"),
  rpmUnknown: document.getElementById("guided-rpm-unknown"),
  rpmPresets: document.getElementById("guided-rpm-presets"),
  rpmError: document.getElementById("guided-rpm-error"),
  plan1: document.getElementById("guided-plan-1"),
  plan2: document.getElementById("guided-plan-2"),
  impactTip: document.getElementById("guided-impact-tip"),
  primary: document.getElementById("guided-primary"),
  secondary: document.getElementById("guided-secondary"),
};


function scrollToElement(element) {

  if (!element || !element.scrollIntoView) {
    return;
  }

  window.setTimeout(function () {
    element.scrollIntoView({ behavior: "smooth", block: "start" });
  }, 120);
}


// Muestra solo lo que corresponde a la fase:
// machine (1.1) · second (1.2–1.4) · ready (1.5) · result (3.x / 4.x)
function setGuidedPhase(phase) {

  if (guidedEls.root) {
    guidedEls.root.setAttribute("data-phase", phase);
  }

  document
    .querySelectorAll("[data-guided-show]")
    .forEach(function (element) {
      var phases =
        element.getAttribute("data-guided-show").split(" ");
      element.hidden = phases.indexOf(phase) === -1;
    });

  if (phase !== "result") {
    hideMeasurementResult();
  }
}


function isRpmValid(value) {
  return (
    typeof value === "number"
    && isFinite(value)
    && value >= MIN_RPM
    && value <= MAX_RPM
  );
}


// Las rpm que indicó el cliente (null si no las dio)
function declaredRpm() {

  var a = guidedAnswers;

  if (a.machine === "direct" || a.machine === "variable") {
    return a.rpmUnknown ? null : a.rpm;
  }

  if (a.machine === "belts" && a.speed === "fast") {
    return a.rpm;
  }

  return null;
}


// Lo que viaja al servidor junto con las muestras
function guidedPayload() {

  if (!guidedAnswers.machine) {
    return null;
  }

  return {
    machine: guidedAnswers.machine,
    rpm: declaredRpm(),
    speed:
      guidedAnswers.machine === "belts"
        ? guidedAnswers.speed
        : null,
    belts: guidedAnswers.belts,
    mic: micStatus,
  };
}


function guidedSummaryText() {

  var a = guidedAnswers;
  var rpm = declaredRpm();
  var rpmText = rpm ? formatThousands(rpm) + " rpm" : "rpm sin dato";

  if (a.machine === "direct") {
    return "Motor directo · " + rpmText;
  }

  if (a.machine === "variable") {
    return "Velocidad variable · " + rpmText;
  }

  if (a.machine === "belts") {
    if (a.speed === "slow") {
      return "Con bandas · menos de 1,600 rpm";
    }
    if (a.speed === "fast" && rpm) {
      return "Con bandas · " + rpmText;
    }
    return "Con bandas, poleas o pistones";
  }

  if (a.machine === "impact") {
    return "De golpe";
  }

  return "Otra o no sé";
}


function renderSummary(text) {

  if (guidedEls.summaryText) {
    guidedEls.summaryText.textContent =
      text || guidedSummaryText();
  }
}


// «Así la vamos a medir»
function renderPlan() {

  var a = guidedAnswers;
  var rpm = declaredRpm();
  var first = "Acelerómetro · 10 s · nivel de vibración";
  var second;

  if (a.machine === "impact") {
    first = "Acelerómetro · 10 s · nivel, pico y golpes";
    second =
      "Sin frecuencia: en una máquina de golpe cuentan el pico "
      + "y los golpes";
  } else if (a.machine === "belts" && a.speed === "slow") {
    second =
      "Sin micrófono: a menos de 1,600 rpm el acelerómetro lee "
      + "la frecuencia";
  } else if (
    a.machine === "unknown"
    || (a.machine === "belts" && a.speed === "unknown")
    || (
      (a.machine === "direct" || a.machine === "variable")
      && a.rpmUnknown
    )
  ) {
    second =
      "Sin micrófono: te mostramos la lectura, sin comprobar";
  } else if (rpm && rpm <= ACCEL_RPM_LIMIT) {
    second =
      "Micrófono solo si vibra muy poco · comprueba las rpm";
  } else {
    second =
      "Micrófono · 10 s en silencio · comprueba las rpm";
  }

  if (guidedEls.plan1) {
    guidedEls.plan1.textContent = first;
  }

  if (guidedEls.plan2) {
    guidedEls.plan2.textContent = second;
  }
}


function secondStepComplete() {

  var a = guidedAnswers;

  if (a.machine === "direct" || a.machine === "variable") {
    return a.rpmUnknown || isRpmValid(a.rpm);
  }

  if (a.machine === "belts") {
    if (a.speed === "fast") {
      return isRpmValid(a.rpm);
    }
    return a.speed !== null;
  }

  return true;
}


function renderSecondStep() {

  var a = guidedAnswers;
  var machine = a.machine;

  if (guidedEls.secondTitle) {
    guidedEls.secondTitle.textContent = {
      direct: "RPM de la placa del motor",
      variable: "¿A cuántas rpm está trabajando?",
      belts: "¿A qué velocidad gira la máquina, no el motor?",
    }[machine] || "";
  }

  if (guidedEls.speed) {
    guidedEls.speed.hidden = machine !== "belts";
  }

  var showRpm =
    machine === "direct"
    || machine === "variable"
    || (machine === "belts" && a.speed === "fast");

  if (guidedEls.rpmBlock) {
    guidedEls.rpmBlock.hidden = !showRpm;
  }

  if (guidedEls.rpmLabel) {
    guidedEls.rpmLabel.textContent = {
      direct: "RPM de la placa",
      variable: "RPM de trabajo",
      belts: "RPM de la máquina",
    }[machine] || "RPM";
  }

  if (guidedEls.rpmHelp) {
    guidedEls.rpmHelp.textContent = {
      direct: "Búscalo en la placa del motor: aparece como RPM o r/min.",
      variable:
        "En un CNC es el valor S del programa. En un torno o "
        + "taladro, la posición de la palanca o de la banda.",
      belts: "Las rpm de la máquina, no las del motor.",
    }[machine] || "";
  }

  if (guidedEls.rpmInput) {
    guidedEls.rpmInput.placeholder =
      machine === "direct" ? "1750" : "2500";
  }

  if (guidedEls.rpmUnknown) {
    guidedEls.rpmUnknown.hidden =
      machine !== "direct" && machine !== "variable";
    guidedEls.rpmUnknown.textContent =
      machine === "direct" ? "No la encuentro" : "No sé";
    guidedEls.rpmUnknown.setAttribute(
      "aria-pressed",
      String(!!a.rpmUnknown)
    );
  }

  // 1.2: atajos de rpm de placa, solo en motor directo
  if (guidedEls.rpmPresets) {
    guidedEls.rpmPresets.hidden = machine !== "direct";
    guidedEls.rpmPresets
      .querySelectorAll("[data-plate-rpm]")
      .forEach(function (button) {
        button.setAttribute(
          "aria-pressed",
          String(
            !a.rpmUnknown
            && a.rpm === Number(button.getAttribute("data-plate-rpm"))
          )
        );
      });
  }

  document
    .querySelectorAll("input[name='guided-speed']")
    .forEach(function (input) {
      input.checked = input.value === a.speed;
      input.closest(".guided-option").classList.toggle(
        "is-selected",
        input.checked
      );
    });

  if (guidedEls.rpmInput) {
    var typed = parseFloat(guidedEls.rpmInput.value);
    if (a.rpm !== null && typed !== a.rpm) {
      guidedEls.rpmInput.value = a.rpm;
    }
    if (a.rpm === null && !a.rpmUnknown && isNaN(typed)) {
      guidedEls.rpmInput.value = "";
    }
  }

  if (guidedEls.rpmError) {
    var raw = guidedEls.rpmInput ? guidedEls.rpmInput.value : "";
    guidedEls.rpmError.hidden =
      !showRpm
      || raw === ""
      || a.rpmUnknown
      || isRpmValid(a.rpm);
  }

  if (guidedEls.secondContinue) {
    guidedEls.secondContinue.disabled = !secondStepComplete();
  }

  renderSummary();
  renderPlan();
}


// Borra la medición anterior: con respuestas nuevas se mide de nuevo
// (acelerómetro y, si hace falta, micrófono) sin recargar la página.
function resetMeasurementState() {

  if (isMicPhaseRunning) {
    stopMicPhase();
  }

  if (running) {
    stop();
  }

  pendingAccelSamples = null;
  pendingAccelData = null;
  micStatus = "not_needed";
  lastAcousticPayload = null;
  latestAnalysis = null;
  guidedAnswers.belts = null;

  measurementSamples = [];
  completedMeasurementSamples = [];
  samples = [];
  scopeBuffer = [];

  currentMeasurementFolio = "";
  updateMeasurementFolioDisplay();

  setMicModalVisible(false);
  setModalVisible("measurement-belts-modal", false);
  hideMeasurementResult();

  if (els.simpleKicker) {
    els.simpleKicker.textContent = "LISTO PARA MEDIR";
  }

  if (els.simpleHelp) {
    els.simpleHelp.textContent =
      "Coloca el teléfono y pulsa Iniciar medición.";
  }

  if (els.simpleProgressBarFill) {
    els.simpleProgressBarFill.style.width = "0%";
  }

  setRingProgress(0);
  setRingCaption("Frecuencia dominante", "");

  if (els.hz) {
    els.hz.textContent = "0.0";
  }

  els.start.disabled = false;
  els.stop.disabled = true;
  els.pdf.disabled = true;

  setStatus("Listo para medir", false);

  drawScope();
  drawSpectrum([], 0);
}


// «Cambiar respuesta»: la pregunta vuelve a empezar en blanco
function resetGuidedAnswers() {

  guidedAnswers.machine = null;
  guidedAnswers.rpm = null;
  guidedAnswers.rpmUnknown = false;
  guidedAnswers.speed = null;
  guidedAnswers.belts = null;
  guidedConfirmedMachine = null;

  document
    .querySelectorAll("input[name='guided-machine'], input[name='guided-speed']")
    .forEach(function (input) {
      input.checked = false;
      var option = input.closest(".guided-option");
      if (option) {
        option.classList.remove("is-selected");
      }
    });

  if (guidedEls.rpmInput) {
    guidedEls.rpmInput.value = "";
  }

  if (guidedEls.machineContinue) {
    guidedEls.machineContinue.disabled = true;
  }
}


function changeAnswers() {

  resetMeasurementState();
  resetGuidedAnswers();
  setGuidedPhase("machine");
  scrollToElement(guidedEls.root);
}


// Paso 1.5: listo para medir. Cualquier medición anterior se borra:
// con las respuestas nuevas se vuelve a medir.
function goToReady() {

  resetMeasurementState();

  renderSummary();
  renderPlan();

  if (guidedEls.impactTip) {
    guidedEls.impactTip.hidden = guidedAnswers.machine !== "impact";
  }

  setGuidedPhase("ready");

  scrollToElement(guidedEls.root);
}


function needsSecondStep(machine) {
  return (
    machine === "direct"
    || machine === "variable"
    || machine === "belts"
  );
}


function continueFromMachine() {

  var machine = guidedAnswers.machine;

  if (!machine) {
    return;
  }

  // Otra opción: el segundo dato empieza de cero
  if (machine !== guidedConfirmedMachine) {
    guidedAnswers.rpm = null;
    guidedAnswers.rpmUnknown = false;
    guidedAnswers.speed = null;
    if (guidedEls.rpmInput) {
      guidedEls.rpmInput.value = "";
    }
  }

  guidedConfirmedMachine = machine;
  guidedAnswers.belts = null;

  if (needsSecondStep(machine)) {
    setGuidedPhase("second");
    renderSecondStep();
    scrollToElement(guidedEls.root);
    return;
  }

  goToReady();
}


function continueFromSecond() {

  if (!secondStepComplete()) {
    return;
  }

  guidedAnswers.belts = null;
  goToReady();
}


// =====================================================
// RESPUESTA DEL SERVIDOR: VENTANA O RESULTADO
// =====================================================

function analyzingUi() {

  if (els.simpleKicker) {
    els.simpleKicker.textContent = "ANALIZANDO...";
  }

  setStatus("Analizando...", true);
}


// Vuelve a evaluar las mismas muestras con las respuestas actuales
function reevaluateMeasurement() {

  if (!pendingAccelSamples) {
    return;
  }

  analyzingUi();

  analyzeSampleSet(pendingAccelSamples)
    .then(handleGuidedResponse)
    .catch(function (error) {
      console.error("[SMAV GUIADA]", error);
      showGuidedError(
        "No se pudo procesar la medición. "
        + "Intenta realizarla nuevamente."
      );
    });
}


function handleGuidedResponse(data) {

  updateReadout(data);

  pendingAccelData = data;

  smavSetSimpleFinished();

  setStatus("Medición completada", false);

  var guided = data.guided;

  if (guided && guided.step === "mic") {
    openMicWindow(guided);
    return;
  }

  if (guided && guided.step === "belts_question") {
    openBeltsWindow(guided);
    return;
  }

  showGuidedResult(data);
}


function setModalVisible(id, visible) {

  var modal =
    document.getElementById(id);

  if (modal) {
    modal.hidden = !visible;
  }

  if (visible && modal) {
    var first = modal.querySelector("button");
    if (first) {
      window.setTimeout(function () { first.focus(); }, 60);
    }
  }
}


function setMicModalVisible(visible) {
  setModalVisible("measurement-mic-modal", visible);
}


// 2.1 / 2.2: hay que comprobar las rpm con el micrófono
function openMicWindow(guided) {

  setResultText("measurement-limit-title", guided.window_title);
  setResultText("measurement-limit-text", guided.window_text);

  setStatus("Falta comprobar las rpm.", false);

  setMicModalVisible(true);
}


// 2.3: vibración fuerte más lenta que el motor
function openBeltsWindow(guided) {

  setResultText(
    "guided-belts-reading",
    guided.reading_hz.toFixed(1)
    + " Hz · "
    + formatThousands(guided.reading_rpm)
    + " rpm"
  );

  setResultText(
    "guided-belts-motor",
    "Tu motor gira a " + formatThousands(guided.motor_rpm) + " rpm."
  );

  setModalVisible("measurement-belts-modal", true);
}


function answerBelts(answer) {

  setModalVisible("measurement-belts-modal", false);

  guidedAnswers.belts = answer;

  reevaluateMeasurement();
}


// «Ver resultado sin comprobar»
function skipMicrophoneMeasurement() {

  setMicModalVisible(false);

  micStatus = "skipped";
  lastAcousticPayload = null;

  reevaluateMeasurement();
}


var BADGE_TEXT = {
  confirmed: "✓ Confirmada",
  accel: "✓ Medida con el acelerómetro",
  impact: "Medición de golpes",
  pending: "Por confirmar",
};


function setGuidedAction(button, action, label) {

  if (!button) {
    return;
  }

  button.hidden = !action;
  button.textContent = label || "";
  button.setAttribute("data-action", action || "");
}


function renderGuidedLines(title, lines) {

  var box = document.getElementById("guided-lines-box");
  var list = document.getElementById("guided-lines");

  if (!box || !list) {
    return;
  }

  setResultText("guided-lines-title", title);

  list.textContent = "";

  (lines || []).forEach(function (line) {
    var item = document.createElement("li");
    item.className = "is-" + (line.kind || "info");

    var text = document.createElement("span");

    if (line.label) {
      var label = document.createElement("strong");
      label.textContent = line.label + " ";
      text.appendChild(label);
    }

    text.appendChild(document.createTextNode(line.text || ""));
    item.appendChild(text);
    list.appendChild(item);
  });

  box.hidden = !(lines && lines.length);
}


function showResultCard() {

  var result =
    document.getElementById("measurement-result");

  setGuidedPhase("result");

  if (result) {
    result.hidden = false;
    scrollToElement(result);
  }
}


// Una sola tarjeta con su etiqueta (3.1 – 4.3)
function showGuidedResult(data) {

  var guided = data.guided || null;

  // Cada resultado tiene su propio PDF y folio
  currentMeasurementToken = createMeasurementToken();
  currentMeasurementFolio = "";
  updateMeasurementFolioDisplay();

  renderSummary(guided ? guided.summary : "");

  var isImpact = guided && guided.status === "impact";

  // ---- Nivel de vibración ----
  var level =
    RESULT_LEVELS[data.level] || RESULT_LEVELS.low;

  var levelChip =
    document.getElementById("measurement-result-level");

  if (levelChip) {
    levelChip.textContent = "VIBRACIÓN " + level.label;
    levelChip.className = "measurement-result-level " + level.cls;
    levelChip.hidden = !!isImpact;
  }

  setResultText("measurement-result-rms", data.rms_ms2.toFixed(2) + " m/s²");
  setResultText("measurement-result-peak", data.peak_ms2.toFixed(2) + " m/s²");
  setResultText("measurement-result-hits", String(data.impact_count || 0));

  var hits = document.getElementById("measurement-result-hits-wrap");
  if (hits) {
    hits.hidden = !isImpact;
  }

  setResultText(
    "guided-level-note",
    guided && guided.level_note
      ? "El celular mide el nivel hasta unas 1,600 rpm. "
        + "En una máquina tan rápida el valor real puede ser mayor."
      : ""
  );

  var vibration =
    document.getElementById("measurement-result-vibration");

  if (vibration) {
    vibration.hidden = false;
  }

  // ---- Frecuencia ----
  var hz = guided ? guided.frequency_hz : data.dominant_hz;
  var rpm = guided ? guided.frequency_rpm : data.dominant_rpm;
  var caption = guided ? guided.frequency_caption : "";

  var frequencyValue =
    document.getElementById("guided-frequency-value");

  if (frequencyValue) {
    frequencyValue.classList.toggle("is-text", typeof hz !== "number");
  }

  if (typeof hz === "number") {
    setResultText(
      "guided-frequency-value",
      hz.toFixed(1) + " Hz · " + formatThousands(rpm) + " rpm"
    );
    setResultText("guided-frequency-caption", caption);
  } else {
    setResultText(
      "guided-frequency-value",
      caption || "Sin frecuencia clara"
    );
    setResultText("guided-frequency-caption", "");
  }

  // ---- Etiqueta ----
  var badge = document.getElementById("guided-badge");

  if (badge) {
    var status = guided ? guided.status : "";
    badge.textContent = BADGE_TEXT[status] || "";
    badge.setAttribute("data-status", status);
    badge.hidden = !BADGE_TEXT[status];
  }

  // ---- Cómo la comprobamos ----
  renderGuidedLines(
    guided ? guided.lines_title : "",
    guided ? guided.lines : []
  );

  setResultText("guided-advice", guided ? guided.advice : "");

  // ---- Botones ----
  var action = guided ? guided.action : "pdf";

  setGuidedAction(
    guidedEls.primary,
    action,
    guided ? guided.action_label : "PDF y folio"
  );

  if (guided && guided.secondary_action) {
    setGuidedAction(
      guidedEls.secondary,
      guided.secondary_action,
      guided.secondary_label
    );
  } else if (action === "pdf") {
    setGuidedAction(guidedEls.secondary, "remeasure", "Medir de nuevo");
  } else {
    setGuidedAction(guidedEls.secondary, "pdf", "PDF y folio");
  }

  showResultCard();
}


// La medición no se pudo completar
function showGuidedError(message) {

  pendingAccelData = null;

  var vibration =
    document.getElementById("measurement-result-vibration");

  if (vibration) {
    vibration.hidden = true;
  }

  setResultText("measurement-result-folio", "");
  setResultText("guided-frequency-value", "Sin lectura");

  var frequencyValue =
    document.getElementById("guided-frequency-value");

  if (frequencyValue) {
    frequencyValue.classList.add("is-text");
  }
  setResultText("guided-frequency-caption", "");
  setResultText("guided-advice", "");

  var badge = document.getElementById("guided-badge");
  if (badge) {
    badge.hidden = true;
  }

  renderGuidedLines("Qué pasó", [
    { kind: "fail", label: "", text: message },
    {
      kind: "info",
      label: "",
      text:
        "Apoya bien el teléfono sobre la máquina encendida "
        + "y vuelve a medir.",
    },
  ]);

  setGuidedAction(guidedEls.primary, "remeasure", "Medir de nuevo");
  setGuidedAction(guidedEls.secondary, "", "");

  showResultCard();
}


function runGuidedAction(action) {

  if (action === "pdf") {
    downloadMeasurementPdf();
    return;
  }

  if (action === "remeasure") {
    setGuidedPhase("ready");
    scrollToElement(els.simpleCard);
    handleStartMeasurement();
    return;
  }

  if (action === "mic") {
    lastAcousticPayload = null;
    startMicrophoneMeasurement();
    return;
  }

  if (action === "answer") {
    changeAnswers();
    return;
  }

  if (action === "speed" || action === "rpm") {
    setGuidedPhase("second");
    renderSecondStep();
    scrollToElement(guidedEls.root);
  }
}


function initGuided() {

  // 1.1: opciones
  document
    .querySelectorAll("input[name='guided-machine']")
    .forEach(function (input) {
      input.addEventListener("change", function () {
        guidedAnswers.machine = input.value;

        document
          .querySelectorAll("input[name='guided-machine']")
          .forEach(function (other) {
            other.closest(".guided-option").classList.toggle(
              "is-selected",
              other.checked
            );
          });

        if (guidedEls.machineContinue) {
          guidedEls.machineContinue.disabled = false;
        }
      });
    });

  // «···» abre los demás ejemplos sin elegir la opción (1.1b)
  document
    .querySelectorAll(".guided-more")
    .forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();

        var examples = button.closest(".guided-option-examples");
        var more =
          examples && examples.querySelector(".guided-option-more-text");
        var open = button.getAttribute("aria-expanded") !== "true";

        if (more) {
          more.hidden = !open;
        }

        // El botón va pegado a la última palabra que se ve
        var tail = examples && examples.querySelector(
          "[data-more-tail='" + (open ? "open" : "closed") + "']"
        );
        if (tail) {
          tail.appendChild(button);
        }

        button.setAttribute("aria-expanded", String(open));
        button.textContent = open ? "Ver menos" : "···";
      });
    });

  if (guidedEls.machineContinue) {
    guidedEls.machineContinue.addEventListener("click", continueFromMachine);
  }

  // 1.2 / 1.3: rpm escritas a mano
  if (guidedEls.rpmInput) {
    guidedEls.rpmInput.addEventListener("input", function () {
      var value = parseFloat(guidedEls.rpmInput.value);
      guidedAnswers.rpm = isFinite(value) ? value : null;
      if (guidedEls.rpmInput.value !== "") {
        guidedAnswers.rpmUnknown = false;
      }
      renderSecondStep();
    });
  }

  // 1.2: atajos de rpm de placa (llenan el campo)
  if (guidedEls.rpmPresets) {
    guidedEls.rpmPresets
      .querySelectorAll("[data-plate-rpm]")
      .forEach(function (button) {
        button.addEventListener("click", function () {
          var value = Number(button.getAttribute("data-plate-rpm"));
          guidedAnswers.rpm = value;
          guidedAnswers.rpmUnknown = false;
          if (guidedEls.rpmInput) {
            guidedEls.rpmInput.value = value;
          }
          renderSecondStep();
        });
      });
  }

  if (guidedEls.rpmUnknown) {
    guidedEls.rpmUnknown.addEventListener("click", function () {
      guidedAnswers.rpmUnknown = !guidedAnswers.rpmUnknown;
      if (guidedAnswers.rpmUnknown) {
        guidedAnswers.rpm = null;
        if (guidedEls.rpmInput) {
          guidedEls.rpmInput.value = "";
        }
      }
      renderSecondStep();
    });
  }

  // 1.4: velocidad con bandas
  document
    .querySelectorAll("input[name='guided-speed']")
    .forEach(function (input) {
      input.addEventListener("change", function () {
        guidedAnswers.speed = input.value;
        renderSecondStep();
      });
    });

  if (guidedEls.secondContinue) {
    guidedEls.secondContinue.addEventListener("click", continueFromSecond);
  }

  // «Cambiar»
  if (guidedEls.change) {
    guidedEls.change.addEventListener("click", changeAnswers);
  }

  // 2.3: pregunta de bandas
  var beltsYes = document.getElementById("btn-belts-yes");
  var beltsNo = document.getElementById("btn-belts-no");

  if (beltsYes) {
    beltsYes.addEventListener("click", function () {
      answerBelts("yes");
    });
  }

  if (beltsNo) {
    beltsNo.addEventListener("click", function () {
      answerBelts("no");
    });
  }

  // Botones del resultado
  [guidedEls.primary, guidedEls.secondary].forEach(function (button) {
    if (button) {
      button.addEventListener("click", function () {
        runGuidedAction(button.getAttribute("data-action"));
      });
    }
  });

  setGuidedPhase("machine");
}


function setMicPhaseUi(progress, remainingSeconds) {

  if (els.simpleKicker) {
    els.simpleKicker.textContent =
      "MIDIENDO CON MICRÓFONO...";
  }

  if (els.simpleHelp) {
    els.simpleHelp.textContent =
      "Guarden silencio · "
      + remainingSeconds
      + (remainingSeconds === 1 ? " segundo" : " segundos");
  }

  if (els.simpleProgressBarFill) {
    els.simpleProgressBarFill.style.width =
      (progress * 100) + "%";
  }

  setRingProgress(progress);
}


// Texto bajo el número del círculo y título de la lectura
function setRingCaption(title, sub) {

  var caption = document.getElementById("hz-caption");
  var subLine = document.getElementById("hz-sub");

  if (caption) {
    caption.textContent = title;
  }

  if (subLine) {
    subLine.textContent = sub || "";
    subLine.hidden = !sub;
  }
}


var micLiveLastAt = 0;
var micLiveLastHz = null;

function updateMicLiveReadout() {

  var reading = null;

  try {
    reading = liveAcousticReading();
  } catch (error) {
    console.warn("[SMAV MIC LIVE]", error);
  }

  if (!reading) {
    return;
  }

  // dB respecto al máximo del micrófono, en palabras
  var level =
    reading.db < -60 ? "bajo" : (reading.db < -35 ? "medio" : "alto");

  if (typeof reading.hz === "number") {
    micLiveLastHz = reading.hz;
  }

  if (els.hz) {
    els.hz.textContent =
      typeof micLiveLastHz === "number" ? micLiveLastHz.toFixed(1) : "—";
  }

  var sub;

  if (typeof micLiveLastHz === "number") {
    sub =
      "≈ " + formatThousands(Math.round(micLiveLastHz * 60)) + " rpm"
      + " · sonido " + level;
  } else if (reading.db < -70) {
    sub = "Casi no se escucha · acerca el teléfono";
  } else {
    sub = "Buscando el giro · sonido " + level;
  }

  setRingCaption("Frecuencia por sonido", sub);
}


// «Medir con micrófono · 10 segundos» (el clic permite usar el micrófono en iOS)
function startMicrophoneMeasurement() {

  if (isMicPhaseRunning || !pendingAccelSamples) {
    return;
  }

  setMicModalVisible(false);

  var ctx =
    createAudioContextInGesture();

  requestMicrophone(ctx)
    .then(function (stream) {

      if (!stream) {

        if (ctx && ctx.close) {
          ctx.close().catch(function () {});
        }

        micStatus = "denied";

        reevaluateMeasurement();

        return;
      }

      isMicPhaseRunning = true;

      // Se usa la pantalla de medición que ya existe
      setGuidedPhase("ready");

      scrollToElement(els.simpleCard);

      els.start.disabled = true;
      els.pdf.disabled = true;
      els.stop.disabled = false;

      setRingCaption("Frecuencia por sonido", "Escuchando la máquina...");

      if (els.hz) {
        els.hz.textContent = "—";
      }

      micLiveLastAt = 0;
      micLiveLastHz = null;

      setStatus(
        "Midiendo con micrófono...",
        true
      );

      startAcousticCapture(ctx, stream);

      micPhaseStartedAt = Date.now();

      setMicPhaseUi(0, SIMPLE_MEASUREMENT_DURATION_MS / 1000);

      micPhaseTimer = setInterval(
        function () {

          var elapsed =
            Date.now() - micPhaseStartedAt;

          var progress =
            Math.min(1, elapsed / SIMPLE_MEASUREMENT_DURATION_MS);

          setMicPhaseUi(
            progress,
            Math.max(0, Math.ceil((SIMPLE_MEASUREMENT_DURATION_MS - elapsed) / 1000))
          );

          // Lectura en vivo cada segundo (no envía nada al servidor)
          if (elapsed - micLiveLastAt >= 1000) {
            micLiveLastAt = elapsed;
            updateMicLiveReadout();
          }

          if (progress >= 1) {
            finishMicrophoneMeasurement();
          }

        },
        SMAV_SIMPLE_TICK_MS
      );

    });
}


function stopMicPhase() {

  if (micPhaseTimer !== null) {
    clearInterval(micPhaseTimer);
    micPhaseTimer = null;
  }

  isMicPhaseRunning = false;

  stopAcousticCapture();

  els.start.disabled = false;
  els.stop.disabled = true;
}


// Terminan los 10 s del micrófono: se analiza junto con las muestras
// del acelerómetro y las respuestas
function finishMicrophoneMeasurement() {

  stopMicPhase();

  try {
    lastAcousticPayload =
      buildAcousticPayload();
  } catch (error) {
    console.warn("[SMAV MIC]", error);
    lastAcousticPayload = null;
  }

  if (!lastAcousticPayload) {
    micStatus = "failed";
    reevaluateMeasurement();
    return;
  }

  micStatus = "used";

  analyzingUi();

  analyzeSampleSet(
    pendingAccelSamples
  )

    .then(handleGuidedResponse)

    .catch(function (error) {

      console.error(
        "[SMAV MIC FINAL]",
        error
      );

      micStatus = "failed";

      lastAcousticPayload = null;

      reevaluateMeasurement();

    });
}


// «Detener» durante el micrófono: el resultado queda sin comprobar
function cancelMicrophoneMeasurement() {

  stopMicPhase();

  micStatus = "skipped";

  lastAcousticPayload = null;

  setStatus(
    "Medición con micrófono cancelada",
    false
  );

  reevaluateMeasurement();
}


function finalizeFullMeasurement() {

  /*
   * Cerramos la captura completa.
   * Aquí obtenemos los 10 segundos.
   */
  var finalSamples =
    stopFullMeasurementCapture();

  /*
   * Detenemos sensor,
   * análisis en vivo y temporizadores.
   */
  if (running) {

    stop();

  }


  /*
   * No hubo suficientes datos.
   *
   * RESULTADO 1:
   * "No se obtuvo una lectura clara."
   *
   * Sección 7.1: mínimo MIN_SAMPLES_TO_SEND (400) muestras en 10 s.
   * Con 60 Hz el celular genera ~600 muestras; si solo llegaron <400
   * hay un problema de sensor o apoyo.
   */
  if (
    !finalSamples
    ||
    finalSamples.length < MIN_SAMPLES_TO_SEND
  ) {

    smavSetSimpleError(
      finalSamples && finalSamples.length < MIN_SAMPLES_TO_SEND && finalSamples.length >= 16
        ? "Se recibieron pocas muestras del sensor ("
          + finalSamples.length + "). "
          + "Apoya mejor el teléfono sobre la máquina e intenta de nuevo."
        : "No se recibieron suficientes datos "
          + "del acelerómetro."
    );

    setStatus(
      "Medición insuficiente.",
      false
    );


    showGuidedError(
      finalSamples && finalSamples.length >= 16
        ? "Se recibieron pocas muestras del sensor ("
          + finalSamples.length + ")."
        : "No se recibieron suficientes datos del acelerómetro."
    );


    return;
  }


  /*
   * Analizamos los 10 segundos
   * completos.
   */
  analyzeSampleSet(
    finalSamples
  )

    .then(
      function (data) {

        // Medición nueva: el servidor decide si sigue una
        // ventana (micrófono o bandas) o el resultado
        pendingAccelSamples = finalSamples;
        micStatus = "not_needed";
        lastAcousticPayload = null;

        handleGuidedResponse(data);
      }
    )

    .catch(
      function (error) {

        console.error(
          "[SMAV FINAL]",
          error
        );


        smavSetSimpleError(
          "No se pudo procesar la medición. "
          + "Intenta realizarla nuevamente."
        );


        setStatus(
          "No se pudo completar "
          + "el análisis final.",
          false
        );


        showGuidedError(
          "No se pudo procesar la medición."
        );

      }
    );
}

function analyzeSampleSet(
  sampleSet
) {

  if (
    !sampleSet
    ||
    sampleSet.length < 16
  ) {

    return Promise.reject(
      new Error(
        "No hay suficientes muestras "
        + "para realizar el análisis final."
      )
    );

  }


  var payload = {

    samples:
      sampleSet.map(
        function (sample) {

          return {
            t: sample.t,
            x: sample.x,
            y: sample.y,
            z: sample.z,
          };

        }
      ),

  };

  // Agregar campos opcionales conforme a la Sección 7.1 del Libro Maestro
  var rpmPlaca = getRpmPlaca();
  if (rpmPlaca !== null) {
    payload.rpm_placa = rpmPlaca;
  }
  payload.gravity_included = gravityIncluded;
  payload.user_agent = navigator.userAgent || "";

  // Medición guiada: las respuestas deciden el sensor
  var guided = guidedPayload();
  if (guided) {
    payload.guided = guided;
  }

  // Sección 7.5: el audio va en el mismo POST (sin envíos intermedios)
  if (lastAcousticPayload) {
    payload.audio_pcm16 = lastAcousticPayload.audio_pcm16;
    payload.audio_sample_rate = lastAcousticPayload.audio_sample_rate;
  }

  return fetch(
    ANALYZE_URL,
    {
      method: "POST",

      headers: {
        "Content-Type":
          "application/json",
      },

      body:
        JSON.stringify(
          payload
        ),
    }
  )

    .then(
      function (response) {

        return response
          .json()
          .then(
            function (data) {

              if (!response.ok) {

                throw new Error(
                  data.detail
                  ||
                  "No se pudo analizar "
                  + "la medición final."
                );

              }


              return data;

            }
          );

      }
    );

}

function updateReadout(d) {

  latestAnalysis = d;


  // Valor antiguo.
  // Aunque ahora queda oculto en Medición avanzada,
  // lo mantenemos para no romper la lógica existente.
  // dominant_hz es null cuando la frecuencia no es clara (Sección 7.2)
  if (els.hz) {

    els.hz.textContent =
      typeof d.dominant_hz === "number"
        ? d.dominant_hz.toFixed(1)
        : "—";

  }


  // NUEVO INDICADOR PRINCIPAL
 


  els.rpm.textContent =
    Math.round(
      d.rpm
    );


  els.fs.textContent =
    d.sample_rate_hz.toFixed(0)
    + " Hz";


  renderMeasurementUnit();


  drawSpectrum(
    d.spectrum,
    d.dominant_hz
  );


  els.pdf.disabled =
    false;
}

  // ---- Bucle de render ----
  function renderLoop() {
    if (!running) return;
    drawScope();
    requestAnimationFrame(renderLoop);
  }

function startCommon(label) {

  running = true;

  setRingCaption("Frecuencia dominante", "");

  samples = [];

  scopeBuffer = [];

  latestAnalysis = null;

  
  currentMeasurementFolio =
  "";

    currentMeasurementToken =
      createMeasurementToken();

  updateMeasurementFolioDisplay();

hideMeasurementResult();  


  /*
   * La captura de 10 s empieza cuando el sensor ya manda datos
   * estables (ver beginMeasurementCapture).
   */
  startSensorWarmup();


  renderMeasurementUnit();


  els.start.disabled = true;

  els.pdf.disabled = true;


  els.stop.disabled = false;

  setStatus(
    label,
    true
  );


  // Sección 7.1: sin POSTs durante la captura; pantalla encendida
  // y frecuencia local cada 500 ms en el contador.
  gravityIncluded = false;

  lastAcousticPayload = null;

  // Medición nueva: se limpia la etapa del micrófono
  micStatus = "not_needed";

  pendingAccelSamples = null;

  pendingAccelData = null;

  guidedAnswers.belts = null;

  setMicModalVisible(false);

  setModalVisible("measurement-belts-modal", false);

  setGuidedPhase("ready");

  if (isMicPhaseRunning) {
    stopMicPhase();
  }

  acoustic = null;

  acquireWakeLock();

  startLiveReadout();


  requestAnimationFrame(
    renderLoop
  );


}


// ---- Calentamiento del sensor (antes de los 10 s) ----
var SENSOR_WARMUP_MIN_MS = 800;
var SENSOR_WARMUP_STEADY = 20;
var SENSOR_WARMUP_TIMEOUT_MS = 4000;

var sensorWarmup = null;
var useLinearAcceleration = true;

function startSensorWarmup() {

  cancelSensorWarmup();

  isMeasurementCapturing = false;

  sensorWarmup = {
    startedAt: now(),
    firstAt: null,
    count: 0,
    lastKind: null,
    steady: 0,
    timer: null,
  };

  if (els.simpleKicker) {
    els.simpleKicker.textContent = "PREPARANDO SENSOR...";
  }

  if (els.simpleHelp) {
    els.simpleHelp.textContent =
      "Deja el teléfono quieto sobre la máquina";
  }

  if (els.simpleProgressBarFill) {
    els.simpleProgressBarFill.style.width = "0%";
  }

  setRingProgress(0);

  // Si el sensor no responde, se avisa y se detiene (antes quedaba
  // midiendo sin datos y la medición salía como fallo)
  sensorWarmup.timer = setTimeout(function () {

    if (!sensorWarmup) {
      return;
    }

    var count = sensorWarmup.count;

    // Llegan datos pero sin aceleración lineal estable:
    // se mide con lo que hay en vez de fallar
    if (count >= SENSOR_WARMUP_STEADY) {
      beginMeasurementCapture(sensorWarmup.lastKind === "linear");
      return;
    }

    cancelSensorWarmup();

    if (running) {
      stop();
    }

    setStatus(
      "Sin datos del acelerómetro. Verifica los permisos del sensor.",
      false
    );

    smavSetSimpleError(
      "No estamos recibiendo datos del sensor. "
      + "Revisa los permisos de movimiento del navegador "
      + "e intenta de nuevo."
    );

  }, SENSOR_WARMUP_TIMEOUT_MS);
}


function cancelSensorWarmup() {

  if (sensorWarmup && sensorWarmup.timer !== null) {
    clearTimeout(sensorWarmup.timer);
  }

  sensorWarmup = null;
}


function noteWarmupSample(hasLinear, hasGravity) {

  var w = sensorWarmup;

  var kind =
    hasLinear ? "linear" : (hasGravity ? "gravity" : null);

  if (!kind) {
    return;
  }

  var t = now();

  if (w.firstAt === null) {
    w.firstAt = t;
  }

  w.count += 1;
  w.steady = kind === w.lastKind ? w.steady + 1 : 1;
  w.lastKind = kind;

  if (
    t - w.firstAt >= SENSOR_WARMUP_MIN_MS
    && w.steady >= SENSOR_WARMUP_STEADY
  ) {
    beginMeasurementCapture(kind === "linear");
  }
}


// Aquí comienzan realmente los 10 s de medición
function beginMeasurementCapture(linear) {

  cancelSensorWarmup();

  useLinearAcceleration = !!linear;
  gravityIncluded = !linear;

  // Lo del calentamiento no cuenta
  samples = [];
  scopeBuffer = [];

  startFullMeasurementCapture();

  /*
   * La interfaz visual se ejecuta aparte.
   * Si llegara a fallar, NO rompe
   * la medición del acelerómetro.
   */
  try {

    smavStartSimpleMeasurementUi();

  } catch (error) {

    console.error(
      "[SMAV UI] Error:",
      error
    );

  }
}

function startReal() {

  motionHandler =
    onMotion;


  window.addEventListener(
    "devicemotion",
    motionHandler,
    true
  );


  startCommon(
    "Midiendo (sensor)..."
  );


  // Si el sensor no responde lo avisa startSensorWarmup
}

function getMeasurementSamplesForReport() {

  /*
   * Si existe una medición completa,
   * usamos los 10 segundos.
   */
  if (
    completedMeasurementSamples.length
    >= 8
  ) {

    return completedMeasurementSamples;

  }


  /*
   * Fallback para mantener
   * compatibilidad con el flujo anterior.
   */
  return samples;

}

function hasValidMeasurementForReport(
  reportSamples
) {

  return (
    !!latestAnalysis
    &&
    !!reportSamples
    &&
    reportSamples.length >= 8
  );
}

function requestMeasurementPdfFile() {

  var reportSamples =
    getMeasurementSamplesForReport();


  if (
    !hasValidMeasurementForReport(
      reportSamples
    )
  ) {

    return Promise.reject(
      new Error(
        "Primero realiza una medición válida."
      )
    );

  }


  var csrfInput =
    document.querySelector(
      "#measurement-pdf-csrf "
      + "input[name='csrfmiddlewaretoken']"
    );


  if (!csrfInput) {

    return Promise.reject(
      new Error(
        "No se encontró el token de seguridad."
      )
    );

  }


  var pdfUrl =
    els.pdf.getAttribute(
      "data-pdf-url"
    );


  if (!pdfUrl) {

    return Promise.reject(
      new Error(
        "No se encontró la ruta para generar el PDF."
      )
    );

  }


  var payload = {

  measurement_token:
    currentMeasurementToken,

  measurement_unit:
    measurementUnit,

  samples:
    reportSamples.map(
      function (sample) {

        return {
          t: sample.t,
          x: sample.x,
          y: sample.y,
          z: sample.z,
        };

      }
    ),

  // Los mismos datos que se mandaron a /api/analyze/ (decisión 10)
  rpm_placa:
    latestAnalysis
      ? latestAnalysis.rpm_placa
      : null,

  gravity_included:
    gravityIncluded,

  user_agent:
    navigator.userAgent || "",

  // Mismo audio que en pantalla para que el PDF dé el mismo número
  audio_pcm16:
    lastAcousticPayload
      ? lastAcousticPayload.audio_pcm16
      : null,

  audio_sample_rate:
    lastAcousticPayload
      ? lastAcousticPayload.audio_sample_rate
      : null,

  // Respuestas de la medición guiada: el PDF dice lo mismo que la pantalla
  guided:
    guidedPayload(),

  };


  return fetch(
    pdfUrl,
    {
      method: "POST",

      credentials:
        "same-origin",

      headers: {

        "Content-Type":
          "application/json",

        "X-CSRFToken":
          csrfInput.value,

      },

      body:
        JSON.stringify(
          payload
        ),
    }
  )

    .then(
      function (response) {

        if (!response.ok) {

          return response
            .json()
            .catch(
              function () {
                return {};
              }
            )
            .then(
              function (data) {

                throw new Error(
                  data.detail
                  ||
                  "No se pudo generar el PDF."
                );

              }
            );

        }


        var folio =
          response.headers.get(
            "X-SMAV-Folio"
          )
          || "";
        
        var disposition =
          response.headers.get(
            "Content-Disposition"
          )
          || "";


        var filename =
          "SMAV_INAHER_"
          + "medicion_vibratoria.pdf";


        var match =
          disposition.match(
            /filename="?([^"]+)"?/i
          );


        if (
          match
          &&
          match[1]
        ) {

          filename =
            match[1];

        }


        return response
          .blob()
          .then(
            function (blob) {

              return {
  file:
    new File(
      [blob],
      filename,
      {
        type:
          "application/pdf",
      }
    ),

              folio:
              folio,
            };

            }
          );

      }
    );
}



function downloadPdfFile(
  file
) {

  var objectUrl =
    URL.createObjectURL(
      file
    );


  var link =
    document.createElement(
      "a"
    );


  link.href =
    objectUrl;

  link.download =
    file.name;


  document.body.appendChild(
    link
  );


  link.click();

  link.remove();


  window.setTimeout(
    function () {

      URL.revokeObjectURL(
        objectUrl
      );

    },
    1500
  );
}



function downloadMeasurementPdf() {

  var reportSamples =
    getMeasurementSamplesForReport();


  if (
    !hasValidMeasurementForReport(
      reportSamples
  )
  ) {

    window.alert(
      "Primero realiza una medición válida."
    );

    return;
}


  var originalText =
    els.pdf.textContent;


  els.pdf.disabled =
    true;

  els.pdf.textContent =
    "Generando...";


requestMeasurementPdfFile()

  .then(
    function (result) {

      if (result.folio) {

        currentMeasurementFolio =
          result.folio;

        updateMeasurementFolioDisplay();

      }


      downloadPdfFile(
        result.file
      );

    }
  )

    .catch(
      function (error) {

        console.error(
          "[SMAV PDF]",
          error
        );


        window.alert(
          error.message
          ||
          "No se pudo generar el PDF."
        );

      }
    )

    .finally(
      function () {

        els.pdf.textContent =
          originalText;


        els.pdf.disabled =
          (
            !latestAnalysis
            ||
            getMeasurementSamplesForReport()
              .length < 8
          );

      }
    );
}

function stop() {

  cancelSensorWarmup();

  if (isMeasurementCapturing) {

  cancelFullMeasurementCapture();

}

  running = false;

  if (motionHandler) {

    window.removeEventListener(
      "devicemotion",
      motionHandler,
      true
    );

    motionHandler = null;
  }


  stopLiveReadout();

  stopAcousticCapture();

  releaseWakeLock();


  els.start.disabled = false;


 els.pdf.disabled =
  !latestAnalysis
  ||
  getMeasurementSamplesForReport()
    .length < 8;


  els.stop.disabled =
    true;


  setStatus(
    "Detenido",
    false
  );
  /*
  * Detenemos solamente la interfaz.
  */
  smavStopSimpleMeasurementUi();
}

  // iOS 13+ requiere solicitar permiso tras un gesto del usuario.
  function requestMotionPermission() {
    if (
      typeof DeviceMotionEvent !== "undefined" &&
      typeof DeviceMotionEvent.requestPermission === "function"
    ) {
      return DeviceMotionEvent.requestPermission().then(function (state) {
        return state === "granted";
      });
    }
    return Promise.resolve(true);
  }

  els.unitButtons.forEach(
  function (button) {
    button.addEventListener(
      "click",
      function () {
        setMeasurementUnit(
          button.getAttribute(
            "data-vibration-unit"
          )
        );
      }
    );
  }
);

// Evita dos arranques si tocan el botón dos veces mientras se
// piden los permisos (cada muestra se guardaría doble)
var isStartingMeasurement = false;

function handleStartMeasurement() {

  if (running || isStartingMeasurement) {
    return;
  }

  // Primero se pregunta, después se mide
  if (!guidedAnswers.machine) {
    setGuidedPhase("machine");
    return;
  }

  isStartingMeasurement = true;

  if (els.start) {
    els.start.disabled = true;
  }

  // El acelerómetro es el sensor principal; el micrófono solo se pide
  // después, si la máquina rebasa el límite del acelerómetro
  requestMotionPermission()
    .then(function (granted) {

      if (!granted) {

        setStatus(
          "Permiso de movimiento denegado.",
          false
        );

        smavSetSimpleError(
          "Debes permitir el acceso al movimiento "
          + "del dispositivo para realizar la medición."
        );

        return;
      }

      startReal();

    })

  .then(
    function () {

      isStartingMeasurement = false;

      // Si no arrancó (permiso negado), el botón vuelve a quedar activo
      if (!running && els.start) {
        els.start.disabled = false;
      }

    }
  )
    
  .catch(
    function (error) {

      console.error(
        "[SMAV SENSOR]",
        error
      );

      isStartingMeasurement = false;

      if (!running && els.start) {
        els.start.disabled = false;
      }


      setStatus(
        "No se pudo acceder al acelerómetro.",
        false
      );


      smavSetSimpleError(
        "El navegador no pudo acceder "
        + "al sensor de movimiento."
      );

    }
  );
}


els.start.addEventListener(
  "click",
  handleStartMeasurement
);

// =====================================================
// BOTONES DE LA MEDICIÓN SENCILLA
// =====================================================

els.pdf.addEventListener(
  "click",
  function () {
    downloadMeasurementPdf();
  }
);

  els.stop.addEventListener(
    "click",
    function () {

      // Durante el micrófono, Detener conserva el resultado del acelerómetro
      if (isMicPhaseRunning) {
        cancelMicrophoneMeasurement();
        return;
      }

      stop();

    }
  );

  // Botones de la ventana de alertas
  var micStartButton = document.getElementById("btn-mic-start");
  var micSkipButton = document.getElementById("btn-mic-skip");

  if (micStartButton) {
    micStartButton.addEventListener("click", startMicrophoneMeasurement);
  }

  if (micSkipButton) {
    micSkipButton.addEventListener("click", skipMicrophoneMeasurement);
  }

  initGuided();

  // Estado inicial de los lienzos.
setMeasurementUnit("acceleration");
drawScope();
drawSpectrum([], 0);

  
})();