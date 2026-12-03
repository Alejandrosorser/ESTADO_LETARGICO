# ESTADO LETÁRGICO

Observatorio de la corrupción política en España desde 1977 (antes «PRESOE», repositorio PRESOEV2).

Web: https://alejandrosorser.github.io/ESTADO_LETARGICO/

## Qué hay en la web

- **Pestañas de partido:** todos los partidos de la democracia y una pestaña con todos juntos.
- **Selector de periodo:** toda la democracia, un año, un rango de años, un presidente del Gobierno o una legislatura.
- **Red:** tres formas de verla: red de conexiones en 2D, red 3D flotante con movimiento suave y listado desplegable de causas. Fotos de Wikipedia; candado rojo = en prisión, gris = pasó por prisión.
- **Causas:** fichas de todas las causas e implicados, con buscador y filtros por estado judicial, temática y ámbito.
- **Corruptómetro:** ranking de partidos, podio con estimación económica, temáticas, ministerios, legislaturas e intensidad por año de gobierno.
- **Elecciones:** generales y autonómicas, con hemiciclo, escaños, votos, gobierno y pactos de cada elección.

## App para iPhone

`app.html` es la app: la misma información con un diseño limpio para el móvil (pestañas abajo, hojas para elegir partido y periodo, modo claro/oscuro automático y uso sin conexión).
Para instalarla: abre la dirección de la web terminada en `/app.html` en Safari, pulsa Compartir y elige «Añadir a pantalla de inicio».

## Archivos

| Archivo | Contenido | Quién lo actualiza |
| --- | --- | --- |
| `index.html` | La web | — |
| `datos.js` | Causas de 2018 a hoy, relojes y titulares | Los robots, cada día |
| `historico.js` | 154 causas de todos los partidos desde 1977 (anexos de Wikipedia, prensa y CGPJ) | El robot de IA (cambios sensibles por Pull Request) |
| `elecciones.js` | Resultados electorales y pactos | A mano, tras cada elección |
| `estado-letargico-preview.png` | Imagen al compartir el enlace | — |
| `app.html`, `manifest.webmanifest`, `sw.js` | App para iPhone (instalable, funciona sin conexión) | — |
| `icono-*.png`, `arranque-*.png` | Icono y pantallas de arranque de la app | — |
| `scripts/` y `.github/workflows/` | Robots de actualización | — |

## Robots

- **Titulares** (`actualiza-ticker.yml`): cada mañana.
- **IA** (`propuesta-ia.yml`): actualiza `datos.js` y revisa las causas abiertas de `historico.js`, y cada día unas cuantas de las marcadas como «desenlace sin verificar» para ir completándolas. Lo no sensible se publica solo; cualquier cambio de estado judicial llega como Pull Request para revisarlo.
  Necesita el secreto `ANTHROPIC_API_KEY` (Settings → Secrets and variables → Actions).

Presunción de inocencia: toda persona no condenada por sentencia firme es inocente.
