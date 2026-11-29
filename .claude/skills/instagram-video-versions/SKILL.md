---
name: instagram-video-versions
description: Convierte un video en varias versiones de prueba para Instagram (Reels de prueba / trial reels, A/B testing), cada una realmente distinta (gancho animado, subtítulos en otra posición y estilo, movimiento de cámara, color y narración reescrita con otra voz) y escribe para cada una título, caption, hashtags, palabras clave SEO, texto alternativo y portada. Úsala cuando el usuario envíe o mencione un video y pida versiones, variantes, pruebas A/B, reels de prueba, o título/hashtags/SEO para Instagram, aunque no diga "skill" ni "versiones" explícitamente (p. ej. "prepara este video para Instagram", "haz reels de este clip", "dame variantes").
---

# Versiones de video para Instagram (modo prueba)

Objetivo: a partir de UN video, entregar 5 versiones listas para subir como
**Reels de prueba** (se muestran primero a no seguidores) en las que **cada video
se vea y suene distinto**:

| Eje | Cómo cambia entre versiones |
|---|---|
| Gancho | texto distinto + animación distinta (`pop`, `typewriter`, `slide_down`, `slide_left`, `zoom_out`, `shake`, `glitch`, `bounce`, `fade`) + estilo (`yellow_box`, `white_outline`, `red_banner`, `neon`, `comic`, `dark_box`) |
| Subtítulos | se quitan los quemados del original y se ponen nuevos en **otra posición** (`top`, `upper`, `center`, `lower`, `bottom` o un número 0-1) y **otro estilo**: `karaoke`, `pop_word` (palabra a palabra), `box`, `slide`, `neon`, `build` (se acumulan) |
| Movimiento | `zoom_in`, `zoom_out`, `pulse`, `drift`, `shake`, `none` |
| Color | `none`, `warm`, `cool`, `vivid`, `dramatic`, `bw` |
| Narración | voz original o **guion reescrito con otras palabras** y voz neural distinta (edge-tts), sobre la música original separada con Demucs |
| Duración/ritmo/formato | `start`/`duration`, `speed`, `format` (`reel` 9:16, `feed` 4:5, `square`) |

No repitas la misma combinación: ninguna pareja de versiones debe compartir gancho,
estilo de subtítulos y posición a la vez. Una versión (normalmente A) conserva la
voz original como referencia.

Herramienta: `scripts/ig_versions.py` (ffmpeg con libass + Python 3).
Dependencias opcionales: `pip install openai-whisper edge-tts demucs`.
Fuentes incluidas en `assets/fonts/` (Anton, Bangers, Bebas Neue, Luckiest Guy,
Permanent Marker, Poppins; licencias OFL/Apache).

```
S=<ruta de esta skill>/scripts/ig_versions.py
T=<salida>/trabajo
```

## Flujo

### 1. Entender el video
```bash
python3 $S analyze VIDEO --out $T --frames 8
```
**Mira los fotogramas con Read**. Anota: tema, personajes, si ya trae
**subtítulos quemados** (y a qué altura), títulos o carteles en pantalla (y en qué
segundos), dónde están las caras (para no tapar con texto).

Para ver la franja de subtítulos con precisión:
`ffmpeg -ss 5 -i VIDEO -frames:v 1 -vf "crop=iw:ih*0.2:0:ih*0.78,drawgrid=w=iw:h=ih*0.1:c=red" band.jpg`
(cada línea roja = 2 % de la altura).

### 2. Transcribir (tiempos por palabra) y separar la música
```bash
python3 $S transcribe VIDEO --out $T --language es --model small \
  --prompt "nombres propios y términos del video" --separate
```
Crea `transcript.json` (palabras con tiempos), `narration_template.json` (frases
con `start`, `window` = segundos disponibles hasta la siguiente frase, `chars`) y
`music.wav` (sin voz). `--prompt` con los nombres evita errores como "Nesuko".
Si Whisper o Demucs no están instalados, instálalos; si la red bloquea la descarga
de sus modelos, dilo al usuario.

### 3. Planear (y escribir las narraciones nuevas)
```bash
python3 $S plan VIDEO --out $T
```
`plan.json` trae 5 presets distintos (A voz original + karaoke + zoom; B voz Jorge +
pop_word + pulse + vivid; C voz Dalia + box + drift + warm; D voz Alonso + neon +
zoom_out + cool + x1.1; E feed 4:5 + voz Salomé + build + shake + dramatic).
**Edítalo**:

- `burned_subs`: si el video trae subtítulos quemados abajo, `{"keep_top": 0.86}`
  (fracción que se conserva; ponla justo por encima del texto y comprueba que no
  corta pies/objetos importantes).
- `position_overrides`: ventanas (segundos del original) donde los subtítulos
  deben ir a otra posición porque hay un título en pantalla, p. ej.
  `[{"from": 10.6, "to": 14.1, "position": "bottom"}]`.
- `corrections`: arreglos de la transcripción para la versión con voz original.
- Por versión: `hook.text` (≤ 7 palabras, un ángulo distinto en cada una:
  pregunta, shock, promesa, reto, curiosidad), `hook.anim`, `hook.style`,
  `hook.position` (que no choque con los subtítulos de esa versión), `subs.style`,
  `subs.position`, `motion`, `grade`, `speed`, `duration`, `format`.
- `narration.segments[].text` de cada versión `tts`: **reescribe cada frase con
  otras palabras** (mismo contenido, sin inventar hechos; tono distinto por versión:
  segunda persona, misterio, datos rápidos, emocional…). Cada texto debe caber en
  su `window`: unos **11-13 caracteres por segundo** (`window × 12`). Un segmento
  con `text: ""` se omite y su tiempo pasa al segmento anterior (útil para unir
  frases cortas). Termina con una llamada a comentar distinta por versión.
- Voces en `_ayuda.voces_es` (MX, US, CO, AR, ES; masculinas y femeninas).

### 4. Generar las voces
```bash
python3 $S narrate VIDEO --plan $T/plan.json --out $T
```
Por cada versión `tts`: sintetiza cada frase, la coloca al inicio de su escena
(acelera hasta x1.35 si no cabe y avisa), la mezcla con `music.wav` y guarda
`narr_X.wav` + `words_X.json` (tiempos por palabra para los subtítulos). Si hay
**AVISOS**, acorta esas frases y repite (`--only X`).

### 5. Renderizar y revisar
```bash
python3 $S render VIDEO --plan $T/plan.json --out <salida> --preset veryfast
python3 $S sheet <salida>
```
Renderiza en segundo plano (tarda ~1 min por versión de 1 min). `sheet` crea
`sheet_X.jpg` (4 fotogramas por versión): **míralos con Read** y comprueba que el
gancho se lee, que los subtítulos no tapan caras ni carteles, y que no quedan
restos de los subtítulos originales. Corrige el plan y vuelve a renderizar solo lo
necesario con `--only BD`.

### 6. Título, caption, hashtags y SEO
Lee `references/copy-seo.md` y escribe en `<salida>/PUBLICACION.md` un bloque por
versión (caption, gancho y CTA distintos en cada una):

```markdown
## Versión B — voz_jorge_pop
Archivo: B_….mp4 · Portada: B_…_portada.jpg · Duración: 73 s
Qué la hace distinta: voz Jorge (guion reescrito) · gancho typewriter · subtítulos palabra a palabra arriba · pulse · vivid
**Título / gancho:** …
**Caption:** …
**Hashtags (5):** …
**Palabras clave SEO:** …
**Texto alternativo (alt text):** …
**Sugerencias:** …
```
Al final: tabla resumen (versión · voz · gancho · subtítulos · movimiento/color ·
duración), cómo publicar (Reel → "Reel de prueba" → portada → caption → alt text
en Configuración avanzada) y cómo elegir la ganadora (retención 3 s, % visto,
compartidos, guardados, seguidores, a las 24-72 h).

### 7. Entregar
Envía `PUBLICACION.md` y los mp4 con SendUserFile si está disponible, y responde con la tabla resumen y la carpeta.
No publiques nada en Instagram: la skill prepara, el usuario sube. No subas los mp4
a git (pesan); el `.gitignore` del repo ya los excluye.

## Notas
- `mirror: true` invierte la imagen: no lo uses si el video tiene texto, logos o carteles.
- Voz sintética: menciónalo al usuario; algunas cuentas prefieren grabar su propia voz con el guion reescrito (está en `plan.json`).
- No inventes datos (precios, nombres, lugares) que no estén en el video; deja `[completar]`.
- Instagram acepta Reels de hasta 3 min; para pruebas rinden mejor los de menos de 60-90 s.
