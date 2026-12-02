import math

from rest_framework import serializers

from .guided import normalize_answers


class SampleSerializer(serializers.Serializer):
    """Una muestra individual del acelerómetro."""

    t = serializers.FloatField(
        help_text="Marca de tiempo en milisegundos",
    )

    x = serializers.FloatField(
        required=False,
        default=0.0,
    )

    y = serializers.FloatField(
        required=False,
        default=0.0,
    )

    z = serializers.FloatField(
        required=False,
        default=0.0,
    )


class AnalyzeRequestSerializer(serializers.Serializer):
    """Cuerpo de la petición para /api/analyze/."""

    samples = SampleSerializer(
        many=True,
        allow_empty=False,
        min_length=8,
        # 60 s de «De golpe» a ~200 Hz son ~12000 muestras
        max_length=15000,
    )

    rpm_placa = serializers.FloatField(
        required=False,
        allow_null=True,
        default=None,
        min_value=0.0,
        help_text="RPM nominal del motor indicada en la placa",
    )

    gravity_included = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Indica si el sensor incluye gravedad estática",
    )

    user_agent = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text="Identificador del navegador o dispositivo móvil",
    )

    # Hasta 16 s de audio PCM 16 bits en base64 (15 s a 48 kHz ≈ 1.9 MB; el
    # celular baja a 48 kHz lo que graba más rápido)
    audio_pcm16 = serializers.CharField(
        required=False,
        allow_blank=True,
        allow_null=True,
        default=None,
        max_length=3_000_000,
        trim_whitespace=False,
        help_text="Audio del micrófono, PCM 16 bits little-endian en base64",
    )

    audio_sample_rate = serializers.IntegerField(
        required=False,
        allow_null=True,
        default=None,
        min_value=8000,
        max_value=96000,
        help_text="Frecuencia de muestreo del audio (Hz)",
    )

    # Respuestas de la medición guiada (cómo trabaja la máquina, rpm...)
    guided = serializers.JSONField(
        required=False,
        allow_null=True,
        default=None,
        help_text="Respuestas de la medición guiada",
    )

    def validate_guided(self, value):
        try:
            return normalize_answers(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_samples(self, value):
        """
        Valida cantidad, valores numéricos y duración
        de la ventana enviada por el dispositivo.
        """

        # Comprobar que no existan NaN o infinitos.
        for index, sample in enumerate(value):
            for field_name in (
                "t",
                "x",
                "y",
                "z",
            ):
                number = sample[field_name]

                if not math.isfinite(number):
                    raise serializers.ValidationError(
                        (
                            f'La muestra {index + 1} contiene '
                            f'un valor inválido en "{field_name}".'
                        )
                    )

        times = [
            sample["t"]
            for sample in value
        ]

        duration_ms = max(times) - min(times)

        if duration_ms <= 0:
            raise serializers.ValidationError(
                (
                    "La duración de las muestras debe "
                    "ser mayor que cero."
                )
            )

        # 30 s; 60 s en «De golpe»; 20 s en «Otra o no sé» (con margen)
        if duration_ms > 61_000:
            raise serializers.ValidationError(
                (
                    "La ventana de medición no puede "
                    "superar los 60 segundos."
                )
            )

        return value