from django.http import Http404
from django.views.defaults import page_not_found


class PlainNotFoundMiddleware:
    """Muestra el 404 sencillo de Django aunque DEBUG esté encendido.

    Con DEBUG=True Django responde un 404 técnico que lista todas las
    rutas del sitio; aquí se cambia por la página simple «Not Found».
    Las respuestas 404 que no son HTML (por ejemplo, JSON) no se tocan.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        content_type = response.get("Content-Type", "")
        if response.status_code == 404 and content_type.startswith("text/html"):
            return page_not_found(request, Http404())
        return response


# Fuentes permitidas para cada tipo de recurso. 'unsafe-inline' sigue en
# scripts y estilos porque las plantillas usan <script> y style="" en línea;
# aun así la política impide cargar scripts de cualquier otro dominio,
# mandar formularios fuera del sitio, incrustar SMAV en otra página y usar
# <base> u <object> para inyectar contenido.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        # cdnjs: TinyMCE (y sus plugins); ajax.googleapis: model-viewer;
        # gstatic: decodificadores Draco/KTX2 de model-viewer (WebAssembly)
        "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' "
        "https://cdnjs.cloudflare.com https://ajax.googleapis.com "
        "https://www.gstatic.com",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com "
        "https://cdnjs.cloudflare.com",
        "font-src 'self' data: https://fonts.gstatic.com",
        # Fotos de productos: links de imagen del Excel (cualquier https)
        "img-src 'self' data: blob: https:",
        "connect-src 'self' blob: data: https://www.gstatic.com",
        "worker-src 'self' blob:",
        "media-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

# Sensores que usa SMAV (medición, nivel, AR) solo en el propio sitio;
# lo demás apagado
PERMISSIONS_POLICY = ", ".join(
    [
        "accelerometer=(self)",
        "gyroscope=(self)",
        "magnetometer=(self)",
        "microphone=(self)",
        "xr-spatial-tracking=(self)",
        "camera=()",
        "geolocation=()",
        "payment=()",
        "usb=()",
    ]
)


class SecurityHeadersMiddleware:
    """Agrega Content-Security-Policy y Permissions-Policy a cada respuesta.

    Si una vista ya puso su propio encabezado (por ejemplo el nivel),
    se respeta.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if "Content-Security-Policy" not in response:
            response["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        if "Permissions-Policy" not in response:
            response["Permissions-Policy"] = PERMISSIONS_POLICY
        return response
