# Initiative hub

Formato nuevo de página de iniciativa. Es común a todas las iniciativas y se
activa una por una (`details.hub.enabled` en `initiative_page`). La primera es
GTNH (Working Group on Snow and Ice). Complementa [[Initiative pages]]: usa su
tabla, sus imágenes y su cuestionario.

## Qué añade

- Portada de una sola página en `/group/<name>`: cifras calculadas, About,
  dashboard "Working locations and activities" (mapa Leaflet, filtros por país y
  tipo, gráficos Chart.js, panel de país), Datasets, Data stories, Events,
  News, Publications, Learning, Members y Contribute.
- Pestañas `/group/<name>/activities` y `/group/<name>/partners`.
- Panel de los admin de la iniciativa en `/group/<name>/manage`.
- "Request to join" con dos roles: miembro (por defecto) o administración.
- Conexión con IHP-IX: el formulario de reporte ofrece las iniciativas del
  usuario; un admin puede adjuntar actividades publicadas.

## Módulos

| Archivo | Contenido |
|---|---|
| `initiative_hub_rules.py` | Reglas puras: validación y agregación del dashboard. Sin CKAN |
| `initiative_hub_store.py` | Tablas `initiative_associate`, `initiative_site`, `initiative_activity` |
| `initiative_hub.py` | Datos de página, permisos, escrituras, acciones API |
| `initiative_hub_views.py` | Rutas públicas y panel de administración |
| `templates/initiative/hub/` | Portada, pestañas, cabecera y panel |
| `public/css/initiative-hub.css`, `public/js/initiative-hub.js` | Estilos (bajo `.inh`) y dashboard |

En los archivos existentes los cambios están marcados con "Initiative hub":
`initiative.py`, `plugin.py`, `initiative_membership.py` y sus vistas,
`ihpix_service.py`, `controller.py`, `templates/ihpix/report.html`.

## Datos

- **Asociados**: personas con rol (`coordinator`, `vice_coordinator`,
  `national_representative`, `member`), con o sin cuenta. Un coordinador, un
  vice-coordinador y un representante nacional por país; lo garantizan índices
  únicos parciales.
- **Sitios**: `site` o `venue`, con coordenadas.
- **Actividades**: cada fila es un puntero a una actividad IHP-IX o un registro
  propio de la iniciativa. Los registros propios no entran en las estadísticas
  de IHP-IX.
- **Bloque `hub`** de `initiative_page.details`: países con nota y coordenadas,
  socios, enlaces, ideas de historias, subidas sugeridas, textos de sección.
  `normalize_details` lo conserva y page-setup no lo borra.

## Qué se ve en público

Una actividad IHP-IX aparece solo si está `published` y su enlace es público.
Nunca salen emails ni asociados no públicos. El JSON del dashboard va en
`<script type="application/json">` sin `<`, `>` ni `&` literales.

## Permisos

- Modificar página, nómina, sitios, socios o actividades: `group_update` sobre
  el grupo (admin de la iniciativa o sysadmin).
- Enlazar un reporte IHP-IX propio: ser miembro o admin del grupo.
- `initiative_hub_import` e `initiative_hub_upload`: solo sysadmin.

Las funciones que escriben dentro de una transacción ajena (aprobar una
solicitud, guardar un reporte) no capturan errores ni hacen `rollback`: un
`rollback` silencioso ahí perdería la membresía o el reporte.

## Carga de GTNH

`data/initiatives/gtnh.json` y `scripts/seed_initiative.py`. La carga va por la
API con un token temporal de la cuenta de servicio; repetirla actualiza por
clave estable.

Las fotos están en `public/initiative_media/gtnh/` y son todas de licencia
abierta (Wikimedia Commons, NASA, Copernicus); autor, licencia y origen de cada
una en `CREDITS.md`, y el crédito se muestra bajo la foto. Las del diseño eran
de bancos de imágenes con licencia y no se usan: este repositorio es público.
Para otra iniciativa, el script también puede subir imágenes desde una carpeta
local (`--images`, valores `upload:<archivo>` en el archivo de datos).

## Pruebas

- Sin CKAN (CI `Theme checks`): `test_initiative_hub_rules.py`,
  `test_initiative_hub_seed.py`, `test_initiative_hub_render.py`.
- Con PostgreSQL y CKAN (`INITIATIVE_TEST_DATABASE_URL`):
  `test_initiative_membership_db.py` (incluye unirse como miembro) y
  `test_initiative_hub_store_db.py`.
