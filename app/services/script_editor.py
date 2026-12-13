"""Revisor de roteiro: confere e corrige o roteiro ANTES da narração.

Corrigir depois da voz pronta custaria uma narração da cota do Gemini; aqui
é só texto. Checa erros de fato, frases que não fazem sentido, gancho que
entrega o final cedo demais e tamanho (25-35 s ≈ 60-80 palavras).
"""

import json
import re

from loguru import logger

from app.services import llm


def _licoes() -> str:
    try:
        from app.estudio import retencao

        txt = retencao.licoes()
        return f"\n{txt}\n" if txt else ""
    except Exception:
        return ""


def _prompt(script: str, tema: str, anime: str) -> str:
    return f"""Você é o revisor de roteiro de um canal de shorts de anime (25 a 35 segundos).

Anime: {anime}
Tema: {tema}
Roteiro do roteirista:
{script}

Confira e corrija:
1. Erros de fato sobre o anime/mangá (nomes, poderes, quem fez o quê, em que arco). Na dúvida, reescreva a frase de forma que continue verdadeira ("no mangá", "segundo os fãs") ou corte.
2. Frases sem sentido, repetidas ou com erro de digitação (ex.: "do pior ao pior").
3. Gancho: a primeira frase deve gerar curiosidade SEM entregar a resposta final.
4. Se o conteúdo ainda não saiu no anime, deixe claro que é do mangá.
5. Tamanho: 60 a 80 palavras (se passar, corte o fato menos forte). Linguagem falada, frases curtas.
6. Ritmo: nenhuma frase de "enrolação" (promessa longa, "fica até o fim", explicação antes do fato); cada frase traz algo novo.
{_licoes()}
Mantenha o estilo, a estrutura e o final em pergunta. Não acrescente nada que não seja necessário.

Responda APENAS com JSON:
{{"roteiro": "roteiro final corrigido, só a narração, sem rótulos",
  "mudancas": ["o que mudou e por quê, curto"],
  "nota_antes": 0-10}}"""


def review_script(script: str, tema: str, anime: str, app_config=None) -> tuple[str, dict]:
    """Retorna (roteiro final, relatório). Em caso de falha, devolve o original."""
    try:
        response = llm._generate_response(prompt=_prompt(script, tema, anime), app_config=app_config)
        match = re.search(r"\{.*\}", llm._strip_code_fence(response or ""), re.S)
        data = json.loads(match.group(0)) if match else {}
        final = re.sub(r"\s+", " ", str(data.get("roteiro") or "")).strip()
        words = len(final.split())
        if not final or words < 40 or words > 220:
            raise ValueError(f"roteiro revisado inválido ({words} palavras)")
        report = {"mudancas": data.get("mudancas") or [], "nota_antes": data.get("nota_antes")}
        logger.info(f"revisor de roteiro: {len(report['mudancas'])} mudança(s), {words} palavras")
        return final, report
    except Exception as exc:
        logger.warning(f"revisor de roteiro falhou, mantendo o original: {exc}")
        return script, {"erro": str(exc)[:300]}
