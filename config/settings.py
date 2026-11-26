"""Configuración de Django para el proyecto SMAV INAHER."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent

# Carga las variables del archivo .env sin reemplazar
# variables que ya existan en el sistema operativo.
load_dotenv(BASE_DIR / ".env")


def env_bool(name, default=False):
    """
    Convierte una variable de entorno en booleano.
    """

    value = os.getenv(name)

    if value is None:
        return default

    return value.strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
        "si",
        "sí",
    }


def env_list(name, default=""):
    """
    Convierte una variable separada por comas en lista.
    """

    value = os.getenv(name, default)

    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def required_env(name):
    """
    Obtiene una variable obligatoria o detiene Django
    mostrando un mensaje entendible.
    """

    value = os.getenv(name)

    if not value:
        raise ImproperlyConfigured(
            f'Falta la variable de entorno obligatoria "{name}". '
            "Revisa el archivo .env."
        )

    return value


# =========================================================
# Seguridad y entorno
# =========================================================

SECRET_KEY = required_env(
    "DJANGO_SECRET_KEY"
)

DEBUG = env_bool(
    "DJANGO_DEBUG",
    default=False,
)

# Solo los dominios desde los que se abre SMAV. ".devtunnels.ms"
# permite el túnel de pruebas con el celular.
ALLOWED_HOSTS = env_list(
    "DJANGO_ALLOWED_HOSTS",
    "127.0.0.1,localhost,[::1],.devtunnels.ms",
)

# DEBUG=True muestra el código y la configuración cuando hay un error:
# nunca con un dominio público (cPanel). Solo se permite en la computadora
# local y con el túnel de pruebas.
_DEBUG_HOSTS = {"127.0.0.1", "localhost", "[::1]", ".devtunnels.ms"}

if DEBUG and any(
    host not in _DEBUG_HOSTS and not host.endswith(".devtunnels.ms")
    for host in ALLOWED_HOSTS
):
    raise ImproperlyConfigured(
        "DJANGO_DEBUG=True con un dominio público en DJANGO_ALLOWED_HOSTS. "
        "En producción pon DJANGO_DEBUG=False en el archivo .env."
    )

# El túnel de pruebas (Puertos de VS Code) entrega la página por HTTPS en
# https://<algo>.devtunnels.ms. Sin esto, todo formulario enviado por el túnel
# (iniciar sesión, PDF, guardar productos) responde 403 por CSRF.
CSRF_TRUSTED_ORIGINS = env_list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    "https://*.devtunnels.ms",
)

# Proxys de confianza delante de Django. 0 (cPanel, runserver directo):
# la IP es REMOTE_ADDR y se ignora X-Forwarded-For, que cualquiera puede
# falsificar. 1 con el túnel de VS Code. Lo usan los límites de intentos
# (apps/core/ratelimit.py) y el límite del API (REST_FRAMEWORK).
SMAV_NUM_PROXIES = int(os.getenv("DJANGO_NUM_PROXIES", "0"))


# =========================================================
# Aplicaciones
# =========================================================

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",

    # Terceros
    "rest_framework",
    "corsheaders",

    # Locales
    "apps.core",
    "apps.attenuation",
    "apps.vibration",
    "apps.stops",
    "apps.leveler",
]


# =========================================================
# Middleware
# =========================================================

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Sirve CSS, JS e imágenes de static/ también con DEBUG=False
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # 404 sencillo también con DEBUG=True (sin la lista de rutas)
    "apps.core.middleware.PlainNotFoundMiddleware",
    # Content-Security-Policy y Permissions-Policy (ver el middleware)
    "apps.core.middleware.SecurityHeadersMiddleware",
]


# Ninguna página de SMAV se muestra dentro de un iframe:
# se bloquea para evitar clickjacking sobre el panel y el login.
X_FRAME_OPTIONS = "DENY"


# =========================================================
# HTTPS (solo cuando DEBUG=False)
# =========================================================

if not DEBUG:
    # El túnel entrega HTTPS y avisa con este encabezado. Solo se le cree
    # con un proxy de confianza: sin proxy (cPanel) cualquiera podría
    # mandarlo por http y Django creería que la conexión es segura.
    if SMAV_NUM_PROXIES > 0:
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

    # Encendido por defecto (cPanel, dominio propio): http -> https.
    # Con el túnel de VS Code poner DJANGO_SECURE_SSL_REDIRECT=False si
    # aparece un ciclo de redirecciones.
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", default=True)

    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

    # HSTS corto al inicio; subir a 31536000 cuando el dominio sea definitivo
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "3600"))
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"


# =========================================================
# URLs y templates
# =========================================================

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": (
            "django.template.backends.django."
            "DjangoTemplates"
        ),
        "DIRS": [
            BASE_DIR / "templates",
        ],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                (
                    "django.template.context_processors."
                    "request"
                ),
                (
                    "django.contrib.auth."
                    "context_processors.auth"
                ),
                (
                    "django.contrib.messages."
                    "context_processors.messages"
                ),
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# =========================================================
# Base de datos PostgreSQL
# =========================================================

DATABASES = {
    "default": {
        "ENGINE": (
            "django.db.backends.postgresql"
        ),
        "NAME": required_env(
            "POSTGRES_DB"
        ),
        "USER": required_env(
            "POSTGRES_USER"
        ),
        "PASSWORD": required_env(
            "POSTGRES_PASSWORD"
        ),
        "HOST": os.getenv(
            "POSTGRES_HOST",
            "127.0.0.1",
        ),
        "PORT": os.getenv(
            "POSTGRES_PORT",
            "5432",
        ),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }
}


# =========================================================
# Validación de contraseñas
# =========================================================

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
        "OPTIONS": {
            "min_length": 8,
        },
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


# =========================================================
# Idioma y zona horaria
# =========================================================

LANGUAGE_CODE = "es"
TIME_ZONE = "America/Mexico_City"

USE_I18N = True
USE_TZ = True


# =========================================================
# Archivos estáticos y archivos subidos
# =========================================================

# Una medición con 10 s de audio pesa ~1.3 MB (hasta ~2.6 MB si el
# celular graba a 96 kHz); el límite por defecto de Django es 2.5 MB
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

STATIC_URL = "/static/"

STATICFILES_DIRS = [
    BASE_DIR / "static",
]

# Carpeta que llena "python manage.py collectstatic" para un servidor
# definitivo (no se sube a Git)
STATIC_ROOT = BASE_DIR / "staticfiles"

# WhiteNoise sirve directo desde static/: con DEBUG=False no hace falta
# correr collectstatic cada vez que cambia un CSS o JS
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Ver config/urls.py: Django sirve media/ mientras no haya Nginx
SERVE_MEDIA = env_bool("DJANGO_SERVE_MEDIA", default=True)


# =========================================================
# Autenticación
# =========================================================

# Caché en la base de datos: los límites de intentos (login, PDF, modelos
# 3D) se comparten entre todos los procesos del servidor. La tabla se crea
# con «python manage.py createcachetable».
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "smav_cache",
    }
}


LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/"


DEFAULT_AUTO_FIELD = (
    "django.db.models.BigAutoField"
)


# =========================================================
# CORS
# =========================================================

# Cerrado salvo que se abra a propósito: la página y el API viven en el
# mismo dominio y no necesitan CORS (antes se abría solo con DEBUG=True)
CORS_ALLOW_ALL_ORIGINS = env_bool(
    "CORS_ALLOW_ALL_ORIGINS",
    default=False,
)

CORS_ALLOWED_ORIGINS = env_list(
    "CORS_ALLOWED_ORIGINS",
)


# =========================================================
# Django REST Framework
# =========================================================

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        (
            "rest_framework.throttling."
            "AnonRateThrottle"
        ),
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "120/min",
        # /api/analyze/ es pesado (FFT y audio): una medición usa 1 o 2
        "analyze": "20/min",
    },
    # Mismo criterio que apps/core/ratelimit.py: X-Forwarded-For solo
    # cuando hay un proxy de confianza (DJANGO_NUM_PROXIES)
    "NUM_PROXIES": SMAV_NUM_PROXIES,
    # La vista navegable del API solo en desarrollo
    "DEFAULT_RENDERER_CLASSES": (
        [
            "rest_framework.renderers.JSONRenderer",
            "rest_framework.renderers.BrowsableAPIRenderer",
        ]
        if DEBUG
        else ["rest_framework.renderers.JSONRenderer"]
    ),
}

# =========================================================
# Correo
# =========================================================

EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
)

EMAIL_HOST = os.getenv(
    "EMAIL_HOST",
    ""
)

EMAIL_PORT = int(
    os.getenv(
        "EMAIL_PORT",
        "587",
    )
)

EMAIL_USE_TLS = env_bool(
    "EMAIL_USE_TLS",
    default=True,
)

EMAIL_USE_SSL = env_bool(
    "EMAIL_USE_SSL",
    default=False,
)

EMAIL_HOST_USER = os.getenv(
    "EMAIL_HOST_USER",
    ""
)

EMAIL_HOST_PASSWORD = os.getenv(
    "EMAIL_HOST_PASSWORD",
    ""
)

DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL",
    EMAIL_HOST_USER,
)