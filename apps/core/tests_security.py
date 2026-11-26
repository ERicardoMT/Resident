"""Pruebas de la auditoría: IP real, proxy 3D, DEBUG y permisos."""

from io import BytesIO
from unittest import mock
from urllib.error import HTTPError

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from apps.core import views
from apps.core.models import CatalogItem
from apps.core.ratelimit import client_ip

User = get_user_model()


class ClientIpTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @override_settings(SMAV_NUM_PROXIES=0)
    def test_sin_proxy_ignora_el_encabezado(self):
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="1.2.3.4", REMOTE_ADDR="9.9.9.9")
        self.assertEqual(client_ip(request), "9.9.9.9")

    @override_settings(SMAV_NUM_PROXIES=1)
    def test_con_un_proxy_toma_la_ip_que_agrego_el_proxy(self):
        # El cliente inventa 1.2.3.4; el túnel agrega la IP real al final
        request = self.factory.get("/", HTTP_X_FORWARDED_FOR="1.2.3.4, 5.6.7.8", REMOTE_ADDR="127.0.0.1")
        self.assertEqual(client_ip(request), "5.6.7.8")

    @override_settings(SMAV_NUM_PROXIES=0)
    def test_login_no_se_salta_cambiando_el_encabezado(self):
        cache.clear()
        blocked = []
        for i in range(8):
            response = self.client.post(
                reverse("login"),
                {"username": f"user{i}", "password": "x"},
                HTTP_X_FORWARDED_FOR=f"10.0.0.{i}",
            )
            blocked.append("Demasiados intentos" in response.content.decode())
        self.assertEqual(blocked, [False] * 5 + [True] * 3)


class Model3dProxyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.product = CatalogItem.objects.create(
            name="Soporte prueba",
            category="antivibratorios",
            model_3d_url="https://inahermex.com/modelos/a.glb",
        )
        self.url = reverse("catalog_model_3d", args=[self.product.pk])

    def _fake_upstream(self, size=10, length=None):
        upstream = mock.MagicMock()
        upstream.geturl.return_value = "https://inahermex.com/modelos/a.glb"
        upstream.status = 200
        headers = {"Content-Type": "model/gltf-binary"}
        if length is not None:
            headers["Content-Length"] = str(length)
        upstream.headers = headers
        upstream.read.side_effect = BytesIO(b"g" * size).read
        return upstream

    def test_limite_por_ip(self):
        with mock.patch.object(views._model_3d_opener, "open", side_effect=lambda *a, **k: self._fake_upstream()):
            for _ in range(views.MODEL_3D_RATE_LIMIT):
                self.assertEqual(self.client.get(self.url).status_code, 200)
            self.assertEqual(self.client.get(self.url).status_code, 429)

    def test_rechaza_modelo_demasiado_grande(self):
        big = views.MODEL_3D_MAX_BYTES + 1
        with mock.patch.object(views._model_3d_opener, "open", return_value=self._fake_upstream(length=big)):
            self.assertEqual(self.client.get(self.url).status_code, 502)

    def test_redireccion_a_otro_servidor_no_se_sigue(self):
        handler = views._AllowedModelRedirectHandler()
        with self.assertRaises(HTTPError):
            handler.redirect_request(
                mock.Mock(), None, 302, "Found", {}, "http://169.254.169.254/latest/"
            )

    def test_redireccion_dentro_de_inaher_si_se_sigue(self):
        handler = views._AllowedModelRedirectHandler()
        req = views.Request("https://inahermex.com/a.glb")
        new = handler.redirect_request(req, None, 302, "Found", {}, "https://www.inahermex.com/b.glb")
        self.assertEqual(new.full_url, "https://www.inahermex.com/b.glb")


class UserPermissionsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "a@x.io", "pw-Segura-123")
        self.user = User.objects.create_user("ana", "ana@x.io", "pw-Segura-123")
        self.url = reverse("permisos_usuario", args=[self.user.pk])

    def perms(self):
        user = User.objects.get(pk=self.user.pk)
        return {
            f"{p.content_type.app_label}.{p.codename}"
            for p in user.user_permissions.select_related("content_type")
        }

    def test_superusuario_asigna_permisos_y_se_agrega_ver(self):
        self.client.force_login(self.admin)
        response = self.client.post(self.url, {
            "perm_core__change_catalogitem": "on",
            "perm_vibration__view_vibrationmeasurement": "on",
            "is_active": "on",
        })
        self.assertRedirects(response, reverse("usuarios_dashboard"))
        self.assertEqual(self.perms(), {
            "core.change_catalogitem",
            "core.view_catalogitem",
            "vibration.view_vibrationmeasurement",
        })
        # Con el permiso, ya entra al panel de productos
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("productos_dashboard")).status_code, 200)

    def test_quitar_permisos_y_desactivar(self):
        self.user.user_permissions.add(Permission.objects.get(codename="view_user"))
        self.client.force_login(self.admin)
        self.client.post(self.url, {})
        self.assertEqual(self.perms(), set())
        self.assertFalse(User.objects.get(pk=self.user.pk).is_active)

    def test_quien_no_es_superusuario_no_puede(self):
        staff = User.objects.create_user("beto", "b@x.io", "pw-Segura-123")
        staff.user_permissions.add(*Permission.objects.filter(codename__in=["view_user", "add_user", "change_user"]))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        own = reverse("permisos_usuario", args=[staff.pk])
        self.assertEqual(self.client.post(own, {"perm_auth__delete_user": "on"}).status_code, 403)

    def test_no_se_editan_superusuarios(self):
        other_admin = User.objects.create_superuser("root2", "r@x.io", "pw-Segura-123")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("permisos_usuario", args=[other_admin.pk]))
        self.assertRedirects(response, reverse("usuarios_dashboard"))

    def test_crear_usuario_lleva_a_permisos(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("crear_usuario"), {
            "username": "carla",
            "email": "carla@x.io",
            "password1": "Una-Clave-Larga-91",
            "password2": "Una-Clave-Larga-91",
        })
        carla = User.objects.get(username="carla")
        self.assertRedirects(response, reverse("permisos_usuario", args=[carla.pk]))


class SecurityHeadersTests(TestCase):
    def test_paginas_llevan_csp_y_permissions_policy(self):
        response = self.client.get(reverse("home"))
        csp = response["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertIn("microphone=(self)", response["Permissions-Policy"])
        self.assertIn("camera=()", response["Permissions-Policy"])

    def test_vista_con_permissions_policy_propia_se_respeta(self):
        response = self.client.get(reverse("leveler"))
        self.assertEqual(response["Permissions-Policy"], "accelerometer=(self), gyroscope=(self)")


class AnalyzeThrottleTests(TestCase):
    def test_api_analyze_limita_a_20_por_minuto(self):
        cache.clear()
        codes = [
            self.client.post("/api/analyze/", {}, content_type="application/json").status_code
            for _ in range(21)
        ]
        self.assertEqual(codes[:20], [400] * 20)  # datos vacíos: rechazo normal
        self.assertEqual(codes[20], 429)


class GlbValidationTests(TestCase):
    def _upload(self, data):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("modelo.glb", data, content_type="model/gltf-binary")

    def test_acepta_glb_real(self):
        from apps.core.forms import _is_glb
        body = b"\x00" * 20
        data = b"glTF" + (2).to_bytes(4, "little") + (12 + len(body)).to_bytes(4, "little") + body
        self.assertTrue(_is_glb(self._upload(data)))

    def test_rechaza_otro_archivo_renombrado(self):
        from apps.core.forms import _is_glb
        self.assertFalse(_is_glb(self._upload(b"<html><script>alert(1)</script></html>")))
        self.assertFalse(_is_glb(self._upload(b"glTF" + (1).to_bytes(4, "little") + (40).to_bytes(4, "little"))))


class ExcelLimitsTests(TestCase):
    def test_bomba_zip_se_rechaza_sin_abrirla(self):
        import zipfile
        from io import BytesIO
        from apps.core import excel

        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", b"0" * (excel.MAX_UNCOMPRESSED_BYTES + 1))
        buffer.seek(0)
        self.assertLess(len(buffer.getvalue()), 1024 * 1024)  # menos de 1 MB comprimido

        with mock.patch.object(excel, "load_workbook") as load:
            result = excel.import_catalog_workbook(buffer)
        load.assert_not_called()
        self.assertIn("demasiado grande", result.errors[0])

    def test_demasiados_renglones_se_corta(self):
        from io import BytesIO
        from openpyxl import Workbook
        from apps.core import excel

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = excel.PRODUCTS_SHEET
        sheet.append(["ID", "Clave", "Categoría"])
        for i in range(excel.MAX_SCANNED_ROWS + 5):
            sheet.append(["", f"P{i}", "antivibratorios"])
        buffer = BytesIO()
        workbook.save(buffer)
        buffer.seek(0)

        result = excel.import_catalog_workbook(buffer)
        self.assertIn("demasiados renglones", result.errors[0])


class ImageFormatTests(TestCase):
    def _file(self, fmt, name):
        from io import BytesIO
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        buffer = BytesIO()
        Image.new("RGB", (4, 4), "red").save(buffer, fmt)
        return SimpleUploadedFile(name, buffer.getvalue())

    def test_formato_real(self):
        from apps.core.forms import _image_format
        self.assertEqual(_image_format(self._file("PNG", "a.png")), "PNG")
        self.assertEqual(_image_format(self._file("TIFF", "falsa.png")), "TIFF")


class RecommendationInputTests(TestCase):
    def test_peso_nan_o_infinito_responde_400(self):
        import json
        for url, count_key in (
            ("/api/antivibratorios/recomendar/", "support_count"),
            ("/api/niveladores/recomendar/", "support_points"),
        ):
            for weight in ("NaN", "sNaN", "Infinity", "-Infinity"):
                response = self.client.post(
                    url,
                    json.dumps({"weight": weight, count_key: 2, "application": "maquinaria"}),
                    content_type="application/json",
                )
                self.assertEqual(response.status_code, 400, (url, weight))
