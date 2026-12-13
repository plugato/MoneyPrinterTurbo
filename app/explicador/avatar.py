"""A Shion no canto do vídeo: expressão por fala, boca no ritmo da voz e piscadas.

Gera uma faixa RGBA (.mov qtrle) que é sobreposta no canto inferior esquerdo.
Sprites em resource/avatar/sprites/<expressao>_b<boca>_o<olhos>.png
(boca 0 fechada / 1 entreaberta / 2 aberta; olhos 0 abertos / 1 fechados),
feitos por ferramentas/avatar_sprites.py.

Usado pelo explicativo 3D (compor.py) e pelos shorts de anime (aplicar()).
"""

from __future__ import annotations

import math
import os
import random
import re
import subprocess

import numpy as np
from PIL import Image, ImageFilter
from pydub import AudioSegment

SPRITES = os.path.join(os.path.dirname(__file__), "..", "..", "resource", "avatar", "sprites")
FPS = 30
SOBRA = 24                    # parte do corpo abaixo da borda (o balanço não mostra o corte)
BRILHO = (156, 120, 188)      # contorno lavanda que separa a Shion da cena

# Personalidade: fã animada, confiante e um pouco sapeca, que conta o que
# descobriu como amiga. Nunca assustada: "surpresa" e "falando" (sobrancelha
# preocupada) ficaram fora do uso automático.
# batida do roteiro do explicativo -> expressão
EXPRESSAO = {
    "gancho": "animada", "contexto": "explicando", "detalhe": "curiosa", "virada": "sapeca",
    "consequencia": "explicando", "checagem": "pensando", "o_que_e_real": "feliz", "pergunta": "misterio",
}
# jeito de cada expressão: inclinação da cabeça (graus, + = para a esquerda dela),
# energia do balanço com a fala e "pulo" ao entrar
JEITO = {
    "animada":    {"incl": -2.0, "energia": 1.6, "pulo": 1.4},
    "explicando": {"incl": 1.0, "energia": 1.0, "pulo": 0.8},
    "curiosa":    {"incl": 6.0, "energia": 0.8, "pulo": 0.7},
    "sapeca":     {"incl": -4.5, "energia": 1.2, "pulo": 1.2},
    "pensando":   {"incl": 3.0, "energia": 0.7, "pulo": 0.6},
    "feliz":      {"incl": -1.5, "energia": 1.4, "pulo": 1.3},
    "misterio":   {"incl": 2.5, "energia": 0.8, "pulo": 0.9},
    "neutra":     {"incl": 0.0, "energia": 1.0, "pulo": 0.8},
    # pedido de inscrição: sprite "feliz" (sorriso + sinal de paz) balançando de lado a lado
    "acenando":   {"incl": -1.0, "energia": 1.2, "pulo": 1.5, "aceno": 7.0},
}
SPRITE = {"acenando": "feliz"}  # expressões que reaproveitam o desenho de outra


def disponivel() -> bool:
    return os.path.isfile(os.path.join(SPRITES, "neutra_b0_o0.png"))


def _sprite(nome: str, largura: int) -> Image.Image:
    caminho = os.path.join(SPRITES, nome + ".png")
    if not os.path.isfile(caminho):  # expressão sem piscada (ex.: feliz já tem olhos fechados)
        caminho = os.path.join(SPRITES, re.sub(r"_o1$", "_o0", nome) + ".png")
    im = Image.open(caminho).convert("RGBA")
    im = im.resize((largura, round(im.height * largura / im.width)), Image.Resampling.LANCZOS)
    a = im.getchannel("A")
    raio = max(5, largura // 50)
    halo = a.filter(ImageFilter.MaxFilter(raio | 1)).filter(ImageFilter.GaussianBlur(raio * 0.8))
    halo = halo.point(lambda v: int(v * 0.85))
    base = Image.new("RGBA", im.size, BRILHO + (0,))
    base.putalpha(halo)
    return Image.alpha_composite(base, im)


def _energia(voz: str, n: int) -> np.ndarray:
    """Volume da voz por quadro, normalizado (0 = silêncio, ~1 = fala forte)."""
    s = AudioSegment.from_file(voz).set_channels(1).set_frame_rate(16000)
    x = np.array(s.get_array_of_samples(), dtype=np.float32) / 32768
    passo = 16000 // FPS
    e = np.array([np.sqrt(np.mean(x[i * passo:(i + 1) * passo] ** 2)) if i * passo < len(x) else 0.0
                  for i in range(n)])
    ref = np.percentile(e[e > 0.01], 90) if (e > 0.01).any() else 1.0
    return np.clip(e / max(ref, 1e-4), 0, 1.5)


def _bocas(e: np.ndarray) -> np.ndarray:
    """0 fechada, 1 entreaberta, 2 aberta. Segue o volume e, em fala contínua,
    alterna como sílabas (nunca fica aberta muitos quadros seguidos)."""
    b = np.zeros(len(e), dtype=int)
    seguidos = 0
    for i, v in enumerate(e):
        alvo = 0 if v < 0.2 else (1 if v < 0.55 else 2)
        if alvo == 2 and seguidos >= 3:
            alvo = 1  # sílaba: abre, fecha um pouco, abre de novo
        if alvo == 1 and seguidos >= 6:
            alvo = 0
        seguidos = seguidos + 1 if alvo > 0 and i and b[i - 1] > 0 else (1 if alvo > 0 else 0)
        if alvo < (b[i - 1] if i else 0) - 1:
            alvo = 1  # não fecha de uma vez de 2 para 0
        b[i] = alvo
    return b


def _piscadas(n: int, semente: int) -> np.ndarray:
    """Pisca a cada 2,5–5,5 s (às vezes duas seguidas), 3 quadros fechada."""
    r = random.Random(semente)
    p = np.zeros(n, dtype=bool)
    t = r.uniform(1.2, 2.5)
    while t * FPS < n:
        i = int(t * FPS)
        p[i:i + 3] = True
        if r.random() < 0.15:
            p[i + 6:i + 9] = True
        t += r.uniform(2.5, 5.5)
    return p


def _anterior(trocas: list[tuple[float, str]], t_troca: float) -> str:
    ant = trocas[0][1]
    for ti, ex in trocas:
        if ti >= t_troca:
            break
        ant = ex
    return ant


def _girar(im: Image.Image, graus: float) -> Image.Image:
    """Gira em torno da base (pescoço/peito), como quem inclina a cabeça."""
    m = 60
    pad = Image.new("RGBA", (im.width + 2 * m, im.height + m), (0, 0, 0, 0))
    pad.paste(im, (m, m))
    pad = pad.rotate(graus, resample=Image.Resampling.BICUBIC, center=(pad.width / 2, pad.height))
    return pad


def faixa(saida: str, voz: str, cenas: list[tuple[float, str]], total: float,
          largura: int = 440, margem_x: int = 18) -> str:
    """cenas = [(inicio_s, expressao_ou_batida), ...] em ordem. Escreve saida (.mov com alfa).

    largura: largura da personagem na tela (vídeo 1080 de largura)."""
    n = int(math.ceil(total * FPS))
    e = _energia(voz, n)
    suave = np.convolve(e, np.ones(4) / 4, mode="same")
    boca = _bocas(e)
    pisca = _piscadas(n, int(total * 1000))
    cache: dict[str, Image.Image] = {}

    def spr(expr: str, b: int, o: int) -> Image.Image:
        k = f"{expr}_b{b}_o{o}"
        if k not in cache:
            cache[k] = _sprite(k, largura)
        return cache[k]

    alt_spr = spr("neutra", 0, 0).height
    LARG, ALT = largura + margem_x + 40, alt_spr - SOBRA + 70
    trocas = [(t, EXPRESSAO.get(x, x)) for t, x in cenas] or [(0.0, "neutra")]
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{LARG}x{ALT}",
         "-r", str(FPS), "-i", "-", "-c:v", "qtrle", saida], stdin=subprocess.PIPE)
    assert proc.stdin
    k_px = largura / 440  # movimentos proporcionais ao tamanho
    for i in range(n):
        t = i / FPS
        expr, t_troca = trocas[0][1], 0.0
        for ti, ex in trocas:
            if t >= ti:
                expr, t_troca = ex, ti
        im = spr(SPRITE.get(expr, expr), int(boca[i]), int(pisca[i]))

        # entrada: sobe de baixo nos primeiros 0,55 s (ease-out)
        k = min(1.0, max(0.0, (t - 0.15) / 0.55))
        dy = (1 - (1 - (1 - k) ** 3)) * (ALT + 40)
        jeito = JEITO.get(expr, JEITO["neutra"])
        # respiração + cabeça acompanhando a fala (mais energia quando animada)
        dy += k_px * (4 * math.sin(2 * math.pi * t / 3.2) - 7 * jeito["energia"] * float(suave[i]))
        # "pulo" ao trocar de expressão
        dt = t - t_troca
        escala = 1.0
        if t_troca > 0 and dt < 0.3:
            p = math.sin(math.pi * dt / 0.3)
            escala += 0.035 * p * jeito["pulo"]
            dy -= 12 * k_px * p * jeito["pulo"]
        # inclinação: vai suave da expressão anterior para a nova, com leve balanço vivo
        alvo = jeito["incl"]
        ant = JEITO.get(_anterior(trocas, t_troca), JEITO["neutra"])["incl"]
        q = min(1.0, dt / 0.35) if t_troca > 0 else 1.0
        q = q * q * (3 - 2 * q)
        ang = ant + (alvo - ant) * q + 0.8 * math.sin(2 * math.pi * t / 4.1) + 1.2 * jeito["energia"] * float(suave[i]) * math.sin(2 * math.pi * t * 0.9)
        if jeito.get("aceno"):  # tchauzinho: balança de lado a lado, mais forte no começo
            ang += jeito["aceno"] * math.sin(2 * math.pi * 2.2 * dt) * max(0.4, 1 - dt / 2.5)
        if escala != 1.0:
            im = im.resize((round(im.width * escala), round(im.height * escala)), Image.Resampling.BILINEAR)
        if abs(ang) > 0.05:
            im = _girar(im, ang)

        quadro = Image.new("RGBA", (LARG, ALT), (0, 0, 0, 0))
        x = margem_x - (im.width - largura) // 2
        y = round(ALT + SOBRA - im.height + dy)
        if y < ALT:
            quadro.paste(im, (x, y))  # quadro vazio: copiar RGBA direto já é o "over" correto
        proc.stdin.write(quadro.tobytes())
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg falhou ao gerar a faixa do avatar")
    return saida


# ----------------------------------------------------------- shorts de anime

def _srt(caminho: str) -> list[tuple[float, str]]:
    def seg(h, m, s, ms):
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
    blocos = []
    for b in re.split(r"\n\s*\n", open(caminho, encoding="utf-8").read().strip()):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->", b)
        if m:
            texto = " ".join(b.splitlines()[2:]) if b.splitlines()[0].strip().isdigit() else " ".join(b.splitlines()[1:])
            blocos.append((seg(*m.groups()), texto))
    return blocos


def expressoes_do_texto(blocos: list[tuple[float, str]]) -> list[tuple[float, str]]:
    """Expressão por frase: abre animada, a pergunta final em mistério, acena no pedido
    de inscrição e fica sapeca na ponte que emenda no começo; '?' fica curiosa, '!'
    animada, o meio alterna explicando / feliz / sapeca / neutra. Troca no máximo a
    cada ~2,5 s (o aceno entra sempre)."""
    if not blocos:
        return [(0.0, "neutra")]
    cta = next((k for k, (_, txt) in enumerate(blocos) if "se inscreve" in txt.lower()), None)
    fim = cta if cta is not None else len(blocos)
    meio = ["explicando", "feliz", "explicando", "sapeca", "neutra"]
    out: list[tuple[float, str]] = [(0.0, "animada")]
    j = 0
    for k, (t, txt) in enumerate(blocos[1:], 1):
        if cta is not None and k >= cta:
            ex = "acenando" if k == cta else "sapeca"
            if k > cta and t - out[-1][0] < 2.2:
                continue
        elif t - out[-1][0] < 2.5:
            continue
        elif k >= fim - 1:
            ex = "misterio"
        elif "?" in txt:
            ex = "curiosa"
        elif "!" in txt:
            ex = "animada"
        else:
            ex, j = meio[j % len(meio)], j + 1
        if ex != out[-1][1]:
            out.append((t, ex))
    return out


def aplicar(video: str, voz: str, srt: str | None, saida: str, largura: int = 330) -> str:
    """Põe a Shion num vídeo pronto (shorts de anime). Copia o áudio sem recodificar."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                               capture_output=True, text=True, check=True).stdout.strip())
    cenas = expressoes_do_texto(_srt(srt)) if srt and os.path.isfile(srt) else [(0.0, "falando")]
    mov = os.path.splitext(saida)[0] + "-avatar.mov"
    faixa(mov, voz, cenas, dur, largura=largura, margem_x=10)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-i", mov, "-filter_complex",
                    "[0:v][1:v]overlay=0:H-h:format=auto[v]", "-map", "[v]", "-map", "0:a?", "-c:v", "libx264",
                    "-crf", "19", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
                    saida], check=True)
    os.remove(mov)
    return saida
