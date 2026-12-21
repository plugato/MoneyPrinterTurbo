"""O Qwen4 local ajuda a criar o roteiro: lapida o gancho e a clareza antes da narração.

Escrever o roteiro e gastar uma narração (cota do Gemini TTS) é caro; lapidar é só texto. Por isso o
Qwen4 reescreve, e depois ele mesmo compara as duas versões sem saber qual é qual (ordem sorteada):
a nova só entra se ganhar por pelo menos `GANHO_MINIMO` pontos. Qualquer falha devolve o original.
"""

import random
import re

from loguru import logger

from app.estudio import llm_local, settings

GANHO_MINIMO = 1.0


def _limpo(texto) -> str:
    return re.sub(r"\s+", " ", str(texto or "")).strip().strip('"')


def _prompt_reescrita(roteiro: str, tema: str, anime: str, notas: str) -> str:
    extra = f"\nPROBLEMAS APONTADOS PELO REVISOR NA VERSÃO ANTERIOR (corrija):\n{notas}\n" if notas else ""
    return f"""Você é roteirista de um canal de Shorts de anime (25 a 35 segundos, 60 a 80 palavras, português do Brasil).
Anime: {anime}
Tema: {tema}
ROTEIRO ATUAL:
{roteiro}
{extra}
Melhore o roteiro mantendo os fatos:
- A primeira frase precisa prender e já entregar o assunto (curiosidade concreta, sem enrolação).
- Cada frase traz algo novo; nada de "fica até o fim" nem explicação antes do fato.
- NÃO invente fatos, nomes ou números que não estejam no roteiro atual.
- Mantenha o tom e termine com uma pergunta que convide a comentar.
- Só a narração falada: sem rótulos, emojis, aspas, instruções ou marcações de cena.
Responda APENAS com JSON: {{"roteiro": "...", "mudancas": ["o que mudou, curto"]}}"""


def _prompt_duelo(a: str, b: str, tema: str) -> str:
    return f"""Você é o juiz de roteiros de Shorts de anime. Tema: {tema}
Dê notas de 0 a 10 (seja exigente) para cada roteiro em: gancho (a primeira frase prende e entrega o
assunto?) e clareza (fácil de entender narrado, sem enrolação, final que convida a comentar?).

ROTEIRO A:
{a}

ROTEIRO B:
{b}

Responda APENAS com JSON: {{"A": {{"gancho": 0, "clareza": 0}}, "B": {{"gancho": 0, "clareza": 0}}}}"""


def _media(d) -> float:
    try:
        return (float(d["gancho"]) + float(d["clareza"])) / 2
    except (TypeError, ValueError, KeyError):
        raise ValueError("nota inválida")


def melhorar(roteiro: str, tema: str, anime: str, notas: str = "") -> tuple[str, dict]:
    """Retorna (roteiro final, relatório). Em qualquer falha, devolve o roteiro original."""
    if not settings.load().get("llm_local_criacao", True):
        return roteiro, {"pulado": "desligado"}
    try:
        resp = llm_local.chat(_prompt_reescrita(roteiro, tema, anime, notas), pensar=False,
                              max_tokens=1500, temperatura=0.5, como_json=True)
        dados = llm_local.extrair_json(resp.texto) or {}
        novo = _limpo(dados.get("roteiro"))
        antes, depois = len(roteiro.split()), len(novo.split())
        if depois < max(40, int(antes * 0.75)) or depois > int(antes * 1.3) + 5:
            raise ValueError(f"roteiro novo fora do tamanho ({depois} palavras; o original tem {antes})")
        relatorio = {"modelo": resp.modelo, "mudancas": dados.get("mudancas") or [], "usado": False}

        novo_e_a = random.random() < 0.5
        a, b = (novo, roteiro) if novo_e_a else (roteiro, novo)
        duelo = llm_local.extrair_json(
            llm_local.chat(_prompt_duelo(a, b, tema), pensar=True, max_tokens=3000, temperatura=0.1).texto) or {}
        nota_novo, nota_velho = _media(duelo["A" if novo_e_a else "B"]), _media(duelo["B" if novo_e_a else "A"])
        relatorio.update(nota_original=round(nota_velho, 1), nota_nova=round(nota_novo, 1))
        if nota_novo - nota_velho >= GANHO_MINIMO:
            relatorio["usado"] = True
            logger.info(f"roteiro local: versão nova entra ({nota_velho:.1f} → {nota_novo:.1f})")
            return novo, relatorio
        logger.info(f"roteiro local: mantido o original ({nota_velho:.1f} vs {nota_novo:.1f})")
        return roteiro, relatorio
    except Exception as exc:
        logger.warning(f"roteiro local falhou, mantendo o original: {exc}")
        return roteiro, {"erro": str(exc)[:300]}
