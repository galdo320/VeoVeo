# VeoVeo en español

[English](../README.md) · [Conectar dispositivos](CONECTAR.md) · [Historial de versiones](CHANGELOG.md)

Mira tus cámaras en vivo, busca un evento y guarda un clip en MP4. Las grabaciones se quedan en tu Synology o computadora.

## Descargas

**VeoVeo 0.9.20 · Versión de prueba** · [Novedades](https://github.com/galdo320/VeoVeo/releases/tag/v0.9.20) · [Demo sin cámaras](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Demo.html)

Elige un solo archivo según dónde vas a grabar.

| Equipo | Descarga | Requisitos |
| :--- | :--- | :--- |
| **Synology** | [VeoVeo 0.9.20 - Synology.spk](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-0044-x86_64.spk) | NAS x86-64, DSM 7.2.1 o posterior y [Container Manager](INSTALL.md#synology-nas) |
| **Mac** | [VeoVeo 0.9.20 - macOS.zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-0.9.20-macOS-universal.zip) | macOS 12 o posterior, Intel o Apple Silicon. [Guía de Mac](../macos/README.md) |
| **Windows** | [VeoVeo 0.9.20 - Windows (Docker).zip](https://github.com/galdo320/VeoVeo/releases/download/v0.9.20/VeoVeo-Windows-0.9.20.zip) | [Docker Desktop](DESKTOP.md) |

Si ya tienes el paquete de VeoVeo en tu Synology y usas el canal de prueba, entra en **Ajustes → Actualizaciones → Buscar actualizaciones**. La grabación se pausa unos segundos durante el reinicio. Para una instalación nueva abre el archivo SPK desde **Centro de paquetes → Instalación manual**. Conserva el nombre original del archivo para [verificarlo](SYNOLOGY-PACKAGE.md).

La app de Mac tiene firma local de prueba. Apple todavía no la ha notarizado. Si macOS bloquea la app, mantén los ajustes de seguridad y consulta la [opción con Docker](DESKTOP.md). Si usas la versión 0.7, conserva tu proyecto y sus respaldos. Hay [límites al importar bibliotecas antiguas](MIGRATION.md).

## Del aviso al video

![La demo de VeoVeo con cuatro cámaras, avisos y una línea de tiempo común](screenshots/live-es.jpg)

1. Agrega una cámara ONVIF o un enlace RTSP. Comprueba que puedes reproducir una grabación reciente.
2. Busca en **Actividad** el día y la cámara del evento. Si la miniatura tiene rayas, VeoVeo intenta obtener otra del mismo momento. Si no hay una imagen válida, el evento sigue disponible sin foto.
3. Compara las cámaras en **Grabaciones**. A 8× y 16× se muestran imágenes sin sonido. Vuelve a 1× para revisar los detalles y escuchar una cámara. Si hay tramos sin grabar o falta una referencia de tiempo fiable, puede haber diferencias entre vistas.
4. Selecciona el intervalo que quieres guardar y exporta el clip.

![Galería de actividad con eventos de ejemplo](screenshots/events-es.jpg)

Las capturas provienen de la demo con imágenes y eventos simulados. Para probarla, descarga el archivo HTML, ábrelo en el navegador y selecciona español en el menú de idioma.

## Más pantallas

En **iPhone** o **iPad** abre la dirección de tu grabador en Safari. Para el **Apple TV** hay una app de prueba independiente. Esta descarga del grabador no incluye las apps nativas de iPhone, iPad ni Apple TV.

[Conecta otra pantalla](CONECTAR.md) · [Descripción local de eventos](LOCAL-AI.md) · [Pruebas y límites](VALIDATION.md)
