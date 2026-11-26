from django.urls import path

from . import views


urlpatterns = [
    path(
        "",
        views.home,
        name="home",
    ),
# Dashboard principal
    path(
        "dashboard/",
        views.dashboard,
        name="dashboard",
    ),

    # Administración de usuarios
    path(
        "dashboard/usuarios/",
        views.usuarios_dashboard_view,
        name="usuarios_dashboard",
    ),
    path(
        "dashboard/usuarios/nuevo/",
        views.crear_usuario_view,
        name="crear_usuario",
    ),
    path(
        "dashboard/usuarios/<int:user_id>/permisos/",
        views.permisos_usuario_view,
        name="permisos_usuario",
    ),
    path(
        "dashboard/usuarios/<int:user_id>/eliminar/",
        views.eliminar_usuario_view,
        name="eliminar_usuario",
    ),

    # Administración de productos
    path(
        "dashboard/productos/",
        views.productos_dashboard_view,
        name="productos_dashboard",
    ),
    path(
        "dashboard/agregar-producto/",
        views.agregar_producto_view,
        name="agregar_producto",
    ),
    path(
        "dashboard/productos/<int:product_id>/editar/",
        views.editar_producto_view,
        name="editar_producto",
    ),
    path(
        "dashboard/productos/<int:product_id>/eliminar/",
        views.eliminar_producto_view,
        name="eliminar_producto",
    ),

    # Excel del catálogo
    path(
        "dashboard/excel/",
        views.excel_dashboard_view,
        name="excel_dashboard",
    ),
    path(
        "dashboard/excel/exportar/",
        views.exportar_excel_view,
        name="exportar_excel",
    ),
    path(
        "dashboard/excel/importar/",
        views.importar_excel_view,
        name="importar_excel",
    ),

    
    # Catálogo público
    path(
        "catalogo/",
        views.catalogo_view,
        name="catalogo",
    ),
    path(
        "catalogo/antivibratorios/",
        views.antivibratorios_view,
        name="antivibratorios",
    ),
    path(
        "catalogo/patas-niveladoras/",
        views.patas_niveladoras_view,
        name="patas_niveladoras",
    ),
    path(
        "catalogo/accionamiento/",
        views.accionamiento_view,
        name="accionamiento",
    ),
    path(
        "catalogo/mobiliario/",
        views.mobiliario_view,
        name="mobiliario",
    ),
    path(
        "catalogo/modelo-3d/<int:product_id>/",
        views.catalog_model_3d_proxy,
        name="catalog_model_3d",
    ),
    path(
        "catalogo/producto/<path:nombre_producto>/",
        views.producto_detalle_view,
        name="producto_detalle",
    ),
    path(
        "ver-en-tu-maquina/",
        views.ver_en_tu_maquina_view,
        name="ver_en_tu_maquina",
    ),
    path(
        "ver-en-tu-maquina/producto/<path:nombre_producto>/",
        views.producto_ar_detalle_view,
        name="producto_ar_detalle",
    ),
    path(
        "ver-en-tu-maquina/<str:categoria>/",
        views.modelos_ar_categoria_view,
        name="modelos_ar_categoria",
    ),
    path(
        "ver-en-tu-maquina/tipos/<slug:familia>/",
        views.tipos_ar_view,
        name="tipos_ar",
    ),
]