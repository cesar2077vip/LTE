---
name: instagram-video-versions
description: Convierte un video en varias versiones de prueba para Instagram (Reels de prueba / trial reels, A/B testing) y escribe para cada una su título gancho, caption, hashtags, palabras clave SEO, texto alternativo y portada. Úsala cuando el usuario envíe o mencione un video y pida versiones, variantes, pruebas A/B, reels de prueba, o título/hashtags/SEO para Instagram — aunque no diga "skill" ni "versiones" explícitamente (p. ej. "prepara este video para Instagram", "haz reels de este clip").
---

# Versiones de video para Instagram (modo prueba)

Objetivo: a partir de UN video, entregar 3-5 versiones listas para subir como
**Reels de prueba** (Instagram → Reel → "Reel de prueba"/Trial reel: se muestra
primero a no seguidores) y comparar cuál rinde mejor. Cada versión cambia **una
sola variable** frente al control para que la prueba sea legible.

Herramienta: `scripts/ig_versions.py` (solo necesita `ffmpeg` y Python 3).
`S=<ruta de esta skill>/scripts/ig_versions.py`

## Flujo

### 1. Entender el video
```bash
python3 $S analyze VIDEO --out <salida>/trabajo --frames 6
```
Devuelve duración, resolución, orientación, si tiene audio, y fotogramas en
`trabajo/frames/`. **Mira los fotogramas con Read** para entender tema, tono,
producto, persona, texto en pantalla. Si hay audio, transcríbelo con Whisper
(si falta: `pip install openai-whisper`):
```bash
whisper <salida>/trabajo/audio_16k.wav --model base --output_dir <salida>/trabajo \
  --output_format txt --fp16 False   # añade --language es si sabes el idioma
```
Lee `trabajo/audio_16k.txt`: lo que se dice es la mejor fuente de palabras
clave SEO y del gancho. Si la transcripción falla o sale vacía (solo música),
sigue con los fotogramas y díselo al usuario.

Si no sabes de qué nicho/idioma/público es la cuenta, o cuál es el objetivo
(alcance, ventas, seguidores), pregunta brevemente una vez; si el usuario ya dio
contexto, no preguntes. Idioma por defecto: el del usuario.

### 2. Planear las versiones
```bash
python3 $S plan VIDEO --out <salida>/trabajo
```
Crea `plan.json` con 5 versiones por defecto. **Edítalo** antes de renderizar:
escribe los `hook_text` reales (≤ 8 palabras, alto contraste, sin hashtags) y
ajusta `start`/`duration` al mejor momento según lo que viste.

| id | Versión por defecto | Variable que se prueba |
|----|--------------------|------------------------|
| A | `reel_completo` 9:16 | Control |
| B | `reel_hook_texto` 9:16 + texto los primeros 3 s | Gancho visual |
| C | `reel_corto` ≤15 s | Duración |
| D | `reel_rapido` x1.15 + otro gancho | Ritmo |
| E | `feed_4x5` 1080×1350 | Formato feed |

Campos de cada versión: `format` (`reel` 1080×1920, `feed` 1080×1350,
`square` 1080×1080), `fit` (`auto`, `crop`, `blur` = fondo difuminado,
`pad` = barras negras), `start`, `duration` (null = hasta el final), `speed`
(0.5–2), `hook_text`, `objetivo`. `hook_text_seconds` controla cuánto dura el
texto. Añade, quita o cambia versiones si el video lo pide (p. ej. video de 6 s →
no tiene sentido una versión corta; usa otro gancho).

### 3. Renderizar
```bash
python3 $S render VIDEO --plan <salida>/trabajo/plan.json --out <salida>
```
Genera por versión `X_nombre.mp4` (H.264 + AAC, 30 fps, faststart) y
`X_nombre_portada.jpg`, más `render_result.json`. Para videos largos usa
`--preset veryfast` y ejecútalo en segundo plano. Revisa 1-2 portadas con Read
para confirmar que el encuadre y el texto se ven bien (texto no tapado por la
interfaz de Instagram: zona segura central, evita el 15 % inferior).

### 4. Escribir título, caption, hashtags y SEO
Lee `references/copy-seo.md` y escribe, **por cada versión**, un bloque distinto
(no copies el mismo caption: también es parte de la prueba). Guárdalo en
`<salida>/PUBLICACION.md` con este formato:

```markdown
# Plan de prueba — <tema del video>
Público: … · Objetivo: … · Cómo medir: retención a 3 s, % visto, compartidos, guardados, nuevos seguidores (comparar a las 24-72 h)

## Versión A — reel_completo (control)
Archivo: A_reel_completo.mp4 · Portada: A_reel_completo_portada.jpg · Duración: 25 s
**Título / gancho:** …
**Caption:**
…(primera línea = gancho con palabra clave; 2-4 líneas de valor; CTA)
**Hashtags (5):** #… #… #… #… #…
**Palabras clave SEO:** …, …, …
**Texto alternativo (alt text):** …
**Sugerencias:** audio/tendencia, mejor hora, CTA de comentario…
```

Al final añade una tabla resumen (versión · variable probada · gancho) y cómo
publicar: subir cada mp4 como Reel → activar "Reel de prueba" → elegir portada →
pegar caption → en Configuración avanzada pegar el alt text. Publicar las
versiones con algunas horas o un día de separación, y luego compartir con los
seguidores la ganadora.

### 5. Entregar
Responde con la tabla resumen y la ruta de la carpeta de salida (y envía los
archivos con SendUserFile si está disponible). No publiques nada en Instagram por
tu cuenta: la skill prepara, el usuario sube.

## Notas
- Instagram acepta Reels hasta 3 min; para pruebas, menos de 60-90 s suele rendir mejor. Si el video es más largo, propone cortes.
- Si el video ya es vertical, `auto` recorta; si es horizontal, usa fondo difuminado.
- No inventes datos sobre el contenido (precios, nombres, lugares) que no veas u oigas; deja `[completar]`.
