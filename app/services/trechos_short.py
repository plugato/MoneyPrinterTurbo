"""Cenas reais dos episódios nos shorts.

Se a biblioteca (aba 📼 Episódios, storage/episodios/<anime>/) tem episódios do
anime do vídeo, o editor escolhe as frases da narração que dá para MOSTRAR com
uma cena de episódio; a legenda do episódio acha o segundo exato e o trecho é
cortado em pé (1080x1920, sem áudio) no lugar da imagem parada.
Todas as cenas podem virar trecho; imagem parada só onde nenhum clipe serve.

Clipes avulsos (já cortados, ex.: baixados do animeclips.online) ficam em
storage/clipes/<anime>/. O editor escolhe pelo nome do arquivo (ou por um .txt
com o mesmo nome descrevendo a cena), então nomeie pelo que aparece:
"Luffy Gear 5 rindo.mp4", "Asta corta o feitiço.mp4". Clipes têm prioridade
sobre episódios (não precisam de legenda).
"""
from __future__ import annotations

import hashlib
import json
import os
import re

from loguru import logger

MAX_FRACAO = 1.0  # o usuário quer o vídeo feito de cenas reais; imagem só onde nenhum clipe serve
SIZE = (1080, 1920)


def _ligado() -> bool:
    from app.config import config

    return bool(config.app.get("estudio_trechos", True))


def clipes_root() -> str:
    from app.utils import utils

    d = os.path.join(utils.storage_dir("", create=True), "clipes")
    os.makedirs(d, exist_ok=True)
    return d


def _descricao(path: str) -> str:
    txt = os.path.splitext(path)[0] + ".txt"
    if os.path.isfile(txt):
        try:
            return open(txt, encoding="utf-8").read().strip()[:200]
        except OSError:
            pass
    nome = os.path.splitext(os.path.basename(path))[0]
    nome = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", nome)  # [grupo] (1080p)
    return re.sub(r"[_.\-]+", " ", nome).strip()


def clipes(anime: str) -> list[dict]:
    """Clipes avulsos do anime: [{"caminho", "descricao"}]."""
    from app.services import episodes

    # "Dandadan (DAN DA DAN)", "Sousou no Frieren (Frieren: Beyond Journey's End)": vale o nome
    # de fora e o de dentro dos parênteses; pasta cujo nome todo está no título também vale.
    variantes = [anime, re.sub(r"\([^)]*\)", " ", anime)] + re.findall(r"\(([^)]*)\)", anime)
    wants = [w for w in (episodes._tokens(v) for v in variantes) if w]
    melhor, nota = None, 0.0
    for pasta in os.listdir(clipes_root()):
        caminho = os.path.join(clipes_root(), pasta)
        have = episodes._tokens(pasta)
        if not os.path.isdir(caminho) or not have or not wants:
            continue
        s = max(max(len(w & have) / len(w | have), 0.9 if have <= w else 0.0) for w in wants)
        if s > nota:
            melhor, nota = caminho, s
    if not melhor or nota < 0.5:
        return []
    out = []
    for dirpath, _, files in os.walk(melhor):
        for f in sorted(files):
            if f.lower().endswith(episodes.VIDEO_EXTS):
                p = os.path.join(dirpath, f)
                out.append({"caminho": p, "descricao": _descricao(p),
                            "descrito": os.path.isfile(os.path.splitext(p)[0] + ".txt")})
    # clipe só com nome genérico ("Dandadan - S1E01 (37)") não ajuda o editor
    descritos = [c for c in out if c["descrito"]]
    return descritos or out


def _usar_clipes(plan: dict, task_dir: str, lista: list[dict], limite: int) -> int:
    from app.services import episodes, llm

    cenas = plan["cenas"]
    blocos = "\n".join(f"{k}: {c.get('fala', '')}" for k, c in enumerate(cenas))
    catalogo = "\n".join(f"{i}: {c['descricao']}" for i, c in enumerate(lista[:900]))
    prompt = f"""Você edita um YouTube Short sobre {plan.get('anime')}.
Narração, por cena (número: fala):
{blocos}

Clipes de anime disponíveis (número: o que mostra):
{catalogo}

Escolha um clipe para CADA cena, sem repetir clipe: de preferência o personagem e o momento
de que a frase fala; se nenhum mostrar isso, um clipe do mesmo personagem ou com o mesmo clima.
Só deixe uma cena sem clipe se nada no catálogo tiver relação com ela.
Responda APENAS com JSON: {{"número da cena": número do clipe}}  (ou {{}})"""
    try:
        resp = llm._generate_response(prompt=prompt) or ""
        m = re.search(r"\{.*\}", llm._strip_code_fence(resp), re.S)
        pick = json.loads(m.group(0)) if m else {}
    except Exception as exc:
        logger.warning(f"trechos: editor de clipes falhou: {exc}")
        return 0
    pasta = os.path.join(task_dir, "trechos")
    os.makedirs(pasta, exist_ok=True)
    usados, n = set(), 0
    for k, i in pick.items():
        try:
            k, i = int(k), int(i)
        except (TypeError, ValueError):
            continue
        if not (0 <= k < len(cenas)) or not (0 <= i < len(lista)) or i in usados or n >= limite:
            continue
        clip = lista[i]["caminho"]
        dur = max(1.0, cenas[k]["fim"] - cenas[k]["inicio"]) + 0.4
        try:
            inicio = max(0.0, (episodes.duration(clip) - dur) / 2)  # o meio do clipe costuma ser a ação
        except Exception:
            inicio = 0.0
        try:  # o meio, a menos que escureça: aí a janela clara mais perto dele
            from app.services import quadro_escuro
            clara = quadro_escuro.janela_clara(clip, dur)
            if clara is not None:
                inicio = clara
        except Exception as exc:
            logger.warning(f"trechos: brilho do clipe {os.path.basename(clip)} não medido: {exc}")
        out = os.path.join(pasta, hashlib.md5(f"{clip}|{dur:.2f}|{inicio:.2f}".encode()).hexdigest()[:14] + ".mp4")
        try:
            if not os.path.isfile(out):
                episodes.cut(clip, inicio, dur, out, SIZE)
            cenas[k]["trecho"] = out
            cenas[k]["trecho_clipe"] = os.path.basename(clip)
            usados.add(i)
            n += 1
        except Exception as exc:
            logger.warning(f"trechos: corte do clipe {os.path.basename(clip)} falhou: {exc}")
    logger.info(f"trechos: {n} cena(s) com clipe avulso")
    return n


def aplicar(plan: dict, task_dir: str) -> int:
    """Põe trechos de episódio em cenas do plano (campo "trecho"). Retorna quantos."""
    from app.services import episodes, llm

    anime = plan.get("anime") or ""
    if not _ligado() or not anime or not task_dir:
        return 0
    cenas = plan["cenas"]
    limite = max(1, int(len(cenas) * MAX_FRACAO))
    feitos = 0
    lista = clipes(anime)
    if lista:
        feitos = _usar_clipes(plan, task_dir, lista, limite)
    lib = episodes.find_anime(anime) or {}
    eps = sorted((lib.get("episodios") or {}).keys())
    if not eps or feitos >= limite:
        return feitos
    blocos = "\n".join(f"{k}: {c.get('fala', '')}" for k, c in enumerate(cenas) if not c.get("trecho"))
    prompt = f"""Você edita um YouTube Short sobre {anime}. Temos estes episódios em vídeo: {', '.join(map(str, eps))}.
Narração, por cena (número: fala):
{blocos}

Escolha as cenas cuja fala dá para MOSTRAR com um momento real desses episódios
(o personagem citado fazendo/dizendo exatamente aquilo). Só marque quando tiver certeza
do episódio; no máximo {limite - feitos} cenas.
Responda APENAS com JSON: {{"número da cena": {{"episodio": N, "minuto": M, "fala": "fala do personagem nesse momento ou -", "tela": "o que aparece"}}}}
Se nenhuma servir, responda {{}}."""
    try:
        resp = llm._generate_response(prompt=prompt) or ""
        m = re.search(r"\{.*\}", llm._strip_code_fence(resp), re.S)
        pedidos = json.loads(m.group(0)) if m else {}
    except Exception as exc:
        logger.warning(f"trechos: editor falhou: {exc}")
        return feitos
    pedidos = {int(k): v for k, v in pedidos.items() if str(k).isdigit() and int(k) < len(cenas)
               and isinstance(v, dict) and not cenas[int(k)].get("trecho")}
    if not pedidos:
        return feitos
    ordem = sorted(pedidos)
    found = locate_moments(anime, [{"momentos": [pedidos[k] for k in ordem]}])
    pasta = os.path.join(task_dir, "trechos")
    os.makedirs(pasta, exist_ok=True)
    n = 0
    for i, k in enumerate(ordem):
        mom = found.get(f"0.{i}")
        if not mom:
            continue
        dur = max(1.0, cenas[k]["fim"] - cenas[k]["inicio"]) + 0.4
        nome = hashlib.md5(f"{mom['arquivo']}|{mom['inicio']:.2f}|{dur:.2f}".encode()).hexdigest()[:14]
        out = os.path.join(pasta, f"{nome}.mp4")
        try:
            if not os.path.isfile(out):
                episodes.cut(mom["arquivo"], mom["inicio"], dur, out, SIZE)
            cenas[k]["trecho"] = out
            cenas[k]["trecho_ep"] = mom.get("episodio")
            n += 1
        except Exception as exc:
            logger.warning(f"trechos: corte falhou na cena {k}: {exc}")
    logger.info(f"trechos: {n} cena(s) do short com trecho de episódio")
    return feitos + n


def ask_json(prompt: str, kind: str = "{"):
    from app.services import llm

    pattern = r"\{.*\}" if kind == "{" else r"\[.*\]"
    last = None
    for _ in range(2):
        resp = llm._generate_response(prompt=prompt)
        if isinstance(resp, str) and resp.startswith("Error: "):
            last = resp
            continue
        m = re.search(pattern, llm._strip_code_fence(resp or ""), re.S)
        try:
            return json.loads(m.group(0)) if m else None
        except ValueError as exc:
            last = exc
    raise RuntimeError(f"resposta inválida do modelo: {last}")


def locate_moments(anime: str, secs: list[dict]) -> dict[str, dict]:
    """{id do momento: {arquivo, inicio, episodio}} para os episódios que temos."""
    from app.services import episodes

    lib = episodes.find_anime(anime)
    eps = (lib or {}).get("episodios") or {}
    wanted: dict[int, list[tuple[str, dict]]] = {}
    for si, s in enumerate(secs):
        for mi, m in enumerate(s["momentos"]):
            try:
                ep = int(m.get("episodio"))
            except (TypeError, ValueError):
                continue
            if ep in eps:
                wanted.setdefault(ep, []).append((f"{si}.{mi}", m))
    found = {}
    for ep, moms in wanted.items():
        path = eps[ep]
        subs, origem = episodes.subtitles(path)
        if not subs:
            for mid, m in moms:
                if m.get("minuto") is not None:
                    found[mid] = {"arquivo": path, "inicio": float(m["minuto"]) * 60, "episodio": ep, "aprox": True}
            continue
        lines = "\n".join(f"{i}: [{int(a // 60)}:{int(a % 60):02d}] {t}" for i, (a, _, t) in enumerate(subs))
        pedidos = "\n".join(
            f"{mid}: minuto ~{m.get('minuto')} | tela: {m.get('tela') or m.get('descricao') or ''} | fala: {m.get('fala') or '-'}"
            for mid, m in moms)
        try:
            pick = ask_json(f"""Legenda do episódio {ep} de {anime} (número: [mm:ss] fala):
{lines[:60000]}

Para cada momento abaixo, diga o número da linha da legenda em que ele acontece (a fala ou o que está
na tela, perto do minuto indicado). Use -1 se não achar.
{pedidos}

Responda APENAS com JSON: {{"id do momento": número da linha}}""") or {}
        except Exception as exc:
            logger.warning(f"longo: não localizei momentos do ep {ep}: {exc}")
            pick = {}
        for mid, m in moms:
            try:
                li = int(pick.get(mid, -1))
            except (TypeError, ValueError):
                li = -1
            if 0 <= li < len(subs):
                found[mid] = {"arquivo": path, "inicio": max(0.0, subs[li][0] - 0.4), "episodio": ep}
            elif m.get("minuto") is not None:
                found[mid] = {"arquivo": path, "inicio": float(m["minuto"]) * 60, "episodio": ep, "aprox": True}
        logger.info(f"longo: ep {ep} ({origem}): {sum(1 for mid, _ in moms if mid in found)}/{len(moms)} momentos")
    return found


_STOP = {"O", "A", "Os", "As", "Um", "Uma", "Ele", "Ela", "Em", "No", "Na", "De", "Do", "Da", "Com", "Close",
         "Plano", "Cena", "Clima", "Garota", "Garoto", "Homem", "Mulher", "Personagem", "Fundo", "Enquanto"}


def resumo(anime: str, n: int = 14) -> str:
    """Quem e o que mais aparece nos clipes do anime (dos .txt), para a pauta só propor
    temas que dá para ilustrar com eles."""
    from collections import Counter

    c = Counter()
    for clip in clipes(anime):
        for w in set(re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕ][\wáéíóúâêôãõç'-]{2,}", clip["descricao"])):
            if w not in _STOP:
                c[w] += 1
    return ", ".join(w for w, _ in c.most_common(n))
