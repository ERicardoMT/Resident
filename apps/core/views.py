from html import escape
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from django.apps import apps

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST
from django.urls import reverse
from django.utils import timezone
from .description_text import HIDDEN_DESCRIPTION_ROWS, remove_description_rows
from .excel import (
    MAX_ERRORS_SHOWN,
    build_catalog_workbook,
    import_catalog_workbook,
)
from .ratelimit import client_ip, hit, is_limited
from .utils import (
    normalize_kg_text,
    sanitize_catalog_html,
)
from .forms import (
    CatalogItemForm,
    SMAVUserCreationForm,
    UserPermissionsForm,
)
from .models import (
    CatalogCategory,
    CatalogItem,
    CatalogSubcategory,
    CustomCatalogCategory,
    is_allowed_3d_model_url,
)


# Renglones por página en los paneles de administración
PAGE_SIZE = 25


def home(request):
    """Muestra el panel principal de SMAV INAHER."""

    menu = [
        {
            "icon": "stops",
            "icon_image": "img/menu/soportes-antivibratorios.jpeg",
            "title": "Soportes antivibratorios",
            "subtitle": (
                "Elige un soporte o mide "
                "la vibración de tu equipo."
            ),
            "children": [
                {
                    "icon": "stops",
                    "icon_image": "img/menu/elegir-antivibratorio.jpeg",
                    "title": "Elegir mi antivibratorio",
                    "subtitle": (
                        "Contesta unas preguntas "
                        "y te mostramos los "
                        "antivibratorios compatibles."
                    ),
                    "url_name": "stops",
                },
                {
                    "icon": "hz",
                    "icon_image": "img/menu/medir-vibracion.jpeg",
                    "title": "Medir vibración",
                    "subtitle": (
                        "Mide la vibración de tu máquina "
                        "con tu teléfono; el dato queda "
                        "en tu folio para recomendarte "
                        "lo correcto."
                    ),
                    "url_name": "measure",
                },
            ],
        },
        {
            "icon": "leveling-feet",
            "icon_image": "img/menu/pies-nivelacion.jpeg",
            "title": "Pies de nivelación",
            "subtitle": (
                "Elige tu nivelador y comprueba "
                "la nivelación de tu equipo."
            ),
            "children": [
                {
                    "icon": "leveling-feet",
                    "icon_image": "img/menu/elegir-nivelador.jpeg",
                    "title": "Elegir mi nivelador",
                    "subtitle": (
                        "Contesta unas preguntas "
                        "y te mostramos los "
                        "niveladores compatibles."
                    ),
                    "url_name": "select_leveler",
                },
                {
                    "icon": "leveler",
                     "icon_image": "img/menu/nivelador.jpeg",
                    "title": "Verificar nivelación",
                    "subtitle": (
                        "Usa tu teléfono como nivel "
                        "para revisar tu equipo."
                    ),
                    "url_name": "leveler",
                },
            ],
        },
        {
                "icon": "ar",
                "icon_image": "img/menu/ver-maquina.jpeg",
                "title": "Ver en tu máquina",
                "subtitle": (
                "Elige una categoría, escoge tu modelo y míralo en 3D o instalado en "
                "tu máquina con la cámara de tu teléfono."
            ),
            "url_name": "ver_en_tu_maquina",
            "available": True,
        },
        {
            "icon": "attenuation",
            "title": "Atenuación y aislamiento",
            "subtitle": (
                "Transmisibilidad según la frecuencia"
            ),
            "url_name": "attenuation",
            "available": True,
            "visible": False,
        },
        {
            "icon": "catalog",
            "icon_image": "img/menu/catalogo-productos.jpeg",
            "title": "Catálogo de productos",
            "subtitle": (
                "Antivibratorios, niveladores "
                "y componentes · fichas y archivos 3D."
            ),
            "url_name": "catalogo",
            "available": True,
        },
    ]

    menu = [
    item
    for item in menu
    if item.get("visible", True)
    ]

    return render(
        request,
        "core/home.html",
        {
            "menu": menu,
        },
    )


@login_required
def dashboard(request):
    """Panel de gestión para usuarios y catálogo."""

    user_model = get_user_model()

    measurement_model = (
        apps.get_model(
            "vibration",
            "VibrationMeasurement",
        )
    )

    can_view_users = request.user.has_perm(
        "auth.view_user"
    )

    can_view_catalog = request.user.has_perm(
        "core.view_catalogitem"
    )

    catalog_count = CatalogItem.objects.filter(
        is_active=True
    ).count()

    measurement_count = (
        measurement_model.objects.count()
    )

    can_view_measurements = (
        request.user.has_perm(
            "vibration.view_vibrationmeasurement"
        )
    )

    stats = [
        {
            "label": "Usuarios",
            "num": user_model.objects.count(),
            "hint": "Cuentas registradas",
            "url": (
                reverse("usuarios_dashboard")
                if can_view_users
                else ""
            ),
        },
        {
            "label": "Catálogo",
            "num": catalog_count,
            "hint": "Elementos activos",
            "url": (
                reverse("productos_dashboard")
                if can_view_catalog
                else ""
            ),
        },
                {
            "label": "Mediciones",
            "num": measurement_count,
            "hint": "Reportes vibratorios",
            "url": (
                reverse(
                    "measurements_dashboard"
                )
                if can_view_measurements
                else ""
            ),
        },
        {
            "label": "Excel",
            "num": CatalogItem.objects.count(),
            "hint": "Subir y bajar productos",
            "url": (
                reverse("excel_dashboard")
                if can_view_catalog
                else ""
            ),
        },
        {
            "label": "Sesión",
            "num": "Activa",
            "hint": (
                request.user.get_username()
                or "Usuario autenticado"
            ),
            "url": "",
        },
    ]

    return render(
        request,
        "core/dashboard.html",
        {
            "stats": stats,
            "can_add_users": request.user.has_perm(
                "auth.add_user"
            ),
            "can_add_catalog": request.user.has_perm(
                "core.add_catalogitem"
            ),
        },
    )


# =====================================================
# Excel del catálogo (Sección 10, punto 9)
# =====================================================

EXCEL_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument."
    "spreadsheetml.sheet"
)

MAX_EXCEL_UPLOAD_BYTES = 10 * 1024 * 1024


@login_required
@permission_required(
    "core.view_catalogitem",
    raise_exception=True,
)
def excel_dashboard_view(request):
    """Página para descargar y subir el catálogo en Excel."""

    return render(
        request,
        "core/excel_dashboard.html",
        {
            "product_count": CatalogItem.objects.count(),
            "can_import_excel": (
                request.user.has_perm("core.add_catalogitem")
                and request.user.has_perm("core.change_catalogitem")
            ),
        },
    )


@login_required
@permission_required(
    "core.view_catalogitem",
    raise_exception=True,
)
@require_GET
def exportar_excel_view(request):
    """Descarga el catálogo completo (y las mediciones) en Excel."""

    template = request.GET.get("plantilla") == "1"

    buffer = build_catalog_workbook(
        include_measurements=request.user.has_perm(
            "vibration.view_vibrationmeasurement"
        ),
        template=template,
    )

    filename = (
        "SMAV_plantilla_productos.xlsx"
        if template
        else f"SMAV_catalogo_{timezone.localdate():%Y-%m-%d}.xlsx"
    )

    response = HttpResponse(
        buffer.getvalue(),
        content_type=EXCEL_CONTENT_TYPE,
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return response


@login_required
@permission_required(
    ["core.add_catalogitem", "core.change_catalogitem"],
    raise_exception=True,
)
@require_POST
def importar_excel_view(request):
    """Crea y actualiza productos desde el Excel del panel."""

    uploaded = request.FILES.get("archivo")

    if not uploaded:
        messages.error(
            request,
            "Elige un archivo de Excel para subir.",
        )
        return redirect("excel_dashboard")

    if not uploaded.name.lower().endswith(".xlsx"):
        messages.error(
            request,
            "El archivo debe ser .xlsx (Excel).",
        )
        return redirect("excel_dashboard")

    if uploaded.size > MAX_EXCEL_UPLOAD_BYTES:
        messages.error(
            request,
            "El archivo pesa más de 10 MB.",
        )
        return redirect("excel_dashboard")

    result = import_catalog_workbook(uploaded)

    if not result.ok:
        shown = result.errors[:MAX_ERRORS_SHOWN]
        extra = len(result.errors) - len(shown)

        messages.error(
            request,
            "No se guardó ningún cambio. Corrige el Excel y súbelo de nuevo: "
            + " ".join(shown)
            + (f" Y {extra} errores más." if extra > 0 else ""),
        )
        return redirect("excel_dashboard")

    messages.success(
        request,
        f"Excel importado: {result.created} productos nuevos, "
        f"{result.updated} actualizados y "
        f"{result.unchanged} sin cambios.",
    )
    return redirect("excel_dashboard")


@login_required
@permission_required(
    "auth.view_user",
    raise_exception=True,
)
def usuarios_dashboard_view(request):
    """Muestra las cuentas registradas en SMAV."""

    user_model = get_user_model()

    usuarios = user_model.objects.all().order_by(
        "-is_superuser",
        "-is_staff",
        "username",
    )

    return render(
        request,
        "core/manage_users.html",
        {
            "usuarios": usuarios,
            "can_add_users": request.user.has_perm(
                "auth.add_user"
            ),
            "can_delete_users": request.user.has_perm(
                "auth.delete_user"
            ),
        },
    )


@login_required
@permission_required(
    "auth.delete_user",
    raise_exception=True,
)
@require_POST
def eliminar_usuario_view(request, user_id):
    """Elimina una cuenta con comprobaciones de seguridad."""

    user_model = get_user_model()

    usuario = get_object_or_404(
        user_model,
        pk=user_id,
    )

    if usuario.pk == request.user.pk:
        messages.error(
            request,
            "No puedes eliminar la cuenta con la que "
            "tienes iniciada la sesión.",
        )
        return redirect("usuarios_dashboard")

    if usuario.is_superuser and not request.user.is_superuser:
        messages.error(
            request,
            "Solo un superusuario puede eliminar "
            "a otro superusuario.",
        )
        return redirect("usuarios_dashboard")

    active_superusers = user_model.objects.filter(
        is_superuser=True,
        is_active=True,
    ).count()

    if (
        usuario.is_superuser
        and usuario.is_active
        and active_superusers <= 1
    ):
        messages.error(
            request,
            "No se puede eliminar al último "
            "superusuario activo.",
        )
        return redirect("usuarios_dashboard")

    username = usuario.get_username()
    usuario.delete()

    messages.success(
        request,
        f'El usuario "{username}" fue eliminado.',
    )

    return redirect("usuarios_dashboard")


@login_required
@permission_required(
    "core.view_catalogitem",
    raise_exception=True,
)
def productos_dashboard_view(request):
    """
    Muestra, busca y filtra los productos
    registrados en la base de datos.
    """

    search_query = (
        request.GET.get(
            "q",
            "",
        )
        .strip()[:100]
    )

    selected_category = (
        request.GET.get(
            "category",
            "",
        )
        .strip()
    )

    selected_status = (
        request.GET.get(
            "status",
            "",
        )
        .strip()
    )


    # Categorías internas + personalizadas. También incluir
    # valores históricos con productos para poder filtrarlos.
    category_choices = list(CatalogCategory.choices)
    valid_categories = {value for value, _ in category_choices}

    custom_names = (
        CustomCatalogCategory.objects
        .order_by("name")
        .values_list("name", flat=True)
    )
    saved_names = (
        CatalogItem.objects
        .order_by()
        .values_list("category", flat=True)
        .distinct()
    )

    for name in list(custom_names) + list(saved_names):
        if name and name not in valid_categories:
            category_choices.append((name, name))
            valid_categories.add(name)


    if (
        selected_category
        not in valid_categories
    ):
        selected_category = ""


    if selected_status not in {
        "active",
        "inactive",
    }:
        selected_status = ""


    productos_queryset = (
        CatalogItem.objects.all()
    )


    total_productos = (
        productos_queryset.count()
    )


    # =====================================================
    # BÚSQUEDA
    # =====================================================

    if search_query:

        productos_queryset = (
            productos_queryset
            .filter(
                Q(
                    name__icontains=search_query
                )
                |
                Q(
                    category__icontains=search_query
                )
                |
                Q(
                    subcategory__icontains=search_query
                )
                |
                Q(
                    price_label__icontains=search_query
                )
                |
                Q(
                    badge__icontains=search_query
                )
            )
        )


    # =====================================================
    # FILTRO POR CATEGORÍA
    # =====================================================

    if selected_category:

        productos_queryset = (
            productos_queryset
            .filter(
                category=selected_category
            )
        )


    # =====================================================
    # FILTRO POR ESTADO
    # =====================================================

    if selected_status == "active":

        productos_queryset = (
            productos_queryset
            .filter(
                is_active=True
            )
        )


    elif selected_status == "inactive":

        productos_queryset = (
            productos_queryset
            .filter(
                is_active=False
            )
        )


    productos = (
        productos_queryset
        # La foto del producto puede venir de los datos técnicos importados
        .select_related(
            "antivibration_data",
            "leveler_data",
        )
        .order_by(
            "-created_at",
            "-id",
        )
    )


    filters_active = bool(
        search_query
        or selected_category
        or selected_status
    )


    # 25 productos por página; los filtros se conservan al cambiar de página
    page_obj = Paginator(
        productos,
        PAGE_SIZE,
    ).get_page(
        request.GET.get("page")
    )

    extra_query = urlencode(
        {
            key: value
            for key, value in (
                ("q", search_query),
                ("category", selected_category),
                ("status", selected_status),
            )
            if value
        }
    )


    return render(
        request,
        "core/manage_products.html",
        {
            "productos": page_obj,
            "page_obj": page_obj,
            "extra_query": extra_query,

            "search_query":
                search_query,

            "selected_category":
                selected_category,

            "selected_status":
                selected_status,

            "category_choices":
                category_choices,

            "total_productos":
                total_productos,

            "filters_active":
                filters_active,

            "can_add_catalog":
                request.user.has_perm(
                    "core.add_catalogitem"
                ),

            "can_change_catalog":
                request.user.has_perm(
                    "core.change_catalogitem"
                ),

            "can_delete_catalog":
                request.user.has_perm(
                    "core.delete_catalogitem"
                ),
        },
    )

@login_required
@permission_required(
    "core.delete_catalogitem",
    raise_exception=True,
)
@require_POST
def eliminar_producto_view(request, product_id):
    producto = get_object_or_404(
        CatalogItem,
        pk=product_id,
    )

    product_name = producto.name

    for field_name in (
        "image",
        "model_3d",
        "ar_model",
    ):
        archivo = getattr(
            producto,
            field_name,
            None,
        )

        if archivo and archivo.name:
            archivo.delete(save=False)

    producto.delete()

    messages.success(
        request,
        f'El producto "{product_name}" fue eliminado.',
    )

    return redirect("productos_dashboard")

@login_required
def permisos_usuario_view(request, user_id):
    """Permisos de una cuenta, desde el panel de SMAV.

    Solo un superusuario: quien pudiera cambiar permisos podría darse
    todos a sí mismo. No aplica a superusuarios (ya tienen todo) ni a la
    propia cuenta.
    """

    if not request.user.is_superuser:
        raise PermissionDenied

    usuario = get_object_or_404(
        get_user_model(),
        pk=user_id,
    )

    if usuario.is_superuser or usuario.pk == request.user.pk:
        messages.error(
            request,
            "Los superusuarios ya tienen todos los permisos "
            "y tu propia cuenta no se edita aquí.",
        )
        return redirect("usuarios_dashboard")

    if request.method == "POST":
        form = UserPermissionsForm(request.POST, user=usuario)

        if form.is_valid():
            form.save()
            messages.success(
                request,
                f'Se guardaron los permisos de "{usuario.get_username()}".',
            )
            return redirect("usuarios_dashboard")
    else:
        form = UserPermissionsForm(user=usuario)

    return render(
        request,
        "core/user_permissions.html",
        {
            "form": form,
            "usuario": usuario,
        },
    )


@login_required
@permission_required(
    "auth.add_user",
    raise_exception=True,
)
def crear_usuario_view(request):
    """Crea usuarios desde una interfaz integrada con SMAV."""

    can_assign_staff = request.user.is_superuser

    if request.method == "POST":
        form = SMAVUserCreationForm(
            request.POST,
            can_assign_staff=can_assign_staff,
        )

        if form.is_valid():
            new_user = form.save()

            # Un superusuario elige enseguida qué puede hacer la cuenta
            if request.user.is_superuser and not new_user.is_superuser:
                messages.success(
                    request,
                    f'El usuario "{new_user.username}" se creó. '
                    "Ahora elige sus permisos.",
                )
                return redirect("permisos_usuario", user_id=new_user.pk)

            messages.success(
                request,
                (
                    f'El usuario "{new_user.username}" '
                    "se creó correctamente."
                ),
            )

            return redirect("dashboard")
    else:
        form = SMAVUserCreationForm(
            can_assign_staff=can_assign_staff,
        )

    return render(
        request,
        "core/create_user.html",
        {
            "form": form,
            "can_assign_staff": can_assign_staff,
        },
    )


def catalogo_view(request):
    """Muestra las categorías principales del catálogo INAHER."""

    categorias = [
        {
            "name": "Soportes antivibratorios ",
            "description": (
                "Para reducir vibración y ruido "
                "en tu maquinaria."
            ),
            "icon": "vibration",
            "icon_image": "img/menu/soportes-antivibratorios.jpeg",   
            "url_name": "antivibratorios",
        },
        {
            "name": "Pies de nivelación ",
            "description": (
                "Para nivelar y ajustar la altura de  "
                "máquinas y equipos."
            ),
            "icon": "leveling",
            "icon_image": "img/menu/pies-nivelacion.jpeg",
            "url_name": "patas_niveladoras",
        },
        {
            "name": (
                "Elementos de accionamiento "
            ),
            "description": (
                "Asas, manivelas y perillas "
                "para operar tu equipo."
            ),
            "icon": "control",
            "icon_image": "img/menu/accionamiento.jpeg",
            "url_name": "accionamiento",
        },
        {
            "name": "Niveladores para mobiliario ",
            "description": (
                "Para nivelar muebles,  "
                "vitrinas y estanterías."
            ),
            "icon": "furniture",
            "icon_image": "img/menu/niveladores.jpeg",
            "url_name": "mobiliario",
        },
    ]

    return render(
        request,
        "core/catalogo.html",
        {
            "categorias": categorias,
        },
    )

def ver_en_tu_maquina_view(request):
    """
    Muestra únicamente las categorías que tienen
    productos disponibles con modelo 3D o AR.
    """

    productos = (
        CatalogItem.objects
        .filter(is_active=True)
        .select_related(
            "antivibration_data",
            "leveler_data",
        )
        .order_by(
            "category",
            "sort_order",
            "name",
        )
    )

    # model_url ya considera:
    # - model_3d
    # - ar_model
    # - modelos 3D remotos
    productos_con_modelo = [
        producto
        for producto in productos
        if producto.model_url
    ]

    categorias = [
        {
            "value": "antivibratorios",
            "name": "Soportes antivibratorios ",
            "description": (
                "Para reducir vibración y ruido "
                "en tu maquinaria."
            ),
            "icon": "stops",
            "icon_image": "img/menu/soportes-antivibratorios.jpeg",
            "has_types": True,
        },

        {
            "value": "niveladores",
            "name": "Pies de nivelación ",
            "description": (
                "Para nivelar y ajustar la altura de "
                "máquinas y equipos."
            ),
            "icon": "leveling-feet",
            "icon_image": "img/menu/pies-nivelacion.jpeg",
            "has_types": True,
        },

        {
            "value": "accionamiento",
            "name": (
                "Elementos de accionamiento "
            ),
            "description": (
                "Asas, manivelas y perillas "
                "para operar tu equipo."
            ),
            "icon": "catalog",
            "icon_image": "img/menu/accionamiento.jpeg",
            "has_types": False,
        },

        {
            "value": "mobiliario",
            "name": "Niveladores para mobiliario ",
                "description": (
                    "Para nivelar muebles, "
                    "vitrinas y estanterías."
                ),
                "icon": "leveling-feet",
                "icon_image": "img/menu/niveladores.jpeg",
                "has_types": False,
        },
    ]

    return render(
        request,
        "core/ver_en_tu_maquina.html",
        {
            "categorias": categorias,
            "productos_busqueda": productos_con_modelo,

        },
    )

def tipos_ar_view(
    request,
    familia,
):
    """
    Pantalla intermedia de selección de tipo
    para la experiencia 3D / realidad aumentada.
    """

    tipos_por_familia = {
        "antivibratorios": {
            "categoria": CatalogCategory.ANTIVIBRATORIOS,

            "kicker": "Soportes antivibratorios",

            "titulo": "Elige el tipo",

            "descripcion": (
                "Selecciona el tipo de antivibratorio "
                "que quieres visualizar."
            ),

            "search_placeholder": (
                "Ej. IVH-6, SBS-80, RDM-600"
            ),

            "all_label": "Todos los soportes",

            "tipos": [
                {
                    "value": "colgantes",
                    "nombre": "Colgantes antivibración",
                },

                {
                    "value": "niveladores_maq",
                    "nombre": (
                        "Niveladores antivibración "
                        "para maquinaria"
                    ),
                },

                {
                    "value": "pies",
                    "nombre": "Pies antivibración",
                },

                {
                    "value": "soportes_piso",
                    "nombre": (
                        "Soportes antivibración "
                        "con anclaje al piso"
                    ),
                },

                {
                    "value": "tacones",
                    "nombre": "Tacones antivibración",
                },
            ],
        },

        "niveladores": {
            "categoria": CatalogCategory.PATAS_NIVELADORAS,

            "kicker": "Pies de nivelación",

            "titulo": "Elige el tipo",

            "descripcion": (
                "Selecciona la característica del "
                "nivelador que quieres visualizar."
            ),

            "search_placeholder": (
                "Ej. A3N50, MLK-3, ETH-5"
            ),

            "all_label": "Todos los niveladores",

            "tipos": [
                {
                    "value": (
                        CatalogSubcategory
                        .ALTA_RESISTENCIA
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .ALTA_RESISTENCIA
                        .label
                    ),
                },
                {
                    "value": (
                        CatalogSubcategory
                        .ANCLAJE_PISO
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .ANCLAJE_PISO
                        .label
                    ),
                },
                {
                    "value": (
                        CatalogSubcategory
                        .ANTIDERRAPANTE
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .ANTIDERRAPANTE
                        .label
                    ),
                },
                {
                    "value": (
                        CatalogSubcategory
                        .ANTIVIBRACION
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .ANTIVIBRACION
                        .label
                    ),
                },
                {
                    "value": (
                        CatalogSubcategory
                        .CON_ROTULA
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .CON_ROTULA
                        .label
                    ),
                },
                {
                    "value": (
                        CatalogSubcategory
                        .USO_RUDO
                    ),
                    "nombre": (
                        CatalogSubcategory
                        .USO_RUDO
                        .label
                    ),
                },
            ],
        },
    }

    familia_data = tipos_por_familia.get(
        familia
    )

    if not familia_data:
        raise Http404(
            "Familia de productos no encontrada."
        )

    productos_familia = list(
        CatalogItem.objects
        .filter(
            category=(
                familia_data["categoria"]
            ),
            is_active=True,
        )
        .values(
            "name",
            "subcategory",
        )
    )


    for tipo in familia_data["tipos"]:

        nombres_tipo = [
            producto["name"]
            for producto in productos_familia
            if (
                producto["subcategory"]
                == tipo["value"]
            )
        ]

        tipo["count"] = len(
            nombres_tipo
        )

        tipo["search_terms"] = " ".join(
            nombres_tipo
        )


    total_count = len(
        productos_familia
    )

    return render(
        request,
        "core/tipos_ar.html",
        {
            "familia": familia,
            "familia_data": familia_data,
            "tipos": familia_data["tipos"],
            "total_count": total_count,
        },
    )    


def antivibratorios_view(request):
    productos = (
        CatalogItem.objects
        .filter(
            category=(
                CatalogCategory
                .ANTIVIBRATORIOS
            ),
            is_active=True,
        )
        .select_related(
            "antivibration_data"
        )
        .order_by("-id")
    )

    return render(
        request,
        "core/antivibratorios.html",
        {
            "productos": productos,
        },
    )

def patas_niveladoras_view(request):
    productos = (
        CatalogItem.objects
        .filter(
            category=(
                CatalogCategory
                .PATAS_NIVELADORAS
            ),
            is_active=True,
        )
        .select_related(
            "leveler_data"
        )
        .order_by("-id")
    )

    return render(
        request,
        "core/patas.html",
        {
            "productos": productos,
        },
    )

def accionamiento_view(request):
    productos = CatalogItem.objects.filter(
        category=CatalogCategory.ACCIONAMIENTO,
        is_active=True,
    ).order_by("-id")

    return render(
        request,
        "core/accionamiento.html",
        {
            "productos": productos,
        },
    )

def mobiliario_view(request):
    productos = (
        CatalogItem.objects
        .filter(
            category=(
                CatalogCategory
                .MOBILIARIO
            ),
            is_active=True,
        )
        .select_related(
            "leveler_data"
        )
        .order_by("-id")
    )

    return render(
        request,
        "core/mobiliario.html",
        {
            "productos": productos,
        },
    )


@login_required
@permission_required(
    "core.add_catalogitem",
    raise_exception=True,
)
def agregar_producto_view(request):
    """Crea un producto usando CatalogItemForm."""

    if request.method == "POST":
        form = CatalogItemForm(
            request.POST,
            request.FILES,
        )

        if form.is_valid():
            producto = form.save()

            messages.success(
                request,
                (
                    f'El producto "{producto.name}" '
                    "se guardó correctamente."
                ),
            )

            return redirect("productos_dashboard")
    else:
        form = CatalogItemForm()

    return render(
        request,
        "core/add_product.html",
        {
            "form": form,
        },
    )

# El servidor permitido para modelos 3D vive en models.py (lo usa también el Excel)

# Proxy de modelos 3D: público, así que se limita para que nadie pueda
# ocupar el servidor descargando modelos sin parar
MODEL_3D_RATE_SCOPE = "model-3d"
MODEL_3D_RATE_LIMIT = 120          # peticiones por IP (model-viewer pide por partes)
MODEL_3D_RATE_WINDOW_S = 5 * 60
MODEL_3D_TIMEOUT_S = 20
MODEL_3D_MAX_BYTES = 50 * 1024 * 1024
MODEL_3D_MAX_REDIRECTS = 3


class _AllowedModelRedirectHandler(HTTPRedirectHandler):
    """Sigue una redirección solo si va a un servidor permitido.

    urlopen seguía cualquier redirección y se revisaba hasta el final, cuando
    Django ya había hecho la petición; ahora se revisa cada salto antes.
    """

    max_redirections = MODEL_3D_MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_allowed_3d_model_url(newurl):
            raise HTTPError(newurl, 502, "Redirección no autorizada", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_model_3d_opener = build_opener(_AllowedModelRedirectHandler)


@require_GET
def catalog_model_3d_proxy(
    request,
    product_id,
):
    """
    Entrega un GLB remoto como recurso del mismo dominio.

    Los modelos originales actualmente responden
    correctamente, pero no incluyen CORS.

    El navegador solicita este endpoint de Django
    y Django realiza la petición al origen remoto.
    """

    ip = client_ip(request)

    if is_limited(MODEL_3D_RATE_SCOPE, ip, MODEL_3D_RATE_LIMIT):
        response = HttpResponse(
            "Demasiadas descargas de modelos 3D. "
            "Espera unos minutos.",
            status=429,
            content_type="text/plain",
        )
        response["Retry-After"] = str(MODEL_3D_RATE_WINDOW_S)
        return response

    hit(MODEL_3D_RATE_SCOPE, ip, MODEL_3D_RATE_WINDOW_S)

    product = get_object_or_404(
        CatalogItem.objects.select_related(
            "antivibration_data",
            "leveler_data",
        ),
        pk=product_id,
        is_active=True,
    )

    source_url = (
        product.external_model_3d_url
    )

    if not source_url:
        raise Http404(
            "Este producto no tiene modelo 3D."
        )

    if not is_allowed_3d_model_url(
        source_url
    ):
        raise Http404(
            "Origen de modelo 3D no autorizado."
        )


    headers = {
        "User-Agent": (
            "SMAV-INAHER-3D-Proxy/1.0"
        ),
        "Accept": (
            "model/gltf-binary,"
            "application/octet-stream,"
            "*/*"
        ),
    }


    # model-viewer puede pedir únicamente
    # una sección del GLB.
    range_header = request.headers.get(
        "Range"
    )

    if range_header:
        headers["Range"] = (
            range_header
        )


    upstream_request = Request(
        source_url,
        headers=headers,
    )


    try:
        upstream = _model_3d_opener.open(
            upstream_request,
            timeout=MODEL_3D_TIMEOUT_S,
        )

    except HTTPError as exc:

        # 416, 404, etc.
        return HttpResponse(
            status=exc.code,
        )

    except (URLError, TimeoutError, OSError):

        return HttpResponse(
            "No fue posible obtener "
            "el modelo 3D.",
            status=502,
            content_type="text/plain",
        )


    final_source_url = (
        upstream.geturl()
    )

    if not is_allowed_3d_model_url(
        final_source_url
    ):
        upstream.close()

        return HttpResponse(
            "URL final de modelo 3D no autorizada.",
            status=502,
            content_type="text/plain",
        )


    status = getattr(
        upstream,
        "status",
        200,
    )


    content_type = (
        upstream.headers.get(
            "Content-Type",
            "model/gltf-binary",
        )
        .split(";")[0]
        .strip()
    )


    # El proveedor debe seguir entregando
    # un archivo binario compatible.
    if content_type not in {
        "model/gltf-binary",
        "application/octet-stream",
        "binary/octet-stream",
    }:
        upstream.close()

        return HttpResponse(
            "El proveedor remoto no devolvió "
            "un modelo GLB válido.",
            status=502,
            content_type="text/plain",
        )


    try:
        declared_size = int(
            upstream.headers.get("Content-Length") or 0
        )
    except ValueError:
        declared_size = 0

    if declared_size > MODEL_3D_MAX_BYTES:
        upstream.close()

        return HttpResponse(
            "El modelo 3D es demasiado grande.",
            status=502,
            content_type="text/plain",
        )


    def stream_model():
        sent = 0
        try:
            while True:

                chunk = upstream.read(
                    64 * 1024
                )

                if not chunk:
                    break

                # Aunque el servidor no diga el tamaño, se corta al límite
                sent += len(chunk)
                if sent > MODEL_3D_MAX_BYTES:
                    break

                yield chunk

        finally:
            upstream.close()


    response = StreamingHttpResponse(
        stream_model(),
        status=status,
        content_type="model/gltf-binary",
    )


    # Conservar encabezados importantes
    # del servidor original.
    passthrough_headers = (
        "Content-Length",
        "Content-Range",
        "ETag",
        "Last-Modified",
    )


    for header_name in passthrough_headers:

        header_value = (
            upstream.headers.get(
                header_name
            )
        )

        if header_value:
            response[
                header_name
            ] = header_value


    # Nuestra propia respuesta sí puede ser usada
    # por model-viewer.
    response[
        "Accept-Ranges"
    ] = "bytes"

    response[
        "Access-Control-Allow-Origin"
    ] = "*"

    response[
        "X-Content-Type-Options"
    ] = "nosniff"

    response[
        "Content-Disposition"
    ] = (
        f'inline; filename="'
        f'{product.pk}.glb"'
    )

    response[
        "Cache-Control"
    ] = (
        "public, max-age=3600"
    )


    return response



def producto_detalle_view(request, nombre_producto):
    # Un producto que no existe o está dado de baja responde 404
    producto_encontrado = CatalogItem.objects.select_related(
        "antivibration_data",
        "leveler_data",
    ).filter(
        name=nombre_producto,
        is_active=True,
    ).first()

    if producto_encontrado is None:
        raise Http404(
            "El producto no existe."
        )

    producto_encontrado.description = (
        remove_description_rows(
            normalize_kg_text(
                sanitize_catalog_html(
                    producto_encontrado.description
                )
            ),
            # El modelo ya se ve con el botón de la página
            HIDDEN_DESCRIPTION_ROWS,
        )
    )

    # Ficha técnica como botón, solo si su link no aparece ya en la tabla
    ficha_url = producto_encontrado.catalog_technical_sheet_url
    if ficha_url and (
        ficha_url in producto_encontrado.description
        or escape(ficha_url) in producto_encontrado.description
    ):
        ficha_url = ""

    return render(
        request,
        "core/producto_detalle.html",
        {
            "producto": producto_encontrado,
            "ficha_url": ficha_url,
        },
    )

def producto_ar_detalle_view(
    request,
    nombre_producto,
):

    producto = get_object_or_404(
        CatalogItem.objects.select_related(
            "antivibration_data",
            "leveler_data",
        ),
        name=nombre_producto,
        is_active=True,
    )

    producto.description = (
        sanitize_catalog_html(
            producto.description
        )
    )

    if not producto.model_url:

        return render(
            request,
            "core/modelos_ar_categoria.html",
            {
                "productos": [],

                "categoria":
                    producto.category,

                "categoria_nombre":
                    producto.get_category_display(),

                "subcategoria":
                    producto.subcategory or "",

                "empty_title": (
                    "No hay modelo 3D disponible "
                    "para el producto seleccionado"
                ),

                "empty_text": (
                    "Este producto todavía no cuenta "
                    "con un modelo 3D o AR disponible."
                ),
            },
        )


    return render(
        request,
        "core/producto_ar_detalle.html",
        {
            "producto": producto,
        },
    )

@login_required
@permission_required(
    "core.change_catalogitem",
    raise_exception=True,
)
def editar_producto_view(request, product_id):
    """Edita un producto usando CatalogItemForm."""

    producto = get_object_or_404(
        CatalogItem,
        pk=product_id,
    )

    old_files = {
        "image": (
            producto.image.name
            if producto.image
            else ""
        ),
        "model_3d": (
            producto.model_3d.name
            if producto.model_3d
            else ""
        ),
        "ar_model": (
            producto.ar_model.name
            if producto.ar_model
            else ""
        ),
    }

    if request.method == "POST":
        form = CatalogItemForm(
            request.POST,
            request.FILES,
            instance=producto,
        )

        if form.is_valid():
            producto_actualizado = form.save()

            for field_name, old_name in old_files.items():
                new_file = getattr(
                    producto_actualizado,
                    field_name,
                )

                new_name = (
                    new_file.name
                    if new_file
                    else ""
                )

                if old_name and old_name != new_name:
                    model_field = (
                        producto_actualizado
                        ._meta
                        .get_field(field_name)
                    )

                    model_field.storage.delete(
                        old_name
                    )

            messages.success(
                request,
                (
                    f'El producto '
                    f'"{producto_actualizado.name}" '
                    "se actualizó correctamente."
                ),
            )

            return redirect("productos_dashboard")
    else:
        form = CatalogItemForm(
            instance=producto,
        )

    return render(
        request,
        "core/editar_producto.html",
        {
            "producto": producto,
            "form": form,
        },
    )

def modelos_ar_categoria_view(
    request,
    categoria,
):
    """
    Muestra los productos activos de una categoría.

    Si recibe una subcategoría, muestra únicamente
    los productos pertenecientes a ella.
    """

    categorias_validas = dict(
        CatalogCategory.choices
    )

    if categoria not in categorias_validas:
        raise Http404(
            "Categoría no encontrada."
        )

    productos_queryset = (
        CatalogItem.objects
        .filter(
            category=categoria,
            is_active=True,
        )
        .select_related(
            "antivibration_data",
            "leveler_data",
        )
        .order_by(
            "sort_order",
            "name",
        )
    )

    subcategoria = (
        request.GET.get(
            "subcategoria",
            ""
        )
        .strip()
    )

    if subcategoria:

        productos_queryset = (
            productos_queryset
            .filter(
                subcategory=subcategoria
            )
        )


    productos = list(
        productos_queryset
    )

    return render(
        request,
        "core/modelos_ar_categoria.html",
        {
            "productos": productos,

            "categoria": categoria,

            "categoria_nombre": (
                categorias_validas[
                    categoria
                ]
            ),

            "subcategoria":
                subcategoria,
        },
    )