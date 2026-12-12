"""Roteirista local: o LLM do Ollama escreve o roteiro e escolhe as tomadas 3D.

    python3 -m app.explicador.roteirista <pasta> "<tema>" [arquivo_notas.txt]

Grava <pasta>/roteiro.json no formato usado por narrar/render/compor:
{"titulo", "descricao", "hashtags", "cenas": [{"id", "narracao", "tomadas": [...]}]}
"""

import json
import os
import re
import sys
import urllib.request

# No Docker, o Ollama do PC é alcançado pela ponte do compose (ollama-bridge).
OLLAMA = os.environ.get("OLLAMA_URL") or (
    "http://172.20.0.1:11434" if os.path.exists("/.dockerenv") else "http://127.0.0.1:11434")
# "local" = Ollama (qwen); "principal" = o LLM configurado no projeto (Opus via claude_code).
PROVEDOR = os.environ.get("EXPLICADOR_PROVEDOR", "local")
MODEL = os.environ.get("EXPLICADOR_LLM", "qwen3.5:4b")  # direção (JSON)
MODEL_TEXTO = os.environ.get("EXPLICADOR_LLM_TEXTO", "qwen3-8b-32k")  # texto, com raciocínio

CATALOGO = {
    "estilhaco": "vidraça estilhaçando em câmera lenta revelando um título (ótimo para o gancho). params: texto",
    "chuva": "objetos caindo do alto e se empilhando no chão. params: objeto (cacos|seixos|caixas), texto",
    "rota": "navio cargueiro no mar ao pôr do sol indo de um lugar a outro. params: origem, destino",
    "caixa_cai": "caixa de madeira antiga despenca no chão em close. params: texto",
    "macro_madeira": "close de tábuas de madeira nobre com luz passando. params: texto",
    "movel": "uma caixa se desmancha em tábuas e vira um móvel de luxo. params: texto",
    "despejo": "caixa pendurada no navio despeja cacos de vidro no mar. params: texto",
    "carimbo": "documentos numa mesa e um carimbo bate com força. params: texto (LENDA, MITO, FATO, FALSO...), cor (vermelho|verde)",
    "praia": "praia real coberta de vidro do mar polido, ao pôr do sol. params: texto",
    "pergunta": "grande ponto de interrogação de vidro girando, para fechar com pergunta. params: texto",
}

BATIDAS = [
    ("gancho", "afirmação chocante e curta que prende em 2 segundos (8 a 14 palavras)"),
    ("contexto", "de onde vem a história, quem, quando (14 a 20 palavras)"),
    ("detalhe", "o detalhe estranho que deixa tudo mais intrigante (14 a 20 palavras)"),
    ("virada", "o segredo/explicação surpreendente da história (14 a 20 palavras)"),
    ("consequencia", "o que teria acontecido depois, algo visual (14 a 20 palavras)"),
    ("checagem", "a verdade: o que as fontes dizem, se é fato, lenda ou exagero (14 a 20 palavras)"),
    ("o_que_e_real", "o que existe de real por trás disso (14 a 20 palavras)"),
    ("pergunta", "pergunta curta para o público comentar (6 a 12 palavras)"),
]

SCHEMA = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "descricao": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "falas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "batida": {"type": "string", "enum": [b for b, _ in BATIDAS]},
                    "texto": {"type": "string"},
                    "tomadas": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "tipo": {"type": "string", "enum": list(CATALOGO)},
                                "texto": {"type": "string"},
                                "origem": {"type": "string"},
                                "destino": {"type": "string"},
                                "objeto": {"type": "string", "enum": ["cacos", "seixos", "caixas"]},
                                "cor": {"type": "string", "enum": ["vermelho", "verde"]},
                            },
                            "required": ["tipo", "texto"],
                        },
                    },
                },
                "required": ["texto", "tomadas"],
            },
        },
    },
    "required": ["titulo", "descricao", "hashtags", "falas"],
}

EXEMPLO = """Exemplo de estilo (outro tema, só para referência de ritmo e tamanho):
gancho: "Existe um lago na Tanzânia que transforma animais em estátuas de pedra."
contexto: "Ele se chama Natron, e o fotógrafo Nick Brandt encontrou pássaros petrificados nas margens em dois mil e treze."
detalhe: "Os corpos pareciam esculpidos, com penas e bicos perfeitos, como se tivessem congelado no meio do voo."
virada: "O segredo é a água: ela é tão alcalina que chega a pH dez e meio e queima a pele."
consequencia: "Quando um animal morre ali, os minerais secam por cima do corpo e preservam tudo como uma múmia."
checagem: "Mas o lago não petrifica ninguém na hora. As fotos mostram animais que morreram e secaram com o tempo."
o_que_e_real: "E mesmo assim, milhões de flamingos fazem ninho ali, porque nenhum predador consegue chegar perto."
pergunta: "Você teria coragem de chegar perto desse lago?"
"""

PROMPT = """Você é roteirista de Shorts de curiosidades em português do Brasil, com narração envolvente.

TEMA: {tema}

NOTAS DE PESQUISA (fonte da verdade; não invente fatos fora delas):
{notas}

{exemplo}
Escreva uma fala para cada batida abaixo, nesta ordem:
{batidas}

Regras:
- Linguagem falada, frases curtas e diretas, suspense crescente; segure a revelação para a batida "checagem".
- Sem emojis, sem "olá pessoal", sem "neste vídeo". Números por extenso.
- Seja honesto com o que as notas dizem (se é lenda, diga que é lenda).
- Cada fala tem 1 ou 2 tomadas 3D, escolhidas SÓ deste catálogo:
{catalogo}
- "texto" da tomada é o letreiro 3D: 1 a 3 palavras em MAIÚSCULAS que reforçam a fala.
- Gancho usa "estilhaco"; pergunta usa "pergunta"; checagem usa "carimbo" (texto LENDA, MITO, FATO ou EXAGERO).
- Não repita a mesma tomada em falas seguidas.
Também devolva: titulo (até 60 caracteres, curioso, pode terminar com 1 emoji), descricao (2 frases + aviso se for lenda), hashtags (5, sem #).
Responda só com o JSON."""


def _principal(prompt: str) -> str:
    from app.services import llm
    out = llm._generate_response(prompt)
    if not out or str(out).startswith("Error"):
        raise RuntimeError(f"LLM principal falhou: {str(out)[:200]}")
    return re.sub(r"<think>.*?</think>", "", str(out), flags=re.S).strip()


def _json_de(txt: str) -> dict:
    txt = re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M).strip()
    i, j = txt.find("{"), txt.rfind("}")
    return json.loads(txt[i:j + 1])


def _chat(prompt: str, temperature=0.7, schema: dict | None = None) -> dict:
    schema = schema or SCHEMA
    if PROVEDOR == "principal":
        return _json_de(_principal(prompt + "\n\nResponda SOMENTE com um JSON válido neste esquema:\n"
                                   + json.dumps(schema, ensure_ascii=False)))
    body = {
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": temperature, "num_ctx": 12288, "num_predict": 3000},
    }
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        out = json.loads(r.read())
    txt = out["message"]["content"]
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
    return json.loads(txt)


def _problemas(r: dict) -> list[str]:
    erros = []
    falas = r.get("falas") or []
    if len(falas) != len(BATIDAS):
        erros.append(f"tem {len(falas)} falas; precisa de exatamente {len(BATIDAS)}, uma por batida")
    total = sum(len(f.get("texto", "").split()) for f in falas)
    if not 100 <= total <= 170:
        erros.append(f"tem {total} palavras no total; precisa de 110 a 150 (escreva falas mais completas)")
    for i, f in enumerate(falas):
        n = len(f.get("texto", "").split())
        if n > 26:
            erros.append(f"fala {i + 1} tem {n} palavras (máx. 20)")
        if i not in (0, len(falas) - 1) and n < 10:
            erros.append(f"fala {i + 1} ({f.get('batida')}) tem só {n} palavras; precisa de 14 a 20")
        if not f.get("tomadas"):
            erros.append(f"fala {i + 1} sem tomadas")
    if falas and "?" not in falas[-1].get("texto", ""):
        erros.append("a última fala precisa terminar com uma pergunta ao público")
    return erros


def _limpo(t: str) -> str:
    t = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if t.isupper():
        t = t.capitalize()
    return t


def _normalizar(r: dict) -> dict:
    cenas = []
    prev = None
    for i, f in enumerate(r["falas"]):
        tomadas = []
        for t in (f.get("tomadas") or [])[:2]:
            tipo = t.get("tipo") if t.get("tipo") in CATALOGO else "chuva"
            item = {"tipo": tipo, "texto": " ".join((t.get("texto") or "").split()[:3]).upper()}
            for k in ("origem", "destino", "objeto"):
                if t.get(k):
                    item[k] = t[k].upper() if k != "objeto" else t[k]
            if tipo == "carimbo":
                item["cor"] = [0.15, 0.75, 0.2] if t.get("cor") == "verde" else [0.9, 0.06, 0.04]
                item["texto"] = item["texto"] or "LENDA"
            if tipo == "rota" and not (item.get("origem") or item.get("destino")):
                item["destino"] = item["texto"]
            tomadas.append(item)
        if not tomadas:
            tomadas = [{"tipo": "chuva", "texto": ""}]
        if prev and tomadas[0]["tipo"] == prev and len(tomadas) == 1 and tomadas[0]["tipo"] != "pergunta":
            pass  # repetição tolerada; a câmera e o texto mudam
        prev = tomadas[-1]["tipo"]
        cenas.append({"id": f"f{i + 1:02d}", "narracao": _limpo(f["texto"]), "tomadas": tomadas})
    if cenas and cenas[-1]["tomadas"][-1]["tipo"] != "pergunta":
        cenas[-1]["tomadas"].append({"tipo": "pergunta", "texto": "E VOCÊ?"})
        cenas[-1]["tomadas"] = cenas[-1]["tomadas"][-2:]
    return {
        "titulo": r.get("titulo", "").strip(),
        "descricao": r.get("descricao", "").strip(),
        "hashtags": [h.strip().lstrip("#").replace(" ", "") for h in r.get("hashtags", [])][:6],
        "cenas": cenas,
    }


PROMPT_TEXTO = """Você é roteirista de Shorts de curiosidades em português do Brasil.
TEMA: {tema}
NOTAS DE PESQUISA (fonte da verdade; não invente fatos fora delas):
{notas}

{exemplo}
Escreva uma fala para cada batida, no formato "batida: fala", uma por linha, respeitando o número de palavras:
{batidas}

Regras: português correto, linguagem falada, frases com ritmo, suspense crescente, sem emojis,
não invente números, datas, valores nem lugares que não estejam nas notas, segure a revelação para "checagem" e seja honesto com as notas.{correcao}"""

PROMPT_TOMADAS = """Você é diretor de um vídeo vertical com cenas 3D prontas. Para cada fala numerada,
escolha 1 ou 2 tomadas SÓ deste catálogo:
{catalogo}

Falas:
{falas}

Regras:
- falas com 14 palavras ou mais usam 2 tomadas; as outras usam 1.
- "texto" é o letreiro 3D na tela: 1 a 3 palavras em MAIÚSCULAS que reforçam a fala.
- fala 1 usa "estilhaco"; a fala de checagem usa "carimbo" (texto LENDA, MITO, FATO ou EXAGERO); a última usa "pergunta".
- não repita a mesma tomada em falas seguidas; combine a imagem com o que está sendo dito.
Também devolva titulo (até 60 caracteres, curioso, pode terminar com 1 emoji), descricao (2 frases + aviso se for lenda)
e hashtags (5, sem #). Responda só com o JSON, com "falas" na mesma ordem, cada uma com "texto" igual ao original."""


def _plain(prompt: str, temperature=0.7, model: str | None = None, think: bool = False) -> str:
    if PROVEDOR == "principal":
        return _principal(prompt)
    body = {"model": model or MODEL, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": think,
            "options": {"temperature": temperature, "num_ctx": 8192}}
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        txt = json.loads(r.read())["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()


def _falas(txt: str) -> list[tuple[str, str]]:
    out = []
    nomes = [b for b, _ in BATIDAS]
    for line in txt.splitlines():
        m = re.match(r"^\W*([a-z_ç ]+?)\W*:\s*(.+)$", line.strip(), re.I)
        if not m:
            continue
        b = m.group(1).strip().lower().replace(" ", "_")
        if b in nomes and b not in [x for x, _ in out]:
            out.append((b, _limpo(m.group(2).strip().strip('"'))))
    return out


NUMEROS = r"\b(mil|milh[õo]es|bilh[õo]es|d[óo]lares|reais|rublos|ienes|s[ée]culo|anos? (?:de )?(?:mil|dois|um)|\d+)\b"


def _erros_texto(falas: list[tuple[str, str]], notas: str = "") -> list[str]:
    erros = []
    base = notas.lower()
    for b, f in falas:
        for m in re.finditer(NUMEROS, f.lower()):
            if m.group(0) not in base:
                erros.append(f'"{b}" inventou "{m.group(0)}", que não está nas notas; tire números e valores inventados')
    if len(falas) != len(BATIDAS):
        faltam = [b for b, _ in BATIDAS if b not in [x for x, _ in falas]]
        erros.append(f"faltaram as batidas {faltam}")
    total = sum(len(f.split()) for _, f in falas)
    if total < 105:
        erros.append(f"o total ficou com {total} palavras; precisa de 115 a 150, então escreva falas mais completas")
    antes = True
    for b, f in falas:
        if b == "checagem":
            antes = False
        if antes and b != "contexto" and re.search(r"\b(mito|folcl|comprova|boato|n[ãa]o h[áa] prova)", f, re.I):
            erros.append(f'"{b}" já revela que é lenda/mito; conte a história como se fosse verdade até a checagem')
        n = len(f.split())
        if b not in ("gancho", "pergunta") and n < 12:
            erros.append(f'"{b}" tem só {n} palavras; precisa de 14 a 20')
        if n > 24:
            erros.append(f'"{b}" tem {n} palavras; máximo 20')
    return erros


PROMPT_REVISAO = """Revise a ortografia, a gramática e a concordância destas falas em português do Brasil.
Corrija palavras erradas ou inventadas, sem mudar o sentido nem o tamanho. Troque palavras estranhas por palavras
comuns do dia a dia. Devolva no mesmo formato "batida: fala", uma por linha, e nada mais.

{falas}"""

PISTAS = [  # (tomada, palavras que combinam com ela)
    ("praia", r"praia|areia|polid|ondas"),
    ("despejo", r"\bmar\b|oceano|jogav|descart|despej"),
    ("rota", r"navio|comérci|export|import|urss|uni[aã]o sovi|rússia|viag|porto|carga"),
    ("movel", r"móve|mobíli|luxo|armári|fabric"),
    ("macro_madeira", r"madeira|cedro|tábua"),
    ("caixa_cai", r"caixa|caixot|embala|pacote"),
    ("chuva", r"tonelad|montanh|cacos|vidro"),
    ("carimbo", r"lenda|mito|prova|comprova|registro|verdade|fato|boato"),
    ("pergunta", r"\?$"),
]


def _dirigir(cenas: list[dict]) -> None:
    """Corrige escolhas do LLM que não têm nada a ver com a fala e garante o
    formato: estilhaço no gancho, um só carimbo (na checagem), pergunta no fim."""
    carimbo_usado = False
    prev = None
    for i, c in enumerate(cenas):
        fala = c["narracao"].lower()
        boas = [t for t, rx in PISTAS if re.search(rx, fala)]
        novas = []
        ultima = i == len(cenas) - 1
        for t in c["tomadas"]:
            tipo = t["tipo"]
            if tipo in [x["tipo"] for x in novas] or (tipo == "pergunta" and not ultima) or (
                    tipo == "estilhaco" and i != 0):
                tipo = None
            elif tipo == "carimbo" and (carimbo_usado or c.get("batida") != "checagem"):
                tipo = None
            elif tipo not in boas and tipo not in ("estilhaco", "pergunta") and boas:
                tipo = None
            if tipo is None:
                tipo = next((b for b in boas if b not in ("carimbo", "pergunta") and b != prev
                             and b not in [x["tipo"] for x in novas]), None)
                if tipo is None:
                    continue
                t = {**t, "tipo": tipo}
            if tipo == "carimbo":
                carimbo_usado = True
            novas.append(t)
        if i == 0 and (not novas or novas[0]["tipo"] != "estilhaco"):
            novas = [{"tipo": "estilhaco", "texto": (novas[0]["texto"] if novas else "")}] + novas[:1]
        if c.get("batida") == "checagem" and not any(t["tipo"] == "carimbo" for t in novas) and not carimbo_usado:
            novas = [{"tipo": "carimbo", "texto": "LENDA", "cor": [0.9, 0.06, 0.04]}] + novas[:1]
            carimbo_usado = True
        if ultima:
            novas = [t for t in novas if t["tipo"] != "pergunta"][:1] + [
                next((t for t in c["tomadas"] if t["tipo"] == "pergunta"), {"tipo": "pergunta", "texto": "E VOCÊ?"})]
        if not novas:
            novas = [{"tipo": next((b for b in boas if b != prev), "chuva"), "texto": ""}]
        for t in novas:
            if t["tipo"] == "carimbo":
                t.setdefault("cor", [0.9, 0.06, 0.04])
                if t.get("texto") not in ("LENDA", "MITO", "FATO", "EXAGERO", "FALSO", "VERDADE"):
                    t["texto"] = "LENDA"
            if t["tipo"] == "chuva":
                t.setdefault("objeto", "cacos")
        c["tomadas"] = novas[:2]
        prev = c["tomadas"][-1]["tipo"]


def escrever(pasta: str, tema: str, notas: str = "", tentativas: int = 3) -> dict:
    catalogo = "\n".join(f"  - {k}: {v}" for k, v in CATALOGO.items())
    batidas = "\n".join(f"{b}: {d}" for b, d in BATIDAS)
    melhor: tuple[int, list] | None = None
    erros: list[str] = []
    for k in range(tentativas):
        correcao = ("\n\nNa versão anterior: " + "; ".join(erros) + ". Corrija.") if erros else ""
        falas = _falas(_plain(PROMPT_TEXTO.format(tema=tema, notas=notas.strip() or "(sem notas)", exemplo=EXEMPLO,
                                                  batidas=batidas, correcao=correcao),
                              model=MODEL_TEXTO, think=True))
        erros = _erros_texto(falas, notas)
        print(f"texto, tentativa {k + 1}: {'ok' if not erros else erros}")
        peso = sum(5 if "inventou" in e else 1 for e in erros)
        if melhor is None or peso < melhor[0]:
            melhor = (peso, falas)
        if not erros:
            break
    falas = melhor[1] if melhor else []
    revisadas = _falas(_plain(PROMPT_REVISAO.format(falas="\n".join(f"{b}: {f}" for b, f in falas)), 0.2))
    if len(revisadas) == len(falas) and all(
            abs(len(a[1].split()) - len(b[1].split())) <= 4 for a, b in zip(falas, revisadas)):
        for (b, f), (_, g) in zip(falas, revisadas):
            if f != g:
                print(f"revisão: {f!r} -> {g!r}")
        falas = revisadas
    numeradas = "\n".join(f"{i + 1}. ({b}) {f}" for i, (b, f) in enumerate(falas))
    r = _chat(PROMPT_TOMADAS.format(catalogo=catalogo, falas=numeradas), temperature=0.4)
    dirigidas = r.get("falas") or []
    juntas = []
    for i, (b, f) in enumerate(falas):
        tom = dirigidas[i].get("tomadas") if i < len(dirigidas) else None
        juntas.append({"batida": b, "texto": f, "tomadas": tom or []})
    r["falas"] = juntas
    rot = _normalizar(r)
    for c, (b, _) in zip(rot["cenas"], falas):
        c["batida"] = b
    _dirigir(rot["cenas"])
    rot["tema"] = tema
    rot["llm"] = {"texto": MODEL_TEXTO, "direcao": MODEL} if PROVEDOR == "local" else {"principal": True}
    os.makedirs(pasta, exist_ok=True)
    json.dump(rot, open(os.path.join(pasta, "roteiro.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return rot


SCHEMA_TEMAS = {
    "type": "object",
    "properties": {"temas": {"type": "array", "items": {"type": "object", "properties": {
        "tema": {"type": "string"}, "gancho": {"type": "string"}, "por_que": {"type": "string"},
        "verdade": {"type": "string", "enum": ["fato", "lenda", "misto"]}},
        "required": ["tema", "gancho", "por_que", "verdade"]}}},
    "required": ["temas"],
}


def sugerir_temas(nicho: str = "", n: int = 8, evitar: list[str] | None = None) -> list[dict]:
    """Ideias de curiosidades (qualquer assunto) que rendem bem num explicativo 3D."""
    cat = ", ".join(CATALOGO)
    prompt = (f"Sugira {n} temas de Shorts de curiosidades em português do Brasil"
              + (f" sobre: {nicho}" if nicho else " (assuntos variados: história, ciência, natureza, lendas, "
                 "economia, engenharia)") + ".\n"
              "Prefira histórias com reviravolta, fatos que parecem mentira e lendas virais que dá para checar. "
              f"O vídeo é feito com cenas 3D destes tipos: {cat}; prefira temas que combinem com objetos, "
              "materiais, navios, mar, praias, madeira, vidro ou documentos.\n"
              "Para cada tema: tema (a pergunta ou afirmação curta), gancho (primeira frase do vídeo, até 14 palavras), "
              "por_que (por que prende a atenção) e verdade (fato, lenda ou misto).")
    if evitar:
        prompt += "\nNão repita estes temas: " + "; ".join(evitar[:40])
    r = _chat(prompt, temperature=0.9, schema=SCHEMA_TEMAS)
    return [t for t in r.get("temas", []) if t.get("tema")][:n]


if __name__ == "__main__":
    notas = open(sys.argv[3], encoding="utf-8").read() if len(sys.argv) > 3 else ""
    r = escrever(sys.argv[1], sys.argv[2], notas)
    print(json.dumps(r, ensure_ascii=False, indent=1))
