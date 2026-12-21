"""Quadros escuros nos trechos reais de anime: mede o brilho e troca por uma janela clara.

Os trechos são cortados de clipes que às vezes escurecem no meio (fade, cena noturna). O corte
caía sempre no meio do clipe, sem olhar o brilho, e o revisor apontava "quadro preto". Trocar a
imagem do catálogo não adianta nessas cenas: o trecho tem prioridade sobre a imagem (ver
scene_matcher.plan_to_materials). Aqui o defeito é medido e corrigido de verdade:

- `janela_clara`: início de uma janela do clipe sem quadro escuro, a mais perto do meio (se o meio
  já é bom, é ele; ao procurar outra, prefere janelas bem claras às que só passam raspando);
- `corrigir`: nas cenas do plano com trecho escuro, corta outra janela do mesmo clipe; sem
  janela clara (ou sem achar o clipe de origem), a cena volta para a imagem parada do catálogo.
"""

import hashlib
import math
import os
import subprocess

import numpy as np
from loguru import logger

LIMITE = 25.0  # luminância média (0-255) abaixo da qual um quadro conta como escuro
PREFERIDO = 45.0  # ao procurar outra janela, a que fica acima disto ganha (evita fade que só passa raspando)
FRACAO_ESCURA = 0.25  # fração do trecho em quadros escuros que já o torna defeituoso
FPS = 4  # amostras por segundo
LARG, ALT = 32, 56
MAX_ESCANEAR = 120.0  # s: clipe maior que isso só é varrido ao redor do meio
RAIO = 30.0  # s para cada lado do meio, nos clipes longos
MARGEM = 0.4  # o corte tem 0,4 s a mais que a cena (mesma conta de trechos_short)


def _serie(path: str, inicio: float, duracao: float) -> list[float]:
    """Luminância média das amostras (FPS por segundo) de [inicio, inicio+duracao]."""
    cmd = ["ffmpeg", "-loglevel", "error", "-ss", f"{max(0.0, inicio):.3f}", "-i", path, "-t", f"{duracao:.3f}",
           "-an", "-sn", "-vf", f"fps={FPS},scale={LARG}:{ALT}:flags=area,format=gray", "-f", "rawvideo", "-"]
    dados = subprocess.run(cmd, capture_output=True, timeout=300).stdout
    quadros = len(dados) // (LARG * ALT)
    if not quadros:
        return []
    return np.frombuffer(dados[: quadros * LARG * ALT], dtype=np.uint8).reshape(quadros, -1).mean(axis=1).tolist()


def escuro(path: str) -> bool:
    """O trecho tem quadros escuros demais?"""
    serie = _serie(path, 0.0, 3600.0)
    return bool(serie) and sum(v < LIMITE for v in serie) / len(serie) >= FRACAO_ESCURA


def janela_clara(clipe: str, duracao: float) -> float | None:
    """Início (s) de uma janela de `duracao` s sem quadro escuro, a mais perto do meio do clipe.

    Se o meio já é claro, devolve o próprio meio (cortes que já estavam bons não mudam).
    None = nenhuma janela clara (ou o clipe não pôde ser lido).
    """
    from app.services import episodes

    total = episodes.duration(clipe)
    if total <= 0:
        return None
    meio = max(0.0, (total - duracao) / 2)
    ini, fim = 0.0, total
    if total > MAX_ESCANEAR:
        ini, fim = max(0.0, meio - RAIO), min(total, meio + duracao + RAIO)
    serie = _serie(clipe, ini, fim - ini)
    k = max(1, math.ceil(duracao * FPS))
    if len(serie) < k:
        return None

    def clara(s: int, limite: float) -> bool:
        return min(serie[s:s + k]) >= limite

    s_meio = int((meio - ini) * FPS)
    for limite in (PREFERIDO, LIMITE):
        if 0 <= s_meio <= len(serie) - k and clara(s_meio, limite):
            return meio
        candidatas = [s for s in range(len(serie) - k + 1) if clara(s, limite)]
        if candidatas:
            melhor = min(candidatas, key=lambda s: abs(ini + s / FPS - meio))
            return min(ini + melhor / FPS, max(0.0, total - duracao))
    return None


def _clipe_de_origem(plan: dict, nome: str) -> str:
    if not nome:
        return ""
    from app.services import trechos_short

    for c in trechos_short.clipes(plan.get("anime") or ""):
        if os.path.basename(c["caminho"]) == nome:
            return c["caminho"]
    return ""


def corrigir(plan: dict) -> list[dict]:
    """Corrige, no próprio `plan`, as cenas cujo trecho é escuro. Retorna [{cena, acao}].

    acao = "nova_janela" (outro pedaço do mesmo clipe) ou "imagem" (sem janela clara: volta a
    imagem parada do catálogo, que o editor já tinha escolhido para a cena).
    """
    from app.services import episodes, trechos_short

    feitas = []
    for k, cena in enumerate(plan["cenas"]):
        trecho = cena.get("trecho")
        try:
            if not trecho or not os.path.isfile(trecho) or not escuro(trecho):
                continue
            dur = max(1.0, cena["fim"] - cena["inicio"]) + MARGEM
            clipe = _clipe_de_origem(plan, cena.get("trecho_clipe") or "")
            inicio = janela_clara(clipe, dur) if clipe else None
            if inicio is None:
                for chave in ("trecho", "trecho_clipe", "trecho_ep"):
                    cena.pop(chave, None)
                feitas.append({"cena": k, "acao": "imagem"})
                continue
            nome = hashlib.md5(f"{clipe}|{dur:.2f}|{inicio:.2f}".encode()).hexdigest()[:14] + ".mp4"
            out = os.path.join(os.path.dirname(trecho), nome)
            if not os.path.isfile(out):
                episodes.cut(clipe, inicio, dur, out, trechos_short.SIZE)
            if escuro(out):  # a medição do clipe e a do corte discordaram: não arrisca
                for chave in ("trecho", "trecho_clipe", "trecho_ep"):
                    cena.pop(chave, None)
                feitas.append({"cena": k, "acao": "imagem"})
                continue
            cena["trecho"] = out
            feitas.append({"cena": k, "acao": "nova_janela"})
        except Exception as exc:  # defeito de medição nunca derruba a produção
            logger.warning(f"quadro_escuro: cena {k} ignorada: {exc}")
    if feitas:
        logger.info(f"quadro_escuro: {len(feitas)} cena(s) com trecho escuro corrigida(s): {feitas}")
    return feitas
