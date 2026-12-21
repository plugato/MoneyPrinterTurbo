"""Valida se o trecho de anime de cada cena tem relação com o tema e com a fala.

O editor de clipes é obrigado a dar um clipe a toda cena e, quando a biblioteca não tem o que a fala
cita (ex.: um ranking de personagens que só aparecem depois dos episódios que temos), escolhe "o mesmo
clima": a fala diz "Em quarto Draht" e a tela mostra uma elfa qualquer. Pior: o trecho passa por cima
da imagem do catálogo que tem o nome certo.

Aqui o Qwen4 compara a fala de cada cena com a descrição do clipe (os .txt ao lado dos clipes) e dá
uma nota de 0 a 10 (e se a fala cita um nome específico, caso em que o corte é mais rígido). Cena abaixo do corte perde o trecho e volta a imagem do catálogo
que o editor escolheu pela fala. Fala genérica ("se inscreve aí") aceita qualquer cena do anime.
Sem LLM local, nada muda: validação que não pôde rodar não derruba nem aprova ninguém.
"""

import os

from loguru import logger

from app.estudio import llm_local, settings

NOTA_MINIMA = 6.0
NOTA_MINIMA_COM_NOME = 7.0  # fala que cita personagem/objeto específico: o clipe precisa mostrá-lo


def _descricoes(plan: dict) -> dict[str, str]:
    from app.services import trechos_short

    return {os.path.basename(c["caminho"]): c["descricao"] for c in trechos_short.clipes(plan.get("anime") or "")}


def _prompt(plan: dict, tema: str, cenas: list[tuple[int, str, str]]) -> str:
    linhas = "\n".join(f'{k}: fala="{fala}" | aparece="{desc}"' for k, fala, desc in cenas)
    return f"""Você confere a edição de um Short de anime ({plan.get('anime')}). Tema do vídeo: {tema}
Para cada cena há a FALA narrada e o que o clipe escolhido MOSTRA (descrição do clipe).
Dê uma nota de 0 a 10: o clipe combina com o que a fala diz?
- 9-10: mostra exatamente o que a fala cita (o personagem, o objeto ou a ação).
- 6-8: coerente: fala genérica (convite para comentar, "se inscreve", transição) e qualquer cena do anime serve;
  ou a fala cita um personagem e o clipe é claramente dele.
- 3-5: só é do mesmo anime, sem relação com o que a fala diz (a fala cita um personagem, lugar ou objeto
  específico e o clipe mostra outra coisa ou alguém não identificado).
- 0-2: contradiz a fala ou é de outro assunto.
Seja exigente com falas que citam nomes: "uma figura misteriosa" não prova que é o personagem citado.
Marque também "cita_nome": true se a fala cita um personagem, objeto, técnica ou lugar específico
(ex.: "Aura", "Balança da Obediência"); false se for genérica ("se inscreve aí", "em primeiro").

{linhas}

Responda APENAS com JSON: {{"notas": {{"número da cena": {{"nota": 0, "cita_nome": false}}}}}}"""


def avaliar(plan: dict, tema: str) -> dict[int, dict]:
    """{cena: {"nota": 0-10, "cita_nome": bool}} das cenas com clipe avulso descrito.
    Levanta llm_local.Indisponivel (ou ValueError se o juiz deixar cenas sem nota)."""
    desc = _descricoes(plan)
    cenas = [(k, c["fala"].replace('"', "'"), desc[c["trecho_clipe"]][:200]) for k, c in enumerate(plan["cenas"])
             if c.get("trecho") and c.get("trecho_clipe") in desc]
    if not cenas:
        return {}
    resp = llm_local.chat(_prompt(plan, tema, cenas), pensar=True, max_tokens=8000, temperatura=0.1)
    dados = llm_local.extrair_json(resp.texto) or {}
    validas = {c[0] for c in cenas}
    notas = {}
    for k, v in (dados.get("notas") or {}).items():
        try:
            nota = v.get("nota") if isinstance(v, dict) else v
            if int(k) in validas:
                notas[int(k)] = {"nota": max(0.0, min(10.0, float(nota))),
                                 "cita_nome": bool(v.get("cita_nome")) if isinstance(v, dict) else False}
        except (TypeError, ValueError, AttributeError):
            continue
    if len(notas) < len(cenas) * 0.8:
        raise ValueError(f"o juiz só avaliou {len(notas)} de {len(cenas)} cenas")
    return notas


def corrigir(plan: dict, tema: str) -> list[dict]:
    """Tira, do próprio `plan`, o trecho das cenas sem relação com a fala. Retorna [{cena, nota}].

    A cena volta para a imagem do catálogo (a que o editor escolheu pela fala). Se o juiz não
    responder, devolve [] e o plano fica como está.
    """
    if not settings.load().get("validar_relevancia", True):
        return []
    try:
        notas = avaliar(plan, tema)
    except (llm_local.Indisponivel, OSError, ValueError) as exc:
        logger.warning(f"relevância: não validada ({exc})")
        return []
    fora = []
    for k, v in sorted(notas.items()):
        minimo = NOTA_MINIMA_COM_NOME if v["cita_nome"] else NOTA_MINIMA
        if v["nota"] < minimo:
            for chave in ("trecho", "trecho_clipe", "trecho_ep"):
                plan["cenas"][k].pop(chave, None)
            fora.append({"cena": k, "nota": v["nota"], "cita_nome": v["cita_nome"]})
    if fora:
        logger.info(f"relevância: {len(fora)} de {len(notas)} trecho(s) sem relação com a fala voltaram "
                    f"para a imagem do catálogo: {[f['cena'] for f in fora]}")
    return fora
