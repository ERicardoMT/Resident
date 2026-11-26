"""Límite de intentos con el caché de Django (sin paquetes extra).

Se usa para el login, el PDF de mediciones y el proxy de modelos 3D. El
caché es la base de datos (settings.CACHES): cPanel levanta varios procesos
y todos deben compartir el mismo conteo.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache


def client_ip(request) -> str:
    """IP real del cliente.

    X-Forwarded-For lo puede escribir cualquiera, así que solo se usa cuando
    hay proxys de confianza delante de Django (SMAV_NUM_PROXIES: 1 con el
    túnel de VS Code, 0 en cPanel). Se toma la IP que agregó el proxy más
    externo, contando desde la derecha; las de la izquierda las inventa el
    cliente y se ignoran.
    """
    remote = request.META.get("REMOTE_ADDR", "") or "desconocida"
    proxies = getattr(settings, "SMAV_NUM_PROXIES", 0)
    if proxies <= 0:
        return remote
    forwarded = [
        part.strip()
        for part in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
        if part.strip()
    ]
    if len(forwarded) < proxies:
        return remote
    return forwarded[-proxies]


def _key(scope: str, ident: str) -> str:
    return f"smav-ratelimit:{scope}:{ident}"


def is_limited(scope: str, ident: str, limit: int) -> bool:
    """True si ident ya llegó al límite en la ventana actual."""
    return cache.get(_key(scope, ident), 0) >= limit


def hit(scope: str, ident: str, window_s: int) -> int:
    """Suma un intento; la ventana empieza con el primer intento."""
    key = _key(scope, ident)
    if cache.add(key, 1, timeout=window_s):
        return 1
    try:
        return cache.incr(key)
    except ValueError:
        # Expiró entre add() e incr()
        cache.set(key, 1, timeout=window_s)
        return 1


def reset(scope: str, ident: str) -> None:
    cache.delete(_key(scope, ident))
