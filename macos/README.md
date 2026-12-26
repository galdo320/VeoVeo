# VeoVeo 0.9.14 para Mac

**Abre `VeoVeo.app`.** Si recibiste el archivo `VeoVeo-0.9.14-macOS-universal.zip`, haz doble clic para descomprimirlo y mueve la app a **Aplicaciones**. La misma app sirve para Mac Intel y Apple silicon. Incluye el grabador, el reproductor y el motor de IA. Puedes usar las cámaras sin descargar modelos, instalar Docker ni abrir Terminal.

Esta versión de prueba tiene una firma local. Aún no tiene firma de distribución Developer ID ni notarización de Apple. Si macOS bloquea la copia en otra Mac, conserva las protecciones de seguridad y espera una versión notarizada. El ZIP de fuentes multimedia es solo para desarrollo.

## 1. Prueba la Mac antes de usarla como grabador

Necesitas macOS 12 Monterey o posterior. Instala las últimas actualizaciones disponibles para tu equipo. La versión de macOS y el rendimiento varían entre modelos del mismo año.

1. Abre **Esta Mac → Probar esta Mac con 4 cámaras**.
2. Elige **Probar video y audio**. Mantén la ventana visible. Verás cuatro patrones de prueba a 2688 × 1520 y 20 cuadros por segundo. El sonido se mantiene silenciado.
3. Lee el resultado. La app mide la carga y la fluidez en vivo, revisa la pista de audio de cada archivo y abre las cuatro grabaciones a la vez. La prueba usa una carpeta temporal y la elimina al terminar. Tus cámaras y tus videos quedan aparte.
4. Si ya descargaste un modelo en **esta Mac**, también puedes elegir **Incluir Gemma**. La app mide cuánto tarda en describir una imagen de muestra mientras graba y muestra las cuatro señales. La prueba usa los archivos locales del modelo. Puede tardar varios minutos. Si falta memoria, prueba con E2B o deja las descripciones apagadas.

La prueba es breve. Antes de depender de esta Mac para grabar día y noche, verifica también tus cámaras reales, la conexión y el espacio disponible.

### Ver grabaciones a otra velocidad

En **Grabaciones**, pulsa **1×** junto a los controles de reproducción. En **Actividad**, abre un aviso y usa **Velocidad** debajo del video. Puedes escoger 0.5×, 1×, 1.5×, 2×, 2.5×, 3× o 4×, incluso si el video está en pausa. El cambio se aplica a las cámaras que estás revisando. Si quieres oír un detalle o revisar un movimiento rápido, vuelve a 1× o a 0.5×.

Los videos guardados y las descargas conservan su duración original. Al volver a **En vivo** se restablece 1×.

## 2. Elige dónde grabar

### Quiero usar la Mac como grabador

1. Elige **Esta Mac → Abrir grabador**. Crea tu contraseña de 12 caracteres o más. Tu primer usuario es `admin`. Guarda el archivo de recuperación en un lugar privado. Esta cuenta es independiente de la del NAS.
2. Permite el acceso a la red local cuando macOS lo solicite. Conecta las cámaras y la Mac a la misma red. En **Cámaras**, añade cada cámara con sus propios datos de acceso. Elige el video principal H.264 a 1520p y activa el audio si la cámara lo ofrece.
3. En **En vivo**, elige la cuadrícula. Comprueba que las cuatro cámaras indican que están grabando. Pulsa la bocina de una cámara para escucharla. Puedes cambiar a otra sin detener la grabación.
4. Espera a que se guarde el primer minuto. En **Grabaciones**, selecciona una hora anterior y verifica el video y el sonido de cada cámara. Usa **En vivo** para volver.
5. En **Almacenamiento**, revisa el espacio y ajusta cuánto video quieres guardar. Cuatro cámaras de 2,5 Mb/s cada una usan unos **108 GB al día** solo en video. El audio y los archivos auxiliares añaden espacio. En una instalación nueva, VeoVeo intenta mantener **20 GiB libres** en el disco y elimina primero las grabaciones antiguas sin protección cuando hace falta. Guarda aparte los videos importantes.

**Para seguir grabando**, deja la Mac encendida, conectada a la corriente y con la tapa abierta si es una portátil. Puedes cerrar la ventana. Detener el grabador, salir con ⌘Q, dejar la Mac en reposo o apagarla interrumpe la grabación. Tras reiniciar la Mac, abre la app y elige **Abrir grabador** de nuevo.

**Carpeta del grabador** abre `~/Library/Application Support/VeoVeo DVR` en Finder. Allí se guardan la cuenta, los modelos y las grabaciones. Conserva esa carpeta al cambiar la app. El grabador de esta versión escucha solo en la propia Mac.

### Quiero ver las cámaras de un Synology u otro grabador

1. Elige **Otro grabador** y permite el acceso a la red local. Selecciona el equipo que reconoces y pulsa **Conectar**. Si no aparece, escribe la IP del NAS o la dirección completa. Usa HTTP solo en una red de confianza. Fuera de casa, usa la dirección HTTPS del grabador.
2. Para ver las cámaras sin escribir la contraseña en la Mac, elige **Entrar con otro dispositivo**. Escanea el código con el teléfono. También puedes abrir **Ajustes → Vincular un dispositivo** en el equipo donde ya iniciaste sesión y escribir los ocho dígitos.
3. Compara el código en ambas pantallas antes de elegir **Permitir acceso**. La pantalla puede ver, escuchar y guardar grabaciones durante 30 días. En **Ajustes → Vincular un dispositivo → Quitar** puedes retirarle el acceso. Para administrar el grabador, usa tu cuenta en lugar del código.

El grabador original sigue guardando los videos. La app muestra su panel y sus funciones. Abrir el panel desde la Mac no cambia la versión del NAS ni copia su cuenta, cámaras, grabaciones o modelos.

## 3. Configura Gemma si quieres descripciones

Abre **Ir a → IA local** o **Ajustes → IA local**. También puedes marcar la casilla de Gemma al crear tu cuenta. Abrir ese panel no descarga modelos.

1. Descarga las herramientas de detección y activa la detección de personas, animales y vehículos en movimiento. La descarga para Mac ocupa unos 43 MB.
2. Elige un modelo. Empieza con **E2B** en una Mac de 16 GB. Los requisitos son de memoria **disponible** después de abrir macOS y el grabador.

   | Gemma 4 | Espacio aproximado | Memoria libre para empezar |
   | --- | ---: | ---: |
   | E2B | 3,91 GB | 6 GiB |
   | E4B | 6,15 GB | 10 GiB |

3. Pulsa **Descargar**. VeoVeo verifica los archivos. Si corresponde, pulsa **Usar este modelo**. Escoge **Español → Puerto Rico** para expresiones como «carro gris» y guarda la selección. Activa **Descripciones de Gemma**. Las descripciones anteriores se conservan.
4. **En disco** muestra el espacio de ambos modelos. Descargar otro modelo conserva el anterior. Los dos ocupan aproximadamente 10,05 GB en total. Para liberar espacio, deja activo el que prefieras, selecciona el otro en la lista y pulsa **Borrar**. Confirma **Borrar modelo**. Si solo tienes uno activo, desactiva las descripciones antes de borrarlo. Tus videos y las descripciones ya guardadas se conservan. Cambiar de modelo puede descartar descripciones pendientes.

El detector clasifica objetos y Gemma describe una imagen seleccionada. El análisis se ejecuta en el equipo que graba. La descarga de los modelos necesita internet. Las imágenes no se envían a un servicio de IA. Si el equipo está muy ocupado, VeoVeo da prioridad a la grabación.

## 4. Compara una alerta con el video

En **Actividad**, abre el aviso y pulsa **Foto del aviso**. Pulsa **Volver al video** para comparar. Cuando hay grabación disponible, el clip incluye hasta 5 segundos anteriores al inicio de la actividad y hasta 20 segundos después de que termina. Una interrupción puede reducir ese intervalo.

Durante la reproducción, la app busca una imagen parecida a la foto. Si la encuentra, pulsa **Repetir momento** para volver justo antes de ese punto o **Ver todas a esta hora** para revisar las demás cámaras. La comparación es aproximada. Si el grabador aún está guardando el video, deja abierto el aviso. VeoVeo espera y vuelve a buscarlo automáticamente durante aproximadamente un minuto. Si sigue sin aparecer, pulsa **Reintentar video**. Si falta video o la detección fue incorrecta, la foto por sí sola no demuestra qué ocurrió.
