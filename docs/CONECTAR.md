# Cómo abrir VeoVeo en otra pantalla

Primero abre VeoVeo en el equipo que graba. En Synology, entra en **Centro de paquetes → VeoVeo → Abrir** y usa tu cuenta de VeoVeo. Guarda el archivo de recuperación en un lugar privado. Para conectarte desde tu casa, usa la misma red de confianza y permite el acceso a la red local si el sistema te lo pide.

## Elige el grabador

| Desde dónde | Qué hacer |
| --- | --- |
| iPhone, iPad o navegador de la computadora | Abre [VeoVeo en mi red](http://veoveo.local:8099/). Si ya tienes una sesión abierta en otro equipo, allí puedes elegir **Ajustes → Vincular un dispositivo → Abrir en un teléfono o tableta** y escanear el QR. |
| Aplicación para Mac | Elige **Otro grabador**, selecciona el que reconoces y pulsa **Conectar**. También puedes escribir solo la IP del NAS o la dirección completa. |
| Apple TV con la versión de prueba instalada | Elige el grabador con el control. Si no aparece, pulsa **Buscar** u **Otra dirección**. Si escribes la IP del NAS, pulsa **Obtener código**. |

Si hay más de un grabador, compara la dirección con la que ves en **Ajustes → Vincular un dispositivo → Tu grabador**. En redes que bloquean la búsqueda, abre esa dirección completa en el navegador. Si usas otro puerto, inclúyelo. El nombre corto funciona en redes compatibles con Bonjour, con el puerto habitual 8099 libre y el nombre disponible. Fuera de casa, usa tu dirección HTTPS de [acceso remoto](TAILSCALE.md).

## Entra sin escribir la contraseña en el televisor

1. En la nueva pantalla elige **Entrar con otro dispositivo**. En el Apple TV, el código aparece al elegir el grabador.
2. Con tu teléfono, escanea el QR que acompaña al número. Si el teléfono te pide iniciar sesión, usa tu cuenta de VeoVeo. También puedes abrir **Ajustes → Vincular un dispositivo** desde una sesión de administrador en ese grabador y escribir los ocho dígitos.
3. Verifica que el tipo de equipo y el número coincidan con la pantalla que tienes delante. Pulsa **Permitir acceso**. Si no reconoces la solicitud, pulsa **Rechazar**. El código vence en tres minutos y solo se puede usar una vez.
4. En la pantalla nueva, abre **En vivo**. Elige una cámara para escucharla. Para volver a un momento anterior, abre **Grabaciones** y escoge la fecha y la hora.

El QR de **Abrir en un teléfono o tableta** abre la página del grabador. El que aparece junto a los ocho dígitos abre una solicitud que debes confirmar. Nunca compartas fotos de los códigos. No escribas tu contraseña de DSM en VeoVeo.

**Quién puede ver los videos.** Las pantallas vinculadas pueden ver cámaras, escuchar, revisar actividad y guardar grabaciones disponibles por un máximo de 30 días. No pueden administrar el grabador. Si otras personas usan el televisor, revisa la opción **Mantener la sesión**. Para retirar el acceso, abre **Ajustes → Vincular un dispositivo → Pantallas vinculadas** y pulsa **Quitar**. Las copias guardadas antes de retirar el acceso permanecen en el dispositivo.

## Busca las cámaras desde tu cuenta de administrador

1. Ve a **Añadir cámara → Buscar**. El grabador busca cámaras compatibles en su red local. Elige la tuya y completa los datos de esa cámara.
2. Si no aparece, revisa que esté encendida y que el fabricante permita ONVIF o RTSP. En **Configuración manual** usa la dirección de video indicada por el fabricante.
3. Confirma que la cámara muestre video y audio si tiene micrófono. Espera a que guarde el primer minuto y comprueba el video en **Grabaciones**.

## Privacidad y compatibilidad

El grabador compatible anuncia su dirección en la red local una vez creada la cuenta. Para ocultarla, desactiva **Ajustes → Vincular un dispositivo → Mostrar en mi red local**. Los equipos pueden recordar la dirección durante un minuto. Ocultar el grabador mantiene las sesiones que ya autorizaste. HTTP local no cifra el tráfico. Usa una red de confianza y evita exponer el puerto al internet.

La búsqueda de grabadores y la búsqueda de cámaras son independientes. El grabador busca cámaras al añadirlas. Las pantallas buscan VeoVeo, sin tener que conocer la dirección de cada cámara. El grabador integrado de esta versión para Mac funciona en la propia Mac. Para ver el Synology usa **Otro grabador**. La versión de prueba de Apple TV se instala por separado.
