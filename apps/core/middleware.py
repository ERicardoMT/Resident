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
