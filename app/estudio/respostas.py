"""A Shion responde os comentários do público (YouTube e Instagram).

1. `buscar()` lê os comentários dos vídeos do canal e acha os que ainda não têm
   resposta dela (comentário solto ou resposta a um comentário dela).
2. Para cada um, o LLM escreve uma resposta curta na voz da Shion, com o roteiro
   do vídeo como contexto. Spam/ofensa vira "ignorar" sozinho.
3. Por padrão as respostas esperam aprovação na aba "💬 Comentários" do Estúdio.
   Com `estudio_respostas_auto = true` no config.toml, saem sozinhas.

Estado em storage/estudio/respostas.json (uma entrada por comentário).
Desliga tudo com `estudio_respostas = false`.
"""
from __future__ import annotations

import json
import os
import time

from loguru import logger

from app.estudio import db, direct

PENDENTE, ENVIADA, IGNORADA, ERRO = "pendente", "enviada", "ignorada", "erro"
IGNORAR = "IGNORAR"

PERSONA = """Você é a Shion, narradora do canal "Ne, Shion!" de curiosidades de anime.
Jeito dela: jovem otaku do interior do Paraná, simpática, animada e um pouco sapeca;
fala como amiga, em português do Brasil bem natural; às vezes começa com "Ne," (o "né?"
japonês). Ama descobrir detalhes escondidos dos animes."""


def _path() -> str:
    return os.path.join(os.path.dirname(db.db_path()), "respostas.json")


def carregar() -> dict:
    try:
        with open(_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def salvar(dados: dict) -> None:
    tmp = _path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(dados, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, _path())


def ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_respostas", True))


def automatico() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_respostas_auto", False))


def _videos() -> dict[tuple[str, str], dict]:
    """{(plataforma, id na plataforma): item} dos vídeos publicados."""
    out = {}
    for it in db.list_by_status(db.STATUS_PUBLICADO):
        for plat, st in ((it.get("extra") or {}).get("direto") or {}).items():
            if st.get("estado") == "publicado" and st.get("id"):
                out[(plat, str(st["id"]))] = it
    return out


def _youtube(videos: dict) -> list[dict]:
    meu = direct._yt("GET", "/channels", params={"part": "id", "mine": "true"})["items"][0]["id"]
    achados, token = [], None
    while True:
        params = {"part": "snippet,replies", "allThreadsRelatedToChannelId": meu, "maxResults": 100,
                  "textFormat": "plainText"}
        if token:
            params["pageToken"] = token
        r = direct._yt("GET", "/commentThreads", params=params)
        for t in r.get("items", []):
            top = t["snippet"]["topLevelComment"]
            vid = t["snippet"].get("videoId", "")
            conversa = [top] + sorted((t.get("replies") or {}).get("comments", []),
                                      key=lambda c: c["snippet"]["publishedAt"])
            if t["snippet"].get("totalReplyCount", 0) > len(conversa) - 1:  # a API só traz 5 respostas
                conversa = [top] + direct._yt("GET", "/comments", params={
                    "part": "snippet", "parentId": t["id"], "maxResults": 100, "textFormat": "plainText"}).get("items", [])
            # só o último comentário de outra pessoa depois da última fala da Shion
            ultimo = None
            for c in conversa:
                if c["snippet"].get("authorChannelId", {}).get("value") == meu:
                    ultimo = None
                else:
                    ultimo = c
            if ultimo:
                s = ultimo["snippet"]
                achados.append({
                    "plat": "youtube", "id": ultimo["id"], "pai": t["id"], "video": vid,
                    "autor": s.get("authorDisplayName", ""), "texto": s.get("textDisplay") or s.get("textOriginal", ""),
                    "contexto": top["snippet"].get("textDisplay", "") if ultimo is not top else "",
                    "item": (videos.get(("youtube", vid)) or {}).get("id"),
                })
        token = r.get("nextPageToken")
        if not token:
            return achados


def _instagram(videos: dict) -> list[dict]:
    meu = (direct.load_accounts().get("instagram") or {}).get("username", "")
    achados = []
    for (plat, mid), it in videos.items():
        if plat != "instagram":
            continue
        r = direct._ig("GET", f"/{mid}/comments", params={
            "fields": "id,text,username,timestamp,replies{id,text,username,timestamp}", "limit": 50})
        for c in r.get("data", []):
            conversa = [c] + sorted((c.get("replies") or {}).get("data", []), key=lambda x: x.get("timestamp", ""))
            ultimo = None
            for x in conversa:
                ultimo = None if x.get("username") == meu else x
            if ultimo:
                achados.append({
                    "plat": "instagram", "id": ultimo["id"], "pai": c["id"], "video": mid,
                    "autor": ultimo.get("username", ""), "texto": ultimo.get("text", ""),
                    "contexto": c.get("text", "") if ultimo is not c else "",
                    "item": it.get("id"),
                })
    return achados


def escrever(com: dict) -> str:
    from app.services import llm

    it = db.get(com["item"]) if com.get("item") else None
    sobre = (f"Vídeo: {it.get('titulo') or it['tema']}\nNarração do vídeo: {(it.get('roteiro') or '')[:1200]}"
             if it else "Vídeo do canal (sem roteiro salvo).")
    conversa = (f"Comentário anterior na conversa: \"{com['contexto']}\"\n" if com.get("contexto") else "")
    prompt = f"""{PERSONA}

{sobre}

{conversa}Comentário de @{com['autor']}: "{com['texto']}"

Escreva a resposta da Shion a esse comentário.
- 1 ou 2 frases curtas (até 30 palavras), no máximo 1 emoji.
- Responda ao que a pessoa disse de verdade; se for opinião, concorde ou brinque com carinho;
  se for crítica, agradeça sem se defender; se for pergunta, responda só com fatos do vídeo
  ou do anime que você tem certeza (na dúvida, diga que vai pesquisar).
- Termine puxando conversa (uma pergunta leve) quando fizer sentido.
- Não peça inscrição, não use hashtag, não marque ninguém com @.
- Se o comentário for spam, propaganda, ofensa, assédio ou sem sentido, responda só: {IGNORAR}

Responda apenas com o texto da resposta."""
    resp = llm._generate_response(prompt=prompt) or ""
    if resp.startswith("Error: "):
        raise RuntimeError(resp)
    txt = llm._strip_code_fence(resp).strip().strip('"“”').strip()
    return IGNORAR if IGNORAR in txt.upper()[:20] else txt


def buscar() -> int:
    """Acha comentários novos e escreve as respostas. Retorna quantos novos."""
    if not ligado():
        return 0
    dados = carregar()
    videos = _videos()
    achados = []
    if direct.youtube_ready():
        try:
            achados += _youtube(videos)
        except Exception as exc:
            logger.warning(f"respostas: não li os comentários do YouTube: {exc}")
    if direct.instagram_ready():
        try:
            achados += _instagram(videos)
        except Exception as exc:
            logger.warning(f"respostas: não li os comentários do Instagram: {exc}")
    novos = 0
    for com in achados:
        chave = f"{com['plat']}:{com['id']}"
        if chave in dados:
            continue
        try:
            resposta = escrever(com)
        except Exception as exc:
            logger.warning(f"respostas: não consegui escrever a resposta de {chave}: {exc}")
            continue
        dados[chave] = {**com, "resposta": "" if resposta == IGNORAR else resposta,
                        "estado": IGNORADA if resposta == IGNORAR else PENDENTE, "criado": time.time()}
        novos += 1
        salvar(dados)
    if automatico():
        for chave, d in list(dados.items()):
            if d["estado"] == PENDENTE:
                enviar(chave, dados=dados)
    return novos


def enviar(chave: str, texto: str | None = None, dados: dict | None = None) -> dict:
    dados = dados if dados is not None else carregar()
    d = dados[chave]
    msg = (texto if texto is not None else d.get("resposta") or "").strip()
    if not msg:
        raise ValueError("resposta vazia")
    try:
        if d["plat"] == "youtube":
            r = direct._yt("POST", "/comments", params={"part": "snippet"},
                           json={"snippet": {"parentId": d["pai"], "textOriginal": msg}})
        else:
            # no Instagram, resposta só pode ir no comentário de cima; marca a pessoa
            alvo = msg if d["id"] == d["pai"] else f"@{d['autor']} {msg}"
            r = direct._ig("POST", f"/{d['pai']}/replies", data={"message": alvo})
        d.update(estado=ENVIADA, resposta=msg, resposta_id=r.get("id", ""), enviada_em=time.time(), erro="")
        logger.info(f"respostas: Shion respondeu {chave}")
    except Exception as exc:
        d.update(estado=ERRO, resposta=msg, erro=str(exc)[:300])
        logger.warning(f"respostas: falhou ao responder {chave}: {exc}")
    salvar(dados)
    return d


def ignorar(chave: str) -> None:
    dados = carregar()
    dados[chave]["estado"] = IGNORADA
    salvar(dados)


def pendentes() -> list[tuple[str, dict]]:
    return sorted(((k, d) for k, d in carregar().items() if d["estado"] in (PENDENTE, ERRO)),
                  key=lambda kv: kv[1].get("criado", 0))
