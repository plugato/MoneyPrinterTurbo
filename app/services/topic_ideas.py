"""Ideias de temas para shorts de anime a partir do que está em alta no AniList.

1. `trending_anime()` busca os animes em alta agora (AniList, sort TRENDING_DESC).
2. `generate_ideas()` pede ao LLM configurado temas específicos com gancho,
   prontos para colar no campo "Tema do vídeo".
"""

import json
import re
import urllib.request

from loguru import logger

from app.services import llm

ANILIST_URL = "https://graphql.anilist.co"

_TRENDING_QUERY = """query($n:Int){Page(perPage:$n){media(type:ANIME,sort:TRENDING_DESC,isAdult:false){
 title{romaji english} genres status episodes seasonYear averageScore
 description(asHtml:false)}}}"""

_SEARCH_QUERY = """query($s:String){Page(perPage:1){media(search:$s,type:ANIME,sort:SEARCH_MATCH,isAdult:false){
 title{romaji english} genres status episodes seasonYear averageScore
 description(asHtml:false)}}}"""


def _anilist(query: str, variables: dict) -> list[dict]:
    req = urllib.request.Request(
        ANILIST_URL,
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)["data"]["Page"]["media"] or []


def _simplify(m: dict) -> dict:
    desc = re.sub(r"<[^>]+>", "", m.get("description") or "")
    desc = re.sub(r"\s+", " ", desc).strip()
    title = m.get("title") or {}
    return {
        "titulo": title.get("romaji") or title.get("english") or "",
        "titulo_en": title.get("english") or "",
        "generos": m.get("genres") or [],
        "status": m.get("status") or "",
        "ano": m.get("seasonYear"),
        "nota": m.get("averageScore"),
        "sinopse": desc[:400],
    }


def trending_anime(limit: int = 12) -> list[dict]:
    """Animes em alta agora no AniList."""
    return [_simplify(m) for m in _anilist(_TRENDING_QUERY, {"n": limit})]


def search_anime(name: str) -> list[dict]:
    return [_simplify(m) for m in _anilist(_SEARCH_QUERY, {"s": name})]


_LONG_RULES = """Crie {count} ideias de VÍDEO LONGO (8 a 12 minutos, horizontal) no estilo de ensaio investigativo
de anime que prende do começo ao fim (ex.: "O Rei Mago mentiu no episódio 20": 15 pistas que o anime
mostrou e quase ninguém percebeu, cada uma com episódio e minuto).
Regras:
- Cada ideia é sobre UM anime da lista.
- Precisa render 8 a 15 pontos concretos: pistas escondidas, foreshadowing, detalhes de cena, teorias
  com evidências, a história completa de um personagem/objeto/mistério, contradições, comparações.
- Os pontos devem poder ser MOSTRADOS com cenas dos episódios (diga episódios quando souber).
- Título-tema com mistério forte e específico; nada genérico ("10 curiosidades de X" é fraco).
- Só fatos reais e verificáveis; teoria da fandom é marcada como teoria.
- Escreva em {language}.

Responda APENAS com JSON válido, sem texto antes ou depois, neste formato:
[{{"anime": "título romaji exatamente como na lista", "tema": "tema do vídeo em uma frase", "gancho": "primeira frase do vídeo, até 12 palavras", "formato": "pistas|teoria|história completa|análise|comparação", "por_que": "por que prende por 10 minutos, em poucas palavras"}}]"""


def _build_prompt(
    animes: list[dict], count: int, language: str, focus: str, performance: str = "", avoid: list[str] | None = None,
    longo: bool = False, preferidos: list[str] | None = None,
) -> str:
    catalog = "\n".join(
        f"- {a['titulo']}"
        + (f" ({a['titulo_en']})" if a["titulo_en"] and a["titulo_en"] != a["titulo"] else "")
        + (" [PASSANDO AGORA]" if a["status"] == "RELEASING" else "")
        + f" | {', '.join(a['generos'][:4])} | {a['status']} | {a['sinopse'][:250]}"
        for a in animes
    )
    focus_line = f"\nFoco pedido pelo criador: {focus}\n" if focus else ""
    if performance:
        focus_line += f"\n{performance}\n"
    if avoid:
        focus_line += "\nTemas que o canal JÁ fez ou já tem na pauta (não repita nem faça variações próximas):\n" + "\n".join(f"- {t}" for t in avoid[:60]) + "\n"
    if preferidos and longo:
        focus_line += ("\nO canal tem os episódios destes animes em vídeo (dê preferência a eles, as cenas "
                       "ficam muito melhores): " + ", ".join(preferidos) + "\n")
    elif preferidos:
        from app.services import trechos_short

        linhas = []
        for nome in preferidos:
            try:
                linhas.append(f"- {nome}: aparecem nos clipes {trechos_short.resumo(nome) or '(vários)'}")
            except Exception:
                linhas.append(f"- {nome}")
        focus_line += ("\nOBRIGATÓRIO: TODAS as ideias devem ser destes animes, dos quais o canal tem clipes reais "
                       "(o vídeo é montado com cenas do próprio anime). Escolha temas que dá para ILUSTRAR com o que "
                       "aparece nos clipes: personagens e momentos listados abaixo. Não proponha tema centrado em "
                       "personagem ou arco que não aparece na lista.\n" + "\n".join(linhas) + "\n")
    if longo:
        rules = _LONG_RULES.format(count=count, language=language or "português do Brasil")
        return f"""Você é estrategista de um canal de YouTube de anime e sabe o que segura a audiência.

Animes disponíveis (AniList):
{catalog}
{focus_line}
{rules}"""
    return f"""Você é estrategista de um canal de YouTube Shorts/TikTok de anime e sabe o que viraliza.

Animes em alta agora (AniList):
{catalog}
{focus_line}
Crie {count} ideias de vídeo curto (25-35 s, um fato forte por vídeo) que tenham alta chance de viralizar.
Regras:
- Cada ideia é sobre UM anime da lista.
- Pelo menos metade das ideias deve ser de animes [PASSANDO AGORA]: tem gente
  procurando por eles todo dia, é o que tira o canal da bolha. Entre eles,
  prefira os que o público brasileiro mais conhece.
- No máximo 2 ideias do mesmo anime.
- Tema específico, nunca genérico: um detalhe escondido, teoria, comparação,
  momento marcante, curiosidade de produção, ligação com algo real (lenda, pessoa,
  lugar ou fato que inspirou), ranking curto, "você percebeu...?".
- Gancho: afirmação concreta e surpreendente que já entrega o assunto (nome do
  personagem + o detalhe), nunca uma pergunta vaga.
- Só fatos reais e verificáveis; nada inventado.
- Os vídeos do canal que mais passaram de 1.000 views (e engajaram mais) eram de dois tipos:
  (a) pergunta de escolha com ranking ou comparação, que faz o espectador tomar partido e
  comentar ("qual espada do Asta é a mais perigosa?", "quem é o mais forte dos três?",
  "Asta ou Yuno?"); (b) fato com emoção por trás, uma lenda real, uma morte, uma piada
  escondida que muda como se vê a cena. Pelo menos um terço das ideias deve ser do
  tipo (a), com "formato" ranking ou comparação e o vídeo terminando em uma pergunta
  de escolha que convide a comentar; pelo menos um terço do tipo (b).
  O gancho continua sendo uma afirmação concreta; a pergunta de escolha fica para o fim.
- Varie os formatos entre as ideias.
- Escreva em {language or "português do Brasil"}.

Responda APENAS com JSON válido, sem texto antes ou depois, neste formato:
[{{"anime": "título romaji exatamente como na lista", "tema": "tema do vídeo em uma frase", "gancho": "primeira frase do vídeo, até 12 palavras", "formato": "teoria|curiosidade|ranking|comparação|detalhe escondido|momento marcante|inspiração real", "por_que": "por que tende a viralizar, em poucas palavras"}}]"""


def _parse(text: str) -> list[dict]:
    text = llm._strip_code_fence(text or "").strip()
    match = re.search(r"\[.*\]", text, re.S)
    if not match:
        raise ValueError("o modelo não devolveu uma lista de ideias")
    data = json.loads(match.group(0))
    ideas = []
    for item in data:
        if isinstance(item, dict) and item.get("tema"):
            ideas.append({k: str(item.get(k) or "").strip() for k in
                          ("anime", "tema", "gancho", "formato", "por_que")})
    if not ideas:
        raise ValueError("nenhuma ideia válida na resposta")
    return ideas


def generate_ideas(
    count: int = 8,
    language: str = "pt-BR",
    focus: str = "",
    anime: str = "",
    app_config=None,
    performance: str = "",
    avoid: list[str] | None = None,
    longo: bool = False,
    preferidos: list[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Retorna (ideias, animes usados). Com `anime`, gera só para esse anime."""
    animes = search_anime(anime) if anime.strip() else trending_anime()
    if not anime.strip() and preferidos:
        # Animes com episódios na biblioteca entram no catálogo mesmo fora da lista de alta.
        have = {a["titulo"] for a in animes}
        for name in preferidos[:6]:
            try:
                extra = search_anime(name)[:1]
            except Exception:
                extra = []
            animes += [a for a in extra if a["titulo"] not in have]
    if not animes:
        raise ValueError(f"não achei \"{anime}\" no AniList" if anime else "AniList sem resultados")
    prompt = _build_prompt(animes, count, language, focus.strip(), performance, avoid, longo, preferidos)
    last_error = None
    for attempt in range(2):
        response = llm._generate_response(prompt=prompt, app_config=app_config)
        if isinstance(response, str) and response.startswith("Error: "):
            raise ValueError(response)
        try:
            return _parse(response), animes
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            logger.warning(f"topic_ideas: resposta inválida (tentativa {attempt + 1}): {exc}")
    raise ValueError(f"não consegui ler as ideias: {last_error}")
