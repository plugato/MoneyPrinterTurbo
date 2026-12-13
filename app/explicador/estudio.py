"""Explicativo 3D dentro do Estúdio (lado do Docker).

Um item do Estúdio vira explicativo quando extra["tipo"] == "explicativo3d".
A configuração fica em extra["explicativo"]:
    roteiro    roteiro.json já aprovado na aba 🧊 (se faltar, o LLM escreve)
    notas      notas de pesquisa (vazio = Wikipédia)
    llm        "local" (Ollama) ou "principal" (LLM do projeto)
    voz        nome da voz ("" = a voz do canal)
    qualidade  "final" ou "rapida"
    musica     True/False

Etapas: roteiro → narração → plano → render no PC (renderizador) → montagem.
"""

import json
import os
import shutil
import time

from loguru import logger

from app.explicador import produzir, roteirista

TIPO = "explicativo3d"
BASE = os.path.join(produzir.PROJ, "storage", "explicador")
HEARTBEAT = os.path.join(BASE, "renderizador.heartbeat")
ESPERA_MAX = 6 * 3600


def is_explicativo(item: dict) -> bool:
    return (item.get("extra") or {}).get("tipo") == TIPO


def pasta_de(item: dict) -> str:
    return os.path.join(BASE, f"estudio-{item['id']}")


def renderizador_vivo(max_idade: float = 90) -> bool:
    try:
        return time.time() - float(open(HEARTBEAT).read().strip()) < max_idade
    except (OSError, ValueError):
        return False


def estado_render(item: dict) -> dict:
    try:
        with open(os.path.join(pasta_de(item), "render.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _abrir(path: str):
    """Pastas e arquivos graváveis pelo usuário do PC (o Docker roda como root)."""
    try:
        os.chmod(path, 0o777 if os.path.isdir(path) else 0o666)
    except OSError:
        pass


def _gravar(path: str, dados: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    _abrir(tmp)
    os.replace(tmp, path)


def limpar(item: dict, tudo: bool = False) -> None:
    """Apaga voz, quadros e vídeo (e o roteiro, se tudo=True) para refazer."""
    p = pasta_de(item)
    for nome in ("voz", "quadros", "tmp", "tmp_previa"):
        shutil.rmtree(os.path.join(p, nome), ignore_errors=True)
    for nome in ("tempos.json", "plano.json", "render.json", "final.mp4", "previa.mp4", "progresso.jpg"):
        if os.path.exists(os.path.join(p, nome)):
            os.remove(os.path.join(p, nome))
    if tudo and os.path.exists(os.path.join(p, "roteiro.json")):
        os.remove(os.path.join(p, "roteiro.json"))


def escrever_roteiro(tema: str, notas: str = "", llm: str = "local", pasta: str | None = None) -> dict:
    """Usado pela aba 🧊 para gerar o roteiro antes de mandar para produção."""
    from app.explicador import pesquisa
    if not notas.strip():
        notas = pesquisa.notas(tema)
    roteirista.PROVEDOR = llm
    destino = pasta or os.path.join(BASE, "_rascunhos", str(int(time.time())))
    os.makedirs(destino, exist_ok=True)
    rot = roteirista.escrever(destino, tema, notas)
    from app.estudio import bordao
    for c in rot.get("cenas") or []:  # bordão da Shion na fala do gancho (editável na tabela)
        if c.get("batida") == "gancho" and c.get("narracao"):
            c["narracao"] = bordao.aplicar(c["narracao"])
            break
    rot["notas"] = notas
    return rot


def _texto(rot: dict) -> str:
    return "\n".join(c["narracao"] for c in rot["cenas"])


def produce(item: dict) -> dict:
    from app.explicador import compor, narrar

    cfg = (item.get("extra") or {}).get("explicativo") or {}
    p = pasta_de(item)
    os.makedirs(os.path.join(p, "quadros"), exist_ok=True)
    _abrir(p)
    _abrir(os.path.join(p, "quadros"))

    # 1. roteiro (o da aba 🧊; se mudou desde a última vez, refaz voz e cenas)
    rot = cfg.get("roteiro")
    rot_path = os.path.join(p, "roteiro.json")
    antigo = json.load(open(rot_path, encoding="utf-8")) if os.path.isfile(rot_path) else None
    if not rot:
        rot = antigo or escrever_roteiro(item["tema"], cfg.get("notas", ""), cfg.get("llm", "local"), p)
    if antigo and antigo.get("cenas") != rot.get("cenas"):
        logger.info(f"explicativo #{item['id']}: roteiro mudou, refazendo voz e cenas")
        limpar(item)
        os.makedirs(os.path.join(p, "quadros"), exist_ok=True)
        _abrir(os.path.join(p, "quadros"))
    _gravar(rot_path, rot)

    # 2. narração (cada fala separada; o Whisper corta instrução lida em voz alta)
    if not os.path.isfile(os.path.join(p, "tempos.json")):
        logger.info(f"explicativo #{item['id']}: narrando")
        narrar.narrar(p, cfg.get("voz") or None)
    for root, dirs, files in os.walk(p):
        for n in dirs + files:
            _abrir(os.path.join(root, n))

    # 3. plano e pedido de render para o PC
    plano = produzir.planejar(p)
    _abrir(os.path.join(p, "plano.json"))
    job_path = os.path.join(p, "render.json")
    job = estado_render(item)
    if job.get("status") != "pronto" or not _quadros_ok(p, plano):
        job = {"status": "pedido", "pedido_em": time.time(), "item": item["id"],
               "qualidade": cfg.get("qualidade", "final"), "total": len(plano["tomadas"]), "feitas": 0}
        _gravar(job_path, job)
        logger.info(f"explicativo #{item['id']}: render pedido ao PC ({len(plano['tomadas'])} tomadas)")
        inicio = time.time()
        while True:
            time.sleep(15)
            job = estado_render(item)
            if job.get("status") == "pronto":
                break
            if job.get("status") == "erro":
                raise RuntimeError(f"render 3D falhou: {job.get('erro', '')}")
            if time.time() - inicio > 600 and not renderizador_vivo():
                raise RuntimeError("o renderizador 3D do PC não está rodando "
                                   "(systemctl --user start explicador-render)")
            if time.time() - inicio > ESPERA_MAX:
                raise RuntimeError("render 3D passou de 6 horas")

    # 4. montagem
    logger.info(f"explicativo #{item['id']}: montando")
    final = compor.compor(p, None if cfg.get("musica", True) else "", avatar=cfg.get("avatar", True))
    tags = rot.get("hashtags") or []
    return {
        "task_id": f"explicativo-{item['id']}",
        "video_path": final,
        "roteiro": _texto(rot),
        "titulo": rot.get("titulo") or item["tema"],
        "descricao": (rot.get("descricao") or "") + ("\n\n" + " ".join("#" + t for t in tags) if tags else ""),
        "tags": tags,
        "extra": {**(item.get("extra") or {}), "render": {k: job.get(k) for k in ("decorrido", "gpu")}},
    }


def _quadros_ok(p: str, plano: dict) -> bool:
    for tom in plano["tomadas"]:
        d = os.path.join(p, "quadros", tom["id"])
        n = int(round(tom["dur"] * 30))
        if not os.path.isdir(d) or len([f for f in os.listdir(d) if f.endswith(".jpg")]) < n:
            return False
    return True
