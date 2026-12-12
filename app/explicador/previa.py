"""Prévia ao vivo: junta as tomadas já renderizadas com a narração.

    python -m app.explicador.previa <pasta>   (no contêiner)
Gera <pasta>/previa.mp4 e <pasta>/progresso.jpg (um quadro de cada tomada, cinza = falta).
"""
import glob, json, os, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

FONT = "/MoneyPrinterTurbo/resource/fonts/BeVietnamPro-Bold.ttf"


def previa(pasta):
    plano = json.load(open(os.path.join(pasta, "plano.json"), encoding="utf-8"))["tomadas"]
    tmp = os.path.join(pasta, "tmp_previa"); os.makedirs(tmp, exist_ok=True)
    thumbs, prontas = [], []
    for t in plano:
        q = sorted(glob.glob(os.path.join(pasta, "quadros", t["id"], "f_*.jpg")))
        n = int(round(t["dur"] * 30)); ok = len(q) >= n
        im = Image.open(q[len(q) // 2]).convert("RGB").resize((180, 320)) if q else Image.new("RGB", (180, 320), (40, 40, 40))
        if not ok:
            im = Image.blend(im, Image.new("RGB", im.size, (30, 30, 30)), 0.55)
        d = ImageDraw.Draw(im); f = ImageFont.truetype(FONT, 15)
        d.rectangle([0, 0, 180, 44], fill=(0, 0, 0))
        d.text((6, 4), f"{t['id']} {t['tipo']}", font=f, fill=(255, 210, 60))
        d.text((6, 24), "PRONTA" if ok else f"{len(q)}/{n} quadros", font=f, fill=(120, 255, 120) if ok else (255, 255, 255))
        thumbs.append(im)
        if ok:
            prontas.append(t)
        elif prontas is not None:
            prontas = prontas  # só a sequência contínua do início vira vídeo
    cols = 7; rows = (len(thumbs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * 184, rows * 324), (15, 15, 15))
    for i, im in enumerate(thumbs):
        sheet.paste(im, ((i % cols) * 184 + 2, (i // cols) * 324 + 2))
    sheet.save(os.path.join(pasta, "progresso.jpg"), quality=88)
    # vídeo: tomadas prontas em sequência desde o início, com a voz das falas cobertas
    seq = []
    for t in plano:
        if t not in prontas: break
        seq.append(t)
    if not seq: return
    clips = []
    for t in seq:
        c = os.path.join(tmp, t["id"] + ".mp4")
        if not os.path.isfile(c):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "30", "-i",
                            os.path.join(pasta, "quadros", t["id"], "f_%04d.jpg"), "-vf", "scale=720:1280",
                            "-c:v", "libx264", "-crf", "22", "-pix_fmt", "yuv420p", c], check=True)
        clips.append(c)
    open(os.path.join(tmp, "l.txt"), "w").write("".join(f"file '{c}'\n" for c in clips))
    from pydub import AudioSegment
    voz = AudioSegment.silent(0); cena = None
    for t in seq:
        dur = int(round(t["dur"] * 30)) / 30 * 1000
        if t["cena"] != cena:
            cena = t["cena"]; fala = AudioSegment.from_file(os.path.join(pasta, "voz", cena + ".mp3"))
            off = len(voz) + 120
        voz = voz + AudioSegment.silent(int(dur))
        voz = voz.overlay(fala, position=off) if t["id"].endswith("_0") else voz
    voz.export(os.path.join(tmp, "voz.wav"), format="wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", os.path.join(tmp, "l.txt"),
                    "-i", os.path.join(tmp, "voz.wav"), "-c:v", "copy", "-c:a", "aac", "-shortest",
                    os.path.join(pasta, "previa.mp4")], check=True)


if __name__ == "__main__":
    previa(sys.argv[1])
