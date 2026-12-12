"""Produz um explicativo 3D do zero, no host (Blender flatpak + contêiner do projeto).

    python3 -m app.explicador.produzir <nome> "<tema>" [notas.txt] [--preview]

Etapas (cada uma pula o que já existe, então dá para retomar):
 1. roteiro.json   — LLM local (Ollama) escreve falas e escolhe tomadas
 2. voz/           — narração por fala no contêiner (Gemini, reserva Edge)
 3. plano.json     — duração de cada tomada a partir do áudio
 4. quadros/       — Blender (Cycles na GPU) renderiza cada tomada
 5. final.mp4      — montagem no contêiner (legenda karaokê, efeitos, música)
"""

import json
import os
import subprocess
import sys
import time

from app.explicador import roteirista

PROJ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONTAINER = "moneyprinterturbo-api"
CPROJ = "/MoneyPrinterTurbo"
PAD = 0.35  # respiro depois de cada fala


def _c(path: str) -> str:
    return path.replace(PROJ, CPROJ)


def _docker(*args: str):
    subprocess.run(["docker", "exec", "-w", CPROJ, CONTAINER, "python", "-m", *args], check=True)


def planejar(pasta: str) -> dict:
    rot = json.load(open(os.path.join(pasta, "roteiro.json"), encoding="utf-8"))
    tempos = json.load(open(os.path.join(pasta, "tempos.json")))
    tomadas = []
    for cena in rot["cenas"]:
        dur = tempos[cena["id"]] + 0.12 + PAD
        toms = cena["tomadas"]
        # com duas tomadas, a primeira fica com ~55% (o corte cai no meio da fala)
        partes = [dur] if len(toms) == 1 else [round(dur * 0.55, 2), round(dur - round(dur * 0.55, 2), 2)]
        for k, (tom, d) in enumerate(zip(toms, partes)):
            item = {**tom, "id": f"{cena['id']}_{k}", "cena": cena["id"], "dur": max(1.2, d)}
            tomadas.append(item)
    plano = {"tomadas": tomadas}
    json.dump(plano, open(os.path.join(pasta, "plano.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return plano


def vram_livre_mb() -> int:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return int(out.split()[0])
    except Exception:
        return 0


def _preto(pasta_quadros: str) -> bool:
    """Quadro do meio quase todo preto = render quebrado (ex.: denoiser sem memória)."""
    fs = sorted(f for f in os.listdir(pasta_quadros) if f.endswith(".jpg"))
    if not fs:
        return True
    try:
        from PIL import Image, ImageStat
        im = Image.open(os.path.join(pasta_quadros, fs[len(fs) // 2])).convert("L")
        return ImageStat.Stat(im).mean[0] < 3
    except Exception:
        return False


def render(pasta: str, plano: dict, preview: bool = False, progresso=None):
    script = os.path.join(PROJ, "app", "explicador", "blender", "tomadas.py")
    total = len(plano["tomadas"])
    for k, tom in enumerate(plano["tomadas"]):
        if progresso:
            progresso(k, total, tom)
        out = os.path.join(pasta, "quadros", tom["id"])
        n = int(round(tom["dur"] * 30))
        if os.path.isdir(out) and len([f for f in os.listdir(out) if f.endswith(".jpg")]) >= n:
            continue
        t = time.time()
        gpu = vram_livre_mb() >= 3500
        env = [] if gpu else ["--env=EXPLICADOR_CPU=1"]
        args = ["flatpak", "run", *env, f"--env=EXPLICADOR_FONT={PROJ}/resource/fonts/BeVietnamPro-Bold.ttf",
                f"--env=EXPLICADOR_ASSETS={PROJ}/storage/explicador/assets", "org.blender.Blender", "-b",
                "--factory-startup", "-P", script, "--", os.path.join(pasta, "plano.json"), tom["id"], out]
        if preview:
            args.append("preview")
        log = open(os.path.join(pasta, f"render-{tom['id']}.log"), "w")
        r = subprocess.run(args, stdout=log, stderr=subprocess.STDOUT)
        feitos = len([f for f in os.listdir(out) if f.endswith(".jpg")]) if os.path.isdir(out) else 0
        modo = "GPU" if gpu else "CPU"
        print(f"{tom['id']} {tom['tipo']} [{modo}]: {feitos}/{n} quadros em {time.time() - t:.0f}s", flush=True)
        if feitos and _preto(out):
            import shutil
            shutil.rmtree(out)
            raise RuntimeError(f"{tom['id']} saiu preto (falta de memória?); apagado para refazer")
        if r.returncode or feitos < n:
            raise RuntimeError(f"render falhou em {tom['id']} (veja render-{tom['id']}.log)")


def produzir(nome: str, tema: str, notas: str = "", preview: bool = False) -> str:
    pasta = os.path.join(PROJ, "storage", "explicador", nome)
    os.makedirs(pasta, exist_ok=True)
    if not os.path.isfile(os.path.join(pasta, "roteiro.json")):
        print("1/5 roteiro (LLM local)...", flush=True)
        roteirista.escrever(pasta, tema, notas)
    if not os.path.isfile(os.path.join(pasta, "tempos.json")):
        print("2/5 narração...", flush=True)
        _docker("app.explicador.narrar", _c(pasta))
    print("3/5 plano...", flush=True)
    plano = planejar(pasta)
    print(f"4/5 render 3D de {len(plano['tomadas'])} tomadas...", flush=True)
    render(pasta, plano, preview)
    print("5/5 montagem...", flush=True)
    _docker("app.explicador.compor", _c(pasta))
    final = os.path.join(pasta, "final.mp4")
    print("PRONTO", final, flush=True)
    return final


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    notas = open(a[2], encoding="utf-8").read() if len(a) > 2 else ""
    produzir(a[0], a[1], notas, preview="--preview" in sys.argv)
