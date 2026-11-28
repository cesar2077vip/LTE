#!/usr/bin/env python3
"""Herramienta de la skill instagram-video-versions.

Subcomandos:
  analyze VIDEO --out DIR [--frames N]
      Lee metadatos con ffprobe y extrae N fotogramas para que Claude vea el video.
  plan VIDEO --out DIR
      Escribe un plan.json por defecto (5 versiones) que Claude puede editar.
  render VIDEO --plan plan.json --out DIR
      Renderiza cada version del plan (mp4 listo para Instagram) y su portada .jpg.

Solo necesita ffmpeg/ffprobe y la libreria estandar de Python.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import textwrap

FORMATS = {
    "reel": (1080, 1920),    # 9:16 Reels / Trial reels / Stories
    "feed": (1080, 1350),    # 4:5 feed vertical
    "square": (1080, 1080),  # 1:1
}
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def need(tool):
    if not shutil.which(tool):
        sys.exit(f"ERROR: no se encontro '{tool}'. Instala ffmpeg (incluye ffprobe).")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        sys.exit(f"ERROR ejecutando: {' '.join(cmd[:6])} ...")
    return r.stdout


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
        "file": os.path.abspath(video),
        "width": w, "height": h,
        "aspect": round(w / h, 4),
        "orientation": "vertical" if h > w else ("horizontal" if w > h else "cuadrado"),
        "fps": round(fps, 3),
        "duration": round(dur, 3),
        "has_audio": a is not None,
        "video_codec": v.get("codec_name"),
        "size_mb": round(int(data["format"].get("size", 0)) / 1e6, 2),
    }


def find_font(explicit=None):
    for f in [explicit] + FONT_CANDIDATES:
        if f and os.path.isfile(f):
            return f
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}", "sans:bold"], capture_output=True, text=True).stdout
        if out and os.path.isfile(out):
            return out
    except FileNotFoundError:
        pass
    return None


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
        info["audio_wav"] = os.path.abspath(wav)
    with open(os.path.join(a.out, "analysis.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    print(json.dumps(info, ensure_ascii=False, indent=2))


def default_plan(info):
    d = info["duration"]
    short = min(d, 15.0)
    hook_start = 0.0
    if d > 20:  # una segunda prueba que arranca en otro momento del video
        hook_start = round(min(d * 0.3, d - short), 2)
    return {
        "hook_text_seconds": 3,
        "versions": [
            {"id": "A", "name": "reel_completo", "format": "reel", "fit": "auto",
             "start": 0, "duration": None, "speed": 1.0, "hook_text": "",
             "objetivo": "Control: video completo en 9:16 sin texto"},
            {"id": "B", "name": "reel_hook_texto", "format": "reel", "fit": "auto",
             "start": 0, "duration": None, "speed": 1.0, "hook_text": "TITULO GANCHO AQUI",
             "objetivo": "Probar si un texto gancho en los primeros segundos sube la retencion"},
            {"id": "C", "name": "reel_corto", "format": "reel", "fit": "auto",
             "start": hook_start, "duration": short, "speed": 1.0, "hook_text": "",
             "objetivo": "Probar una version corta (<=15 s) para mas reproducciones completas"},
            {"id": "D", "name": "reel_rapido", "format": "reel", "fit": "auto",
             "start": 0, "duration": None, "speed": 1.15, "hook_text": "TEXTO ALTERNATIVO AQUI",
             "objetivo": "Probar ritmo mas rapido (x1.15) con otro gancho"},
            {"id": "E", "name": "feed_4x5", "format": "feed", "fit": "auto",
             "start": 0, "duration": None, "speed": 1.0, "hook_text": "",
             "objetivo": "Version para el feed/carrusel en 4:5"},
        ],
    }


def cmd_plan(a):
    need("ffprobe")
    info = probe(a.video)
    os.makedirs(a.out, exist_ok=True)
    p = os.path.join(a.out, "plan.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(default_plan(info), f, ensure_ascii=False, indent=2)
    print(p)


def video_filter(fmt, fit, src_aspect, speed, hook_file, font, hook_secs):
    W, H = FORMATS[fmt]
    if fit == "auto":
        # si la diferencia de proporcion es pequena, recortar; si no, fondo difuminado
        fit = "crop" if abs(src_aspect - W / H) / (W / H) < 0.2 else "blur"
    pre = f"setpts=PTS/{speed}," if speed != 1 else ""
    if fit == "crop":
        chain = f"[0:v]{pre}scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v0]"
    elif fit == "pad":
        chain = (f"[0:v]{pre}scale={W}:{H}:force_original_aspect_ratio=decrease,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[v0]")
    else:  # blur
        chain = (f"[0:v]{pre}split[a][b];"
                 f"[a]scale={W//8}:{H//8}:force_original_aspect_ratio=increase,crop={W//8}:{H//8},boxblur=6:2,"
                 f"eq=brightness=-0.08,scale={W}:{H}:flags=bilinear[bg];"
                 f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]")
    last = "v0"
    if hook_file and font:
        fs = int(W / 14)
        esc_font = font.replace("\\", "/").replace(":", "\\:")
        esc_txt = hook_file.replace("\\", "/").replace(":", "\\:")
        chain += (f";[v0]drawtext=fontfile='{esc_font}':textfile='{esc_txt}':expansion=none:fontsize={fs}:"
                  f"fontcolor=white:line_spacing={int(fs*0.25)}:box=1:boxcolor=black@0.55:boxborderw={int(fs*0.45)}:"
                  f"x=(w-text_w)/2:y=h*0.14:enable='lt(t,{hook_secs})'[v1]")
        last = "v1"
    chain += f";[{last}]fps=30,format=yuv420p[vout]"
    return chain, fit


def atempo_chain(speed):
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5"); s /= 0.5
    parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def wrap_text(t, fmt):
    width = 18
    return "\n".join(textwrap.wrap(t.strip(), width=width)) if t.strip() else ""


def cmd_render(a):
    need("ffmpeg"); need("ffprobe")
    info = probe(a.video)
    with open(a.plan, encoding="utf-8") as f:
        plan = json.load(f)
    font = find_font(a.font)
    hook_secs = float(plan.get("hook_text_seconds", 3))
    os.makedirs(a.out, exist_ok=True)
    tmp = os.path.join(a.out, ".tmp"); os.makedirs(tmp, exist_ok=True)
    results = []
    for v in plan["versions"]:
        fmt = v.get("format", "reel")
        if fmt not in FORMATS:
            sys.exit(f"ERROR: formato '{fmt}' no valido. Usa: {', '.join(FORMATS)}")
        speed = float(v.get("speed") or 1.0)
        start = float(v.get("start") or 0)
        if start >= info["duration"]:
            start = 0.0
        dur = v.get("duration")
        dur = float(dur) if dur else info["duration"] - start
        dur = min(dur, info["duration"] - start)
        hook = wrap_text(v.get("hook_text") or "", fmt)
        hook_file = None
        if hook:
            if not font:
                print(f"AVISO: sin fuente TTF; la version {v['id']} se renderiza sin texto.", file=sys.stderr)
            hook_file = os.path.abspath(os.path.join(tmp, f"hook_{v['id']}.txt"))
            with open(hook_file, "w", encoding="utf-8") as f:
                f.write(hook)
        vf, fit_used = video_filter(fmt, v.get("fit", "auto"), info["aspect"], speed, hook_file, font, hook_secs)
        base = f"{v['id']}_{v.get('name', fmt)}"
        mp4 = os.path.join(a.out, base + ".mp4")
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", a.video,
               "-filter_complex", vf, "-map", "[vout]"]
        if info["has_audio"]:
            af = atempo_chain(speed) if speed != 1 else "anull"
            cmd += ["-map", "0:a:0", "-af", f"{af},aresample=44100", "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
        cmd += ["-c:v", "libx264", "-preset", a.preset, "-crf", str(a.crf), "-profile:v", "high",
                "-maxrate", "8M", "-bufsize", "16M", "-movflags", "+faststart", mp4]
        print(f"-> Renderizando {base} ({fmt}, {fit_used}, {dur/speed:.1f}s)...", file=sys.stderr)
        run(cmd)
        # portada: fotograma del 1er tercio de la version, mismo encuadre, con el texto gancho
        cover = os.path.join(a.out, base + "_portada.jpg")
        ct = min(max(0.5, (dur / speed) * 0.33), max(0.0, dur / speed - 0.1))
        vf_c, _ = video_filter(fmt, v.get("fit", "auto"), info["aspect"], speed, hook_file, font, 1e9)
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", a.video,
             "-filter_complex", vf_c, "-map", "[vout]", "-ss", f"{ct:.3f}", "-frames:v", "1", "-q:v", "2", cover])
        out_info = probe(mp4)
        results.append({**v, "fit_used": fit_used, "file": os.path.abspath(mp4),
                        "cover": os.path.abspath(cover), "final_duration": out_info["duration"],
                        "resolution": f"{out_info['width']}x{out_info['height']}", "size_mb": out_info["size_mb"]})
    shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(a.out, "render_result.json"), "w", encoding="utf-8") as f:
        json.dump({"source": info, "versions": results}, f, ensure_ascii=False, indent=2)
    print(json.dumps(results, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("analyze"); p.add_argument("video"); p.add_argument("--out", required=True)
    p.add_argument("--frames", type=int, default=6); p.set_defaults(fn=cmd_analyze)
    p = sp.add_parser("plan"); p.add_argument("video"); p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_plan)
    p = sp.add_parser("render"); p.add_argument("video"); p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True); p.add_argument("--font")
    p.add_argument("--crf", type=int, default=20); p.add_argument("--preset", default="medium")
    p.set_defaults(fn=cmd_render)
    a = ap.parse_args()
    if not os.path.isfile(a.video):
        sys.exit(f"ERROR: no existe el video '{a.video}'")
    a.fn(a)


if __name__ == "__main__":
    main()
