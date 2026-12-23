# CoachView en el iPad (servidor web)

CoachView puede usarse desde Safari en un iPad. Un servidor pequeño de tu red (una
Raspberry Pi, por ejemplo) guarda los vídeos y los análisis, y el iPad hace el trabajo
pesado: reproduce el vídeo con su decodificador por hardware y dibuja las anotaciones.
Por eso una Raspberry Pi va sobrada: solo sirve archivos.

Los archivos son los mismos que los de la aplicación de escritorio (`videos.json`,
`dashboards/*.json` y el `<vídeo>.coachview.json` junto a cada vídeo), así que un
análisis empezado en el iPad se puede terminar en el ordenador y al revés.

## Qué se puede hacer desde el iPad

- **Biblioteca**: ver los partidos, subir vídeos desde Fotos o Archivos y editar los
  datos del partido.
- **Reproductor**: avance fotograma a fotograma, saltos de 5 s, velocidades de 0,25× a 2×
  y una línea de tiempo con zoom (todo, 10 min, 2 min, 30 s) que marca eventos y dibujos.
- **Etiquetado con el tablero**: eventos puntuales, con duración y de grabación
  (inicio/fin, con grupos exclusivos; mantén pulsado un botón que esté grabando para
  cancelarlo); descriptores en botones, desplegable o número; posición en el campo.
  Como en el escritorio, al etiquetar un evento con descriptores se abre una ventana para
  rellenarlos (Intro guarda, Esc omite, también con sus teclas; se puede desactivar en
  Ajustes del análisis). Mientras analizas, el tablero muestra solo los eventos; los
  descriptores aparecen en él al editar un evento que selecciones en la lista.
- **Dictado por voz** (necesita HTTPS, ver más abajo): el botón 🎤 o la tecla V activan
  el micrófono. Di un evento del tablero («placaje», «golpe de castigo»), después sus
  descriptores («rival éxito veintidós rival») y «listo»: el vídeo sigue si se estaba
  reproduciendo. También «pausa», «continuar», «deshacer» y «fin» (o «fin posesión
  propia») para terminar un evento de grabación. Usa el reconocimiento de voz del propio
  iPad, que según el modelo puede necesitar internet; lo dicho se interpreta en el
  servidor con las mismas reglas que el escritorio.
- **Eventos**: lista filtrable, ajustar el inicio y el final a la posición actual, ver un
  clip o reproducir seguidos todos los eventos de una categoría.
- **Dos modos de trabajo** en el panel lateral, **Estadísticas** (tablero y eventos) y
  **Dibujo** (herramientas y estilo), que se alternan con el selector de arriba del
  panel. Cada vídeo se abre en Estadísticas.
- **Dibujos**: lápiz, flecha, flecha curva, línea, curva, rectángulo, elipse, polígono,
  foco, foco libre, texto, distancia, ángulo, área y calibración en metros. Cada dibujo
  tiene su color, grosor, línea discontinua, relleno, tamaño de texto y tiempo en
  pantalla. Con «Seleccionar» se mueven los dibujos o sus puntos.
- **Deshacer y rehacer**, y guardado automático en el servidor.
- **Exportar** los eventos a CSV o el informe a Excel (se descargan en Archivos).
- Con un **teclado externo**: espacio (reproducir o pausar), ← → (fotograma), Mayús+← →
  (salto), ⌘Z / ⌘⇧Z (deshacer / rehacer), Supr (borrar), Tab (cambiar entre Estadísticas y
  Dibujo; se puede cambiar en Más opciones → Ajustes del análisis) y las teclas del
  tablero, que solo funcionan en modo Estadísticas.

Por ahora solo están en la aplicación de escritorio el editor de tableros, el
seguimiento automático de jugadores, la exportación de clips de vídeo y el informe PDF.
Los seguimientos hechos en el escritorio sí se ven en el iPad.

## Instalación en una Raspberry Pi

Vale una Raspberry Pi 4 o 5 con Raspberry Pi OS (64 bits). Para guardar los partidos
conviene un disco USB: un partido en 1080p ocupa entre 2 y 4 GB.

```bash
sudo apt update && sudo apt install -y git ffmpeg python3-venv
git clone <url-del-repositorio> ~/CoachView
cd ~/CoachView
python3 -m venv .venv
.venv/bin/pip install -r requirements-web.txt
.venv/bin/python -m coachview.web --password "una-contraseña" --https
```

El programa muestra la dirección que hay que abrir en el iPad, por ejemplo
`https://192.168.1.50:8000`. El iPad pide la contraseña la primera vez (el usuario da
igual) y la recuerda.

Para que arranque solo al encender la Raspberry, sigue los pasos de
[`deploy/coachview-web.service`](../deploy/coachview-web.service).

Opciones útiles:

| Opción | Para qué sirve |
|---|---|
| `--data-dir` | carpeta de datos (por defecto `~/.local/share/CoachView`, la misma que usa la app de escritorio) |
| `--media-dir` | dónde se guardan los vídeos subidos (por defecto `<data-dir>/videos`) |
| `--password` | contraseña de acceso (o la variable `COACHVIEW_PASSWORD`) |
| `--port` | puerto (por defecto 8000) |
| `--https` | HTTPS con un certificado propio (lo necesita el dictado por voz) |
| `--cert` / `--key` | HTTPS con otro certificado, p. ej. el de `tailscale cert` |

## HTTPS y certificado (para el dictado por voz)

Safari solo deja usar el micrófono en páginas HTTPS. Con `--https` el servidor crea, la
primera vez, una autoridad de certificación propia y un certificado para sus direcciones
en la red (se guardan en `<data-dir>/tls`; el del servidor se renueva solo). Hay que
decirle una vez al iPad que confíe en esa autoridad:

1. En Safari abre `https://<dirección>:8000/ca.crt`. La primera vez Safari avisa de que
   la conexión no es privada: **Mostrar detalles → visitar este sitio web**. Acepta
   descargar el perfil.
2. **Ajustes → Perfil descargado → Instalar** (pide el código del iPad).
3. **Ajustes → General → Información → Ajustes de confianza de certificados**: activa
   «CoachView (autoridad local)».

Desde entonces Safari no vuelve a avisar, aunque cambie la dirección del servidor. Sin
`--https` todo lo demás funciona igual; solo falta el dictado. Con `--https`, las direcciones antiguas con `http://`
(y los iconos de la pantalla de inicio guardados así) se redirigen solas a `https://`.

## En el iPad

1. Abre la dirección en Safari.
2. Compartir → **Añadir a pantalla de inicio**. Así se abre a pantalla completa, como
   una aplicación más.
3. Sube un vídeo con **Subir vídeo**, o copia los archivos en la carpeta de vídeos del
   servidor (por red o con un USB) y pulsa ⟳ en la biblioteca.

## Formatos de vídeo

Safari reproduce MP4/MOV con H.264 o HEVC (H.265), que es lo que graban casi todas las
cámaras y móviles. Si subes otro formato, el servidor lo convierte solo:

- **Mismo vídeo en otro contenedor** (MKV, TS…): se copia a MP4 sin recodificar. Va a la
  velocidad del disco, en un par de minutos.
- **Otros códecs** (AVI antiguos, MPEG‑2…): se recodifica a H.264. En una Raspberry Pi
  esto es lento: un partido entero puede tardar horas. Si puedes, conviértelo antes en
  el ordenador con `ffmpeg -i entrada.avi -c:v libx264 -crf 23 -c:a aac salida.mp4`.

La conversión va con prioridad baja, así que mientras tanto se puede seguir usando la
aplicación.

## Compartir datos con la app de escritorio

- **En el mismo ordenador**: arranca el servidor sin `--data-dir` y los dos usarán la
  misma biblioteca: el iPad ve los vídeos que ya tienes en el escritorio, sin subirlos,
  porque el servidor los lee de su carpeta (el portátil tiene que estar encendido y en la
  misma red). Los MP4/MOV con H.264 o HEVC se reproducen tal cual; otros formatos se
  convierten la primera vez.
- **Raspberry Pi y ordenador**: comparte la carpeta de vídeos de la Raspberry (Samba o
  NFS) y abre los vídeos desde ahí en el escritorio. El análisis está junto a cada vídeo,
  así que ambos lo ven.

Si dos dispositivos guardan el mismo análisis a la vez, el segundo recibe un aviso y
elige entre cargar la otra versión o sobrescribirla con la suya. Nunca se pierde nada
sin preguntar.

## Seguridad

El servidor está pensado para tu red local. Pon siempre una contraseña y no lo abras a
Internet. Si necesitas acceso desde fuera, usa una VPN (WireGuard o Tailscale) en vez de
abrir puertos en el router.

## Pruebas

```bash
.venv/bin/pip install httpx
.venv/bin/python -m unittest discover tests
```
