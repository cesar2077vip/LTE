#!/usr/bin/env python3
"""Herramienta de la skill instagram-video-versions.

Subcomandos (en este orden):
  analyze    VIDEO --out TRABAJO [--frames N]
             Metadatos + fotogramas + audio extraido (audio_16k.wav y audio_44k.wav).
  transcribe VIDEO --out TRABAJO [--model base] [--language es] [--prompt "nombres..."] [--separate]
             Whisper con tiempos por palabra -> transcript.json y narration_template.json.
             --separate: separa voz y musica con Demucs -> music.wav (para narraciones nuevas).
  plan       VIDEO --out TRABAJO
             plan.json con 5 versiones DISTINTAS (gancho, animacion, subtitulos, movimiento,
             color, voz). Claude lo edita antes de renderizar.
  narrate    VIDEO --plan plan.json --out TRABAJO
             Para cada version con narration.mode=tts: voz neural (edge-tts) por segmento,
             ajustada a la ventana de tiempo de cada escena, mezclada con music.wav.
  render     VIDEO --plan plan.json --out SALIDA [--preset veryfast]
             mp4 por version (+ portada .jpg) con subtitulos animados (libass).
  sheet      SALIDA
             Hoja de contacto (4 fotogramas por version) para revisar el resultado.

Necesita ffmpeg con libass. Opcional: openai-whisper, demucs, edge-tts.
"""
import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS_DIR = os.path.join(SKILL_DIR, "assets", "fonts")

FORMATS = {
    "reel": (1080, 1920),    # 9:16 Reels / Reels de prueba / Stories
    "feed": (1080, 1350),    # 4:5 feed
    "square": (1080, 1080),  # 1:1
}
# altura (fraccion) del centro del texto. Evita el 18 % inferior: lo tapa la interfaz de Instagram.
POSITIONS = {"top": 0.16, "upper": 0.30, "center": 0.50, "lower": 0.66, "bottom": 0.77}

# ---------- estilos de subtitulos ----------
SUB_STYLES = {
    # palabra activa resaltada dentro de un bloque de 3
    "karaoke":  dict(font="Anton", size=0.072, color="FFFFFF", highlight="FFD400", outline="000000",
                     bord=6, shadow=2, upper=True, words=3, mode="karaoke"),
    # una palabra a la vez, grande, con rebote
    "pop_word": dict(font="Bangers", size=0.105, color="FFFFFF", highlight="FFD400", outline="000000",
                     bord=7, shadow=4, upper=True, words=1, mode="pop"),
    # frase en caja semitransparente
    "box":      dict(font="Poppins ExtraBold", size=0.057, color="FFFFFF", highlight="FFFFFF", outline="000000",
                     bord=18, shadow=0, upper=False, words=4, mode="box", box_alpha=0x55),
    # bloque de 2 que entra deslizando, palabra activa en rojo
    "slide":    dict(font="Luckiest Guy", size=0.066, color="FFFFFF", highlight="FF3B3B", outline="000000",
                     bord=6, shadow=3, upper=True, words=2, mode="slide"),
    # brillo neon
    "neon":     dict(font="Bebas Neue", size=0.092, color="FFFFFF", highlight="FFFFFF", outline="00E5FF",
                     bord=3, shadow=0, upper=True, words=3, mode="neon"),
    # las palabras van apareciendo y se acumulan
    "build":    dict(font="Permanent Marker", size=0.062, color="FFFFFF", highlight="7CFF4F", outline="000000",
                     bord=6, shadow=3, upper=False, words=4, mode="build"),
}

# ---------- estilos y animaciones del gancho ----------
HOOK_STYLES = {
    "yellow_box":    dict(font="Anton", size=0.070, color="000000", outline="FFD400", bord=22, shadow=0, box=True),
    "white_outline": dict(font="Luckiest Guy", size=0.072, color="FFFFFF", outline="000000", bord=8, shadow=5, box=False),
    "red_banner":    dict(font="Bebas Neue", size=0.095, color="FFFFFF", outline="E50914", bord=24, shadow=0, box=True),
    "neon":          dict(font="Bangers", size=0.085, color="FFFFFF", outline="00E5FF", bord=4, shadow=0, box=False, glow=True),
    "comic":         dict(font="Bangers", size=0.088, color="FFD400", outline="000000", bord=8, shadow=7, box=False),
    "dark_box":      dict(font="Poppins ExtraBold", size=0.058, color="FFFFFF", outline="000000", bord=20, shadow=0,
                          box=True, box_alpha=0x50),
}
HOOK_ANIMS = ["pop", "slide_down", "slide_left", "zoom_out", "shake", "typewriter", "glitch", "bounce", "fade"]
MOTIONS = ["none", "zoom_in", "zoom_out", "pulse", "drift", "shake"]
GRADES = {
    "none": "",
    "warm": "colorbalance=rs=0.07:gs=0.02:bs=-0.07,eq=saturation=1.12",
    "cool": "colorbalance=rs=-0.05:gs=0.0:bs=0.08,eq=saturation=1.05:contrast=1.04",
    "vivid": "eq=saturation=1.35:contrast=1.07",
    "dramatic": "eq=contrast=1.18:saturation=0.92:brightness=-0.03,vignette=PI/5",
    "bw": "hue=s=0,eq=contrast=1.1",
}


# ======================================================================
# utilidades
# ======================================================================
def need(tool):
    if not shutil.which(tool):
        sys.exit(f"ERROR: no se encontro '{tool}'. Instala ffmpeg (incluye ffprobe).")


def run(cmd, quiet=False):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-4000:])
        sys.exit(f"ERROR ejecutando: {' '.join(str(c) for c in cmd[:8])} ...")
    return r.stdout


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def save_json(p, data):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def probe(video):
    out = run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", video])
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        sys.exit("ERROR: el archivo no tiene pista de video.")
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = abs(int(float(sd["rotation"])))
    rot = rot or abs(int(v.get("tags", {}).get("rotate", 0) or 0))
    if rot in (90, 270):
        w, h = h, w
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    dur = float(data["format"].get("duration") or v.get("duration") or 0)
    return {
        "file": os.path.abspath(video), "width": w, "height": h, "aspect": round(w / h, 4),
        "orientation": "vertical" if h > w else ("horizontal" if w > h else "cuadrado"),
        "fps": round(fps, 3), "duration": round(dur, 3), "has_audio": a is not None,
        "video_codec": v.get("codec_name"), "size_mb": round(int(data["format"].get("size", 0)) / 1e6, 2),
    }


def ass_color(hexrgb, alpha=0):
    h = hexrgb.lstrip("#").upper()
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}"


def ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_text(t):
    return t.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def ff_path(p):
    """Ruta escapada para usar dentro de un filtro de ffmpeg."""
    return os.path.abspath(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


# ======================================================================
# analyze
# ======================================================================
def cmd_analyze(a):
    need("ffprobe"); need("ffmpeg")
    info = probe(a.video)
    fdir = os.path.join(a.out, "frames")
    os.makedirs(fdir, exist_ok=True)
    n = max(1, a.frames)
    frames = []
    for i in range(n):
        t = info["duration"] * (i + 0.5) / n
        p = os.path.join(fdir, f"frame_{i+1:02d}_{t:06.2f}s.jpg")
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", a.video,
             "-frames:v", "1", "-vf", "scale=540:-2", "-q:v", "4", p])
        frames.append({"t": round(t, 2), "path": os.path.abspath(p)})
    info["frames"] = frames
    if info["has_audio"]:
        wav = os.path.join(a.out, "audio_16k.wav")
        run(["ffmpeg", "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "1", "-ar", "16000", wav])
        wav44 = os.path.join(a.out, "audio_44k.wav")
        run(["ffmpeg", "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "2", "-ar", "44100", wav44])
        info["audio_wav"] = os.path.abspath(wav)
        info["audio_wav_44k"] = os.path.abspath(wav44)
    save_json(os.path.join(a.out, "analysis.json"), info)
    print(json.dumps(info, ensure_ascii=False, indent=2))


# ======================================================================
# transcribe
# ======================================================================
def sentences_from_words(words, total):
    sents, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        end_punct = re.search(r"[.!?…]$", w["word"].strip())
        gap = (nxt["start"] - w["end"]) if nxt else 0
        if nxt is None or end_punct or gap > 0.7:
            sents.append(cur); cur = []
    out = []
    for i, s in enumerate(sents):
        start = s[0]["start"]
        window_end = sents[i + 1][0]["start"] if i + 1 < len(sents) else total
        text = " ".join(w["word"].strip() for w in s)
        out.append({"i": i, "start": round(start, 2), "end": round(s[-1]["end"], 2),
                    "window_end": round(window_end, 2), "window": round(window_end - start, 2),
                    "chars": len(text), "original": text, "text": ""})
    return out


def cmd_transcribe(a):
    need("ffmpeg")
    info = probe(a.video)
    os.makedirs(a.out, exist_ok=True)
    wav = os.path.join(a.out, "audio_16k.wav")
    wav44 = os.path.join(a.out, "audio_44k.wav")
    if not os.path.isfile(wav):
        run(["ffmpeg", "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "1", "-ar", "16000", wav])
    if not os.path.isfile(wav44):
        run(["ffmpeg", "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "2", "-ar", "44100", wav44])
    try:
        import whisper  # noqa
    except ImportError:
        sys.exit("ERROR: falta Whisper. Instala con: pip install openai-whisper")
    log(f"-> Transcribiendo con Whisper ({a.model})...")
    model = whisper.load_model(a.model)
    res = model.transcribe(wav, word_timestamps=True, language=a.language, fp16=False,
                           initial_prompt=a.prompt or None)
    words = []
    segs = []
    for s in res["segments"]:
        sw = [{"word": w["word"].strip(), "start": round(w["start"], 3), "end": round(w["end"], 3)}
              for w in s.get("words", []) if w["word"].strip()]
        words += sw
        segs.append({"start": round(s["start"], 2), "end": round(s["end"], 2), "text": s["text"].strip()})
    save_json(os.path.join(a.out, "transcript.json"),
              {"language": res.get("language"), "text": res["text"].strip(), "segments": segs, "words": words})
    tmpl = sentences_from_words(words, info["duration"])
    save_json(os.path.join(a.out, "narration_template.json"), tmpl)
    log(f"   {len(words)} palabras, {len(tmpl)} frases -> transcript.json, narration_template.json")
    if a.separate:
        separate_music(wav44, a.out)
    print(json.dumps({"language": res.get("language"), "sentences": tmpl}, ensure_ascii=False, indent=2))


def separate_music(wav44, out):
    log("-> Separando voz y musica con Demucs...")
    sep_dir = os.path.join(out, "sep")
    r = subprocess.run([sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs",
                        "-o", sep_dir, wav44], capture_output=True, text=True)
    stem = os.path.join(sep_dir, "htdemucs", os.path.splitext(os.path.basename(wav44))[0], "no_vocals.wav")
    if r.returncode != 0 or not os.path.isfile(stem):
        log(r.stderr[-1500:])
        log("AVISO: Demucs fallo (pip install demucs). Las narraciones nuevas iran sin musica de fondo.")
        return None
    dst = os.path.join(out, "music.wav")
    shutil.copy(stem, dst)
    log(f"   musica -> {dst}")
    return dst


# ======================================================================
# plan
# ======================================================================
PRESETS = [
    dict(id="A", name="karaoke_zoom", format="reel", motion="zoom_in", grade="none",
         hook=dict(text="GANCHO A", anim="pop", style="yellow_box", position="top", seconds=3),
         subs=dict(style="karaoke", position="lower"),
         narration=dict(mode="original"),
         objetivo="Voz original + subtitulos karaoke abajo + zoom lento"),
    dict(id="B", name="pop_centro_vivo", format="reel", motion="pulse", grade="vivid",
         hook=dict(text="GANCHO B", anim="typewriter", style="white_outline", position="upper", seconds=3),
         subs=dict(style="pop_word", position="center"),
         narration=dict(mode="tts", voice="es-MX-JorgeNeural", rate="+5%", segments=[]),
         objetivo="Narracion reescrita (voz masculina) + palabra a palabra al centro"),
    dict(id="C", name="corto_caja_calido", format="reel", motion="drift", grade="warm",
         start=0, duration=None,
         hook=dict(text="GANCHO C", anim="slide_down", style="red_banner", position="center", seconds=2.5),
         subs=dict(style="box", position="upper"),
         narration=dict(mode="tts", voice="es-MX-DaliaNeural", rate="+0%", segments=[]),
         objetivo="Narracion reescrita (voz femenina) + caja arriba + tono calido"),
    dict(id="D", name="neon_rapido_frio", format="reel", motion="zoom_out", grade="cool", speed=1.1,
         hook=dict(text="GANCHO D", anim="glitch", style="neon", position="center", seconds=3),
         subs=dict(style="neon", position="bottom"),
         narration=dict(mode="tts", voice="es-US-AlonsoNeural", rate="+0%", segments=[]),
         objetivo="Narracion reescrita (otra voz) + neon + x1.1 + tono frio"),
    dict(id="E", name="feed_build_dramatico", format="feed", motion="shake", grade="dramatic",
         hook=dict(text="GANCHO E", anim="zoom_out", style="comic", position="top", seconds=3),
         subs=dict(style="build", position="lower"),
         narration=dict(mode="tts", voice="es-CO-SalomeNeural", rate="+0%", segments=[]),
         objetivo="Feed 4:5 + narracion reescrita + palabras que se acumulan"),
]


def cmd_plan(a):
    need("ffprobe")
    info = probe(a.video)
    os.makedirs(a.out, exist_ok=True)
    tmpl_p = os.path.join(a.out, "narration_template.json")
    tmpl = load_json(tmpl_p) if os.path.isfile(tmpl_p) else []
    versions = []
    for p in PRESETS:
        v = json.loads(json.dumps(p))
        v.setdefault("fit", "auto"); v.setdefault("start", 0); v.setdefault("duration", None)
        v.setdefault("speed", 1.0); v.setdefault("mirror", False)
        if v["narration"]["mode"] == "tts":
            v["narration"]["segments"] = [{"start": s["start"], "window": s["window"], "original": s["original"],
                                           "text": ""} for s in tmpl]
        versions.append(v)
    if not info["has_audio"]:
        for v in versions:
            v["narration"] = {"mode": "original"}
    plan = {
        "_ayuda": {
            "positions": list(POSITIONS), "sub_styles": list(SUB_STYLES), "hook_styles": list(HOOK_STYLES),
            "hook_anims": HOOK_ANIMS, "motions": MOTIONS, "grades": list(GRADES),
            "voces_es": ["es-MX-JorgeNeural", "es-MX-DaliaNeural", "es-US-AlonsoNeural", "es-US-PalomaNeural",
                         "es-CO-GonzaloNeural", "es-CO-SalomeNeural", "es-AR-TomasNeural", "es-AR-ElenaNeural",
                         "es-ES-AlvaroNeural", "es-ES-ElviraNeural"],
        },
        "burned_subs": None,      # ej. {"keep_top": 0.86} recorta subtitulos quemados abajo
        "corrections": {},        # ej. {"Nesuko": "Nezuko"} para subtitulos con voz original
        "position_overrides": [], # ej. [{"from": 10, "to": 14, "position": "bottom"}] (tiempo del original)
        "music_volume": 0.9,
        "voice_volume": 1.0,
        "versions": versions,
    }
    p = os.path.join(a.out, "plan.json")
    save_json(p, plan)
    print(p)


# ======================================================================
# narrate (edge-tts)
# ======================================================================
async def _tts(text, voice, rate, pitch, mp3_path):
    import edge_tts
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or None
    com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary", proxy=proxy)
    words = []
    with open(mp3_path, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append({"word": ch["text"], "start": ch["offset"] / 1e7,
                              "end": (ch["offset"] + ch["duration"]) / 1e7})
    return words


def _norm(t):
    return re.sub(r"[^\w]", "", t.lower())


def restore_punct(words, text):
    """edge-tts devuelve palabras sin signos; recupera los del guion (¿? ¡! , .)."""
    toks = text.split()
    j = 0
    out = []
    for w in words:
        nw = _norm(w["word"])
        for k in range(j, min(j + 4, len(toks))):
            if _norm(toks[k]) == nw:
                w = dict(w, word=toks[k]); j = k + 1
                break
        out.append(w)
    return out


def audio_duration(p):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).strip())


def atempo_chain(speed):
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5"); s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def cmd_narrate(a):
    need("ffmpeg")
    try:
        import edge_tts  # noqa
    except ImportError:
        sys.exit("ERROR: falta edge-tts. Instala con: pip install edge-tts")
    info = probe(a.video)
    plan = load_json(a.plan)
    os.makedirs(a.out, exist_ok=True)
    music = os.path.join(a.out, "music.wav")
    if not os.path.isfile(music):
        wav44 = os.path.join(a.out, "audio_44k.wav")
        if not os.path.isfile(wav44):
            run(["ffmpeg", "-y", "-v", "error", "-i", a.video, "-vn", "-ac", "2", "-ar", "44100", wav44])
        music = separate_music(wav44, a.out)
    sr = 44100
    total = info["duration"]
    report = {}
    for v in plan["versions"]:
        n = v.get("narration") or {}
        if n.get("mode") != "tts" or (a.only and v["id"] not in a.only):
            continue
        segs = [s for s in n.get("segments", []) if (s.get("text") or "").strip()]
        if not segs:
            sys.exit(f"ERROR: la version {v['id']} tiene narration.mode=tts pero ningun segmento con 'text'.")
        voice = n.get("voice", "es-MX-JorgeNeural")
        tdir = os.path.join(a.out, f"tts_{v['id']}")
        os.makedirs(tdir, exist_ok=True)
        buf = bytearray(int(total * sr) * 2)
        all_words, warns = [], []
        segs = sorted(segs, key=lambda s: s["start"])
        for i, s in enumerate(segs):
            start = float(s["start"])
            win_end = float(segs[i + 1]["start"]) if i + 1 < len(segs) else total
            window = max(0.3, win_end - start - 0.08)
            mp3 = os.path.join(tdir, f"seg_{i:02d}.mp3")
            words = asyncio.run(_tts(s["text"].strip(), voice, n.get("rate", "+0%"), n.get("pitch", "+0Hz"), mp3))
            words = restore_punct(words, s["text"])
            d = audio_duration(mp3)
            factor = 1.0
            if d > window:
                factor = d / window
                if factor > 1.35:
                    warns.append(f"segmento {i} ({start:.1f}s): el texto dura {d:.1f}s y la escena {window:.1f}s; "
                                 f"se acelera x1.35 y se corta. Acorta el texto.")
                    factor = 1.35
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", mp3, "-af",
                                  (atempo_chain(factor) + "," if factor != 1 else "") + "aresample=44100",
                                  "-ac", "1", "-f", "s16le", "-"], capture_output=True).stdout
            max_bytes = int(window * sr) * 2 if factor >= 1.35 else len(raw)
            raw = raw[:max_bytes]
            off = int(start * sr) * 2
            end = min(len(buf), off + len(raw))
            buf[off:end] = raw[:end - off]
            for w in words:
                ws, we = start + w["start"] / factor, start + w["end"] / factor
                if ws < start + window + 0.05:
                    all_words.append({"word": w["word"], "start": round(ws, 3), "end": round(min(we, win_end), 3)})
        voice_raw = os.path.join(tdir, "voice.raw")
        with open(voice_raw, "wb") as f:
            f.write(buf)
        out_wav = os.path.join(a.out, f"narr_{v['id']}.wav")
        mv, vv = float(plan.get("music_volume", 0.9)), float(plan.get("voice_volume", 1.0))
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", voice_raw]
        if music and os.path.isfile(music):
            cmd += ["-i", music, "-filter_complex",
                    f"[0:a]volume={vv},aformat=channel_layouts=stereo[v];[1:a]volume={mv}[m];"
                    f"[m][v]amix=inputs=2:duration=first:normalize=0[out]", "-map", "[out]"]
        else:
            cmd += ["-ac", "2"]
        cmd += ["-ar", str(sr), "-t", f"{total:.3f}", out_wav]
        run(cmd)
        save_json(os.path.join(a.out, f"words_{v['id']}.json"), all_words)
        report[v["id"]] = {"voice": voice, "audio": os.path.abspath(out_wav), "words": len(all_words),
                           "warnings": warns}
        log(f"-> Narracion {v['id']} ({voice}): {len(segs)} segmentos" + (f", {len(warns)} avisos" if warns else ""))
        for w in warns:
            log("   AVISO " + w)
    print(json.dumps(report, ensure_ascii=False, indent=2))


# ======================================================================
# ASS (gancho + subtitulos)
# ======================================================================
def style_line(name, font, size_px, color, outline, bord, shadow, box=False, box_alpha=0, back="000000"):
    border_style = 3 if box else 1
    oc = ass_color(outline, box_alpha if box else 0)
    return (f"Style: {name},{font},{size_px},{ass_color(color)},{ass_color(color)},{oc},"
            f"{ass_color(back, 0x80)},0,0,0,0,100,100,0,0,{border_style},{bord},{shadow},5,60,60,0,1")


def pos_y(position, H):
    if isinstance(position, (int, float)):
        return int(H * float(position))
    return int(H * POSITIONS.get(position, POSITIONS["lower"]))


def hook_events(hook, W, H, static=False):
    text = (hook.get("text") or "").strip()
    if not text:
        return []
    st = HOOK_STYLES.get(hook.get("style", "yellow_box"), HOOK_STYLES["yellow_box"])
    if hook.get("uppercase", True):
        text = text.upper()
    x, y = W // 2, pos_y(hook.get("position", "top"), H)
    secs = float(hook.get("seconds", 3))
    anim = "none" if static else hook.get("anim", "pop")
    t0, t1 = 0.0, (1e5 if static else secs)
    T = ass_text(text)
    base = f"\\an5\\pos({x},{y})"
    fade_out = "" if static else "\\fad(0,220)"
    ev = []
    if anim == "pop":
        ev.append((2, f"{{{base}\\fscx0\\fscy0\\t(0,170,\\fscx118\\fscy118)\\t(170,290,\\fscx100\\fscy100){fade_out}}}{T}"))
    elif anim == "slide_down":
        ev.append((2, f"{{\\an5\\move({x},{-int(H*0.08)},{x},{y},0,360){fade_out}}}{T}"))
    elif anim == "slide_left":
        ev.append((2, f"{{\\an5\\move({int(W*1.6)},{y},{x},{y},0,320){fade_out}}}{T}"))
    elif anim == "zoom_out":
        ev.append((2, f"{{{base}\\fscx260\\fscy260\\alpha&HFF&\\t(0,330,\\fscx100\\fscy100\\alpha&H00&){fade_out}}}{T}"))
    elif anim == "shake":
        sh = "".join(f"\\t({i*55},{(i+1)*55},\\frz{(6 - i) * (1 if i % 2 == 0 else -1)})" for i in range(6))
        ev.append((2, f"{{{base}{sh}\\t(330,360,\\frz0){fade_out}}}{T}"))
    elif anim == "bounce":
        ev.append((2, f"{{\\an5\\move({x},{y - int(H*0.06)},{x},{y},0,220)\\t(220,300,\\fscx112\\fscy88)"
                      f"\\t(300,400,\\fscx100\\fscy100){fade_out}}}{T}"))
    elif anim == "typewriter":
        step = max(25, min(70, int(1200 / max(1, len(text)))))
        chars = "".join(
            (f"{{\\alpha&HFF&\\t({i*step},{i*step+1},\\alpha&H00&)}}" + ass_text(c)) if c != " " else " "
            for i, c in enumerate(text))
        ev.append((2, f"{{{base}{fade_out}}}{chars}"))
    elif anim == "glitch":
        off = int(W * 0.008)
        flick = "".join(f"\\t({i*80},{i*80+40},\\alpha&HFF&)\\t({i*80+40},{i*80+80},\\alpha&H30&)" for i in range(6))
        ev.append((1, f"{{\\an5\\pos({x-off},{y})\\1c&H0000FF&\\3c&H0000FF&\\alpha&H30&{flick}\\t(480,481,\\alpha&HFF&)}}{T}"))
        ev.append((1, f"{{\\an5\\pos({x+off},{y})\\1c&HFFFF00&\\3c&HFFFF00&\\alpha&H30&{flick}\\t(480,481,\\alpha&HFF&)}}{T}"))
        ev.append((2, f"{{{base}\\t(0,60,\\frz2)\\t(60,120,\\frz-2)\\t(120,160,\\frz0){fade_out}}}{T}"))
    elif anim == "fade":
        ev.append((2, f"{{{base}\\fad(300,220)}}{T}"))
    else:
        ev.append((2, f"{{{base}}}{T}"))
    if st.get("glow"):
        ev.insert(0, (0, f"{{{base}\\blur10\\bord{st['bord']*3}\\alpha&H40&{fade_out}}}{T}"))
    return [(layer, t0, t1, "Hook", txt) for layer, txt in ev]


def chunk_words(words, n):
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        brk = re.search(r"[.!?…,;:]$", w["word"]) is not None
        if nxt is None or len(cur) >= n or brk or (nxt["start"] - w["end"] > 0.45):
            chunks.append(cur); cur = []
    return chunks


def sub_events(words, subs, W, H, overrides):
    st = dict(SUB_STYLES.get(subs.get("style", "karaoke"), SUB_STYLES["karaoke"]))
    st.update({k: v for k, v in subs.items() if k in ("color", "highlight", "outline", "words", "upper")})
    n = int(subs.get("words_per_chunk", st["words"]))
    hl = ass_color(st["highlight"])
    ev = []
    chunks = chunk_words(words, n)

    def fmt(w):
        t = w["word"].upper() if st["upper"] else w["word"]
        return ass_text(t)

    for ci, ch in enumerate(chunks):
        c_start = ch[0]["start"]
        nxt_start = chunks[ci + 1][0]["start"] if ci + 1 < len(chunks) else ch[-1]["end"] + 0.8
        c_end = min(nxt_start, ch[-1]["end"] + 0.7)
        if c_end - c_start < 0.15:
            c_end = c_start + 0.15
        position = subs.get("position", "lower")
        for o in overrides:
            if o["from"] <= c_start < o["to"]:
                position = o["position"]
        x, y = W // 2, pos_y(position, H)
        base = f"\\an5\\pos({x},{y})"
        mode = st["mode"]
        if mode in ("karaoke", "slide", "build"):
            for wi, w in enumerate(ch):
                ws = c_start if wi == 0 else w["start"]
                we = ch[wi + 1]["start"] if wi + 1 < len(ch) else c_end
                if we <= ws:
                    continue
                parts = []
                for k, ww in enumerate(ch):
                    if mode == "build" and k > wi:
                        break
                    if k == wi:
                        parts.append(f"{{\\c{hl}\\fscx110\\fscy110}}{fmt(ww)}{{\\r}}")
                    else:
                        parts.append(fmt(ww))
                if mode == "slide" and wi == 0:
                    tag = f"\\an5\\move({x},{y + int(H*0.03)},{x},{y},0,140)\\alpha&HFF&\\t(0,140,\\alpha&H00&)"
                elif mode == "karaoke" and wi == 0:
                    tag = base + "\\fscx85\\fscy85\\t(0,110,\\fscx100\\fscy100)"
                else:
                    tag = base
                ev.append((3, ws, we, "Sub", f"{{{tag}}}" + " ".join(parts)))
        elif mode == "pop":
            for wi, w in enumerate(ch):
                ws = w["start"] if wi else c_start
                we = ch[wi + 1]["start"] if wi + 1 < len(ch) else c_end
                color = f"\\c{hl}" if (len(w["word"]) >= 7 or ci % 3 == 2) else ""
                ev.append((3, ws, max(we, ws + 0.12), "Sub",
                           f"{{{base}{color}\\fscx45\\fscy45\\t(0,90,\\fscx115\\fscy115)\\t(90,170,\\fscx100\\fscy100)}}"
                           + fmt(w)))
        elif mode == "box":
            ev.append((3, c_start, c_end, "Sub", f"{{{base}\\fad(90,60)}}" + " ".join(fmt(w) for w in ch)))
        elif mode == "neon":
            txt = " ".join(fmt(w) for w in ch)
            ev.append((2, c_start, c_end, "Sub", f"{{{base}\\blur9\\bord10\\alpha&H50&\\fad(100,80)}}{txt}"))
            ev.append((3, c_start, c_end, "Sub", f"{{{base}\\fad(100,80)}}{txt}"))
    return ev, st


def write_ass(path, W, H, hook, subs, words, overrides, static_hook=False):
    hs = HOOK_STYLES.get((hook or {}).get("style", "yellow_box"), HOOK_STYLES["yellow_box"])
    lines = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
             "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
             "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
             "Alignment, MarginL, MarginR, MarginV, Encoding"]
    ref = W * 16 / 9  # mismo tamano de letra en 9:16, 4:5 y 1:1
    lines.append(style_line("Hook", hs["font"], int(ref * hs["size"]),
                            hs["color"], hs["outline"], hs["bord"], hs["shadow"], hs.get("box", False),
                            hs.get("box_alpha", 0)))
    events = []
    if hook:
        events += hook_events(hook, W, H, static=static_hook)
    if subs and words and not static_hook:
        sev, st = sub_events(words, subs, W, H, overrides)
        size = int(subs.get("size", st["size"]) * ref)
        lines.append(style_line("Sub", subs.get("font", st["font"]), size, st["color"], st["outline"], st["bord"],
                                st["shadow"], st["mode"] == "box", st.get("box_alpha", 0)))
        events += sev
    else:
        lines.append(style_line("Sub", "DejaVu Sans", 40, "FFFFFF", "000000", 3, 0))
    lines += ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for layer, s, e, style, txt in sorted(events, key=lambda z: (z[1], z[0])):
        lines.append(f"Dialogue: {layer},{ass_time(s)},{ass_time(e)},{style},,0,0,0,,{txt}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ======================================================================
# render
# ======================================================================
def motion_filter(motion, W, H, D):
    D = max(D, 0.5)
    if motion == "zoom_in":
        return f"scale=w='trunc({W}*(1+0.14*t/{D:.3f})/2)*2':h=-2:eval=frame,crop={W}:{H}"
    if motion == "zoom_out":
        return f"scale=w='trunc({W}*(1.14-0.14*t/{D:.3f})/2)*2':h=-2:eval=frame,crop={W}:{H}"
    if motion == "pulse":
        return f"scale=w='trunc({W}*(1.02+0.035*pow(sin(t*PI*0.8),2))/2)*2':h=-2:eval=frame,crop={W}:{H}"
    if motion == "drift":
        return (f"scale={int(W*1.12)//2*2}:-2,crop={W}:{H}:x='(iw-ow)/2*(1+0.85*sin(t*0.45))':"
                f"y='(ih-oh)/2*(1+0.5*cos(t*0.33))'")
    if motion == "shake":
        return (f"scale={int(W*1.06)//2*2}:-2,crop={W}:{H}:"
                f"x='(iw-ow)/2+if(lt(t,0.7),(iw-ow)/2*0.9*sin(t*70),(iw-ow)/2*0.25*sin(t*1.3))':"
                f"y='(ih-oh)/2+if(lt(t,0.7),(ih-oh)/2*0.9*cos(t*83),0)'")
    return ""


def build_video_filter(v, info, plan, W, H, D, ass_path):
    chain = []
    bs = plan.get("burned_subs") or {}
    src_aspect = info["aspect"]
    if bs.get("keep_top"):
        kt = float(bs["keep_top"])
        chain.append(f"crop=iw:trunc(ih*{kt}/2)*2:0:0")
        src_aspect = info["width"] / (info["height"] * kt)
    if v.get("mirror"):
        chain.append("hflip")
    speed = float(v.get("speed") or 1.0)
    if speed != 1:
        chain.append(f"setpts=PTS/{speed}")
    pre = ",".join(chain)
    pre = (pre + ",") if pre else ""
    fit = v.get("fit", "auto")
    if fit == "auto":
        fit = "crop" if abs(src_aspect - W / H) / (W / H) < 0.2 else "blur"
    if fit == "crop":
        g = f"[0:v]{pre}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v0]"
    elif fit == "pad":
        g = (f"[0:v]{pre}scale={W}:{H}:force_original_aspect_ratio=decrease,"
             f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v0]")
    else:
        g = (f"[0:v]{pre}split[a][b];"
             f"[a]scale={W//8}:{H//8}:force_original_aspect_ratio=increase,crop={W//8}:{H//8},boxblur=6:2,"
             f"eq=brightness=-0.08,scale={W}:{H}:flags=bilinear[bg];"
             f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]")
    post = [f for f in (motion_filter(v.get("motion", "none"), W, H, D), GRADES.get(v.get("grade", "none"), ""))
            if f]
    if ass_path:
        post.append(f"ass=filename='{ff_path(ass_path)}':fontsdir='{ff_path(FONTS_DIR)}'")
    post += ["fps=30", "format=yuv420p"]
    g += ";[v0]" + ",".join(post) + "[vout]"
    return g, fit


def normalize_version(v):
    """Compatibilidad con planes antiguos (hook_text) y valores por defecto."""
    v = dict(v)
    if "hook" not in v and v.get("hook_text"):
        v["hook"] = {"text": v["hook_text"], "anim": "fade", "style": "dark_box", "position": "top", "seconds": 3}
    v.setdefault("hook", None)
    v.setdefault("subs", None)
    v.setdefault("narration", {"mode": "original"})
    v.setdefault("format", "reel")
    v.setdefault("motion", "none")
    v.setdefault("grade", "none")
    return v


def version_words(v, plan, work):
    src = None
    if (v.get("narration") or {}).get("mode") == "tts":
        p = os.path.join(work, f"words_{v['id']}.json")
        if not os.path.isfile(p):
            sys.exit(f"ERROR: falta {p}. Ejecuta primero 'narrate'.")
        src = load_json(p)
    else:
        p = os.path.join(work, "transcript.json")
        if os.path.isfile(p):
            src = load_json(p)["words"]
            corr = plan.get("corrections") or {}
            if corr:
                src = [dict(w, word=_apply_corr(w["word"], corr)) for w in src]
    return src


def _apply_corr(word, corr):
    for k, val in corr.items():
        word = re.sub(re.escape(k), val, word, flags=re.IGNORECASE)
    return word


def to_version_timeline(words, start, dur, speed):
    out = []
    for w in words or []:
        if w["end"] <= start or w["start"] >= start + dur:
            continue
        out.append({"word": w["word"], "start": max(0.0, (w["start"] - start) / speed),
                    "end": (min(w["end"], start + dur) - start) / speed})
    return out


def cmd_render(a):
    need("ffmpeg"); need("ffprobe")
    info = probe(a.video)
    plan = load_json(a.plan)
    work = a.work or os.path.dirname(os.path.abspath(a.plan))
    os.makedirs(a.out, exist_ok=True)
    tmp = os.path.join(a.out, ".tmp"); os.makedirs(tmp, exist_ok=True)
    results = []
    for v in plan["versions"]:
        if a.only and v["id"] not in a.only:
            continue
        v = normalize_version(v)
        fmt = v["format"]
        if fmt not in FORMATS:
            sys.exit(f"ERROR: formato '{fmt}' no valido. Usa: {', '.join(FORMATS)}")
        W, H = FORMATS[fmt]
        speed = float(v.get("speed") or 1.0)
        start = float(v.get("start") or 0)
        if start >= info["duration"]:
            start = 0.0
        dur = float(v["duration"]) if v.get("duration") else info["duration"] - start
        dur = min(dur, info["duration"] - start)
        D = dur / speed
        words = to_version_timeline(version_words(v, plan, work), start, dur, speed) if v.get("subs") else []
        overrides = [{"from": (o["from"] - start) / speed, "to": (o["to"] - start) / speed,
                      "position": o["position"]} for o in plan.get("position_overrides", [])]
        overrides += [{"from": (o["from"] - start) / speed, "to": (o["to"] - start) / speed,
                       "position": o["position"]} for o in (v.get("subs") or {}).get("position_overrides", [])]
        ass = os.path.join(tmp, f"{v['id']}.ass")
        write_ass(ass, W, H, v.get("hook"), v.get("subs"), words, overrides)
        vf, fit_used = build_video_filter(v, info, plan, W, H, D, ass)
        base = f"{v['id']}_{v.get('name', fmt)}"
        mp4 = os.path.join(a.out, base + ".mp4")
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", a.video]
        narr = v.get("narration") or {}
        audio_in = None
        if narr.get("mode") == "tts":
            wav = os.path.join(work, f"narr_{v['id']}.wav")
            if not os.path.isfile(wav):
                sys.exit(f"ERROR: falta {wav}. Ejecuta primero 'narrate'.")
            cmd += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", wav]
            audio_in = "1:a:0"
        elif info["has_audio"]:
            audio_in = "0:a:0"
        cmd += ["-filter_complex", vf, "-map", "[vout]"]
        if audio_in:
            af = (atempo_chain(speed) + ",") if speed != 1 else ""
            cmd += ["-map", audio_in, "-af", f"{af}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100",
                    "-c:a", "aac", "-b:a", "160k", "-ac", "2"]
        cmd += ["-c:v", "libx264", "-preset", a.preset, "-crf", str(a.crf), "-profile:v", "high",
                "-maxrate", "10M", "-bufsize", "20M", "-movflags", "+faststart", "-shortest", mp4]
        log(f"-> Renderizando {base} ({fmt}, {fit_used}, motion={v['motion']}, grade={v['grade']}, "
            f"subs={(v.get('subs') or {}).get('style')}, voz={narr.get('voice', 'original')}, {D:.1f}s)...")
        run(cmd)
        # portada: mismo encuadre y color, gancho estatico, sin subtitulos
        cover = os.path.join(a.out, base + "_portada.jpg")
        cass = os.path.join(tmp, f"{v['id']}_cover.ass")
        write_ass(cass, W, H, v.get("hook"), None, None, [], static_hook=True)
        vf_c, _ = build_video_filter(dict(v, motion="none"), info, plan, W, H, D, cass)
        ct = float(v.get("cover_time", min(max(0.5, D * 0.33), max(0.0, D - 0.1))))
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start + ct * speed:.3f}", "-i", a.video,
             "-filter_complex", vf_c, "-map", "[vout]", "-frames:v", "1", "-q:v", "2", cover])
        out_info = probe(mp4)
        results.append({**v, "fit_used": fit_used, "file": os.path.abspath(mp4), "cover": os.path.abspath(cover),
                        "final_duration": out_info["duration"],
                        "resolution": f"{out_info['width']}x{out_info['height']}", "size_mb": out_info["size_mb"]})
    if not a.keep_tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    prev = os.path.join(a.out, "render_result.json")
    old = load_json(prev)["versions"] if (a.only and os.path.isfile(prev)) else []
    merged = [r for r in old if r["id"] not in {x["id"] for x in results}] + results
    save_json(prev, {"source": info, "versions": sorted(merged, key=lambda r: r["id"])})
    print(json.dumps([{k: r[k] for k in ("id", "file", "final_duration", "resolution", "size_mb")}
                      for r in results], ensure_ascii=False, indent=2))


# ======================================================================
# sheet
# ======================================================================
def cmd_sheet(a):
    need("ffmpeg")
    res = load_json(os.path.join(a.out, "render_result.json"))["versions"]
    sheets = []
    for r in res:
        d = r["final_duration"]
        times = [min(d - 0.1, t) for t in (0.4, 1.5, d * 0.45, d * 0.8)]
        ins, fl = [], []
        for i, t in enumerate(times):
            ins += ["-ss", f"{t:.2f}", "-i", r["file"]]
            fl.append(f"[{i}:v]scale=-2:640,setsar=1[f{i}]")
        p = os.path.join(a.out, f"sheet_{r['id']}.jpg")
        run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex",
             ";".join(fl) + ";" + "".join(f"[f{i}]" for i in range(len(times))) + f"hstack={len(times)}",
             "-frames:v", "1", "-q:v", "4", p])
        sheets.append(os.path.abspath(p))
    print("\n".join(sheets))


# ======================================================================
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("analyze"); p.add_argument("video"); p.add_argument("--out", required=True)
    p.add_argument("--frames", type=int, default=6); p.set_defaults(fn=cmd_analyze)
    p = sp.add_parser("transcribe"); p.add_argument("video"); p.add_argument("--out", required=True)
    p.add_argument("--model", default="base"); p.add_argument("--language")
    p.add_argument("--prompt", help="nombres propios/terminos para que Whisper los escriba bien")
    p.add_argument("--separate", action="store_true", help="separar musica con Demucs (para narraciones nuevas)")
    p.set_defaults(fn=cmd_transcribe)
    p = sp.add_parser("plan"); p.add_argument("video"); p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_plan)
    p = sp.add_parser("narrate"); p.add_argument("video"); p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True); p.add_argument("--only", help="ids, ej. BC")
    p.set_defaults(fn=cmd_narrate)
    p = sp.add_parser("render"); p.add_argument("video"); p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True); p.add_argument("--work", help="carpeta de trabajo (por defecto la del plan)")
    p.add_argument("--only", help="ids, ej. BC"); p.add_argument("--keep-tmp", action="store_true")
    p.add_argument("--crf", type=int, default=20); p.add_argument("--preset", default="medium")
    p.set_defaults(fn=cmd_render)
    p = sp.add_parser("sheet"); p.add_argument("out"); p.set_defaults(fn=cmd_sheet, video=None)
    a = ap.parse_args()
    if getattr(a, "video", None) and not os.path.isfile(a.video):
        sys.exit(f"ERROR: no existe el video '{a.video}'")
    a.fn(a)


if __name__ == "__main__":
    main()
