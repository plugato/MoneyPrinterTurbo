"""Auto-revisão: o Qwen4 local (Strata, com visão; Ollama de reserva) dá nota ao vídeo pronto; nota boa publica sozinho.

Passa por três portas, e só aprova se passar em todas:
1. checagens de código: arquivo existe, duração e formato certos, áudio sem a instrução lida
   (trava_audio), sem tela preta, título e roteiro preenchidos;
2. a LLM local olha 6 quadros + roteiro + título e dá notas de 0 a 10 (imagem×narração, gancho,
   visual, clareza) e aponta defeitos graves (texto cortado, imagem quebrada, tela preta);
3. a média das notas precisa chegar a `auto_revisao_nota` (padrão 8) e nenhum defeito grave.

Se a LLM não responde, o vídeo fica em revisão: nunca se aprova sem avaliação.

Nota baixa não encerra: o revisor tenta consertar e reavalia, até `auto_revisao_tentativas` rodadas.
- imagens ruins/quebradas → o Qwen4 aponta as cenas erradas, o editor troca e o vídeo é remontado com a
  mesma voz; a versão só fica se a nota subir (senão volta a anterior);
- gancho/clareza/narração estranha → roteiro novo: o vídeo volta para a fila com as críticas (gasta uma
  narração; no máximo uma vez por vídeo, `auto_revisao_reescrever`);
- conteúdo impróprio ou conserto que não ajudou → fica para revisão manual;
- tema que os clipes não ilustram (muitas cenas com clipe sem relação com a fala) → nem chega ao juiz:
  fica para revisão manual com o motivo, porque trocar cena ou roteiro não cria o material que falta.
Configuração em settings.json: `auto_revisao` (liga/desliga), `auto_revisao_nota`, ver settings.py.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile

from loguru import logger

from app.estudio import db, llm_local, settings, trava_audio
from app.services import clipes_descritor

NOTA_PADRAO = 8.0
CRITERIOS = ("imagem_combina_com_fala", "gancho", "visual", "clareza")
DEFEITOS = ("texto_cortado", "imagem_quebrada", "tela_preta", "conteudo_improprio", "narracao_estranha")


def ligado() -> bool:
    return bool(settings.load().get("auto_revisao", True))


def nota_minima() -> float:
    try:
        return float(settings.load().get("auto_revisao_nota", NOTA_PADRAO))
    except (TypeError, ValueError):
        return NOTA_PADRAO


def _ffprobe(video: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", video],
                         capture_output=True, text=True, timeout=60).stdout
    d = json.loads(out or "{}")
    s = (d.get("streams") or [{}])[0]
    return {"w": int(s.get("width") or 0), "h": int(s.get("height") or 0),
            "dur": float((d.get("format") or {}).get("duration") or 0)}


def _tela_preta(video: str, dur: float) -> float:
    """Fração do vídeo em preto."""
    r = subprocess.run(["ffmpeg", "-i", video, "-vf", "blackdetect=d=0.4:pix_th=0.06", "-an", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=300)
    total = sum(float(x) for x in re.findall(r"black_duration:([\d.]+)", r.stderr))
    return total / dur if dur else 0.0


FORA_DO_TEMA_MAX = 0.4  # acima disto, a biblioteca de clipes não ilustra o tema


def _cobertura_do_tema(item: dict) -> str | None:
    """Se boa parte das cenas só tinha clipe sem relação com a fala (validado em producer.review_and_fix
    com relevancia.py), o tema não é coberto pela biblioteca: trocar cena ou roteiro não resolve."""
    equipe = (item.get("extra") or {}).get("equipe") or {}
    resumo = equipe.get("trechos_resumo") or {}
    cenas, fora = int(resumo.get("cenas") or 0), int(resumo.get("fora") or 0)
    if cenas and fora / cenas > FORA_DO_TEMA_MAX:
        return (f"o tema não é ilustrado pelos clipes: {fora} de {cenas} cenas só tinham clipe sem relação "
                f"com a fala (a biblioteca provavelmente não tem o que o roteiro cita)")
    return None


def _checagens(item: dict) -> list[str]:
    """Problemas objetivos; lista vazia = passou."""
    problemas = []
    video = item.get("video_path") or ""
    if not video or not os.path.isfile(video):
        return ["arquivo do vídeo não existe"]
    if not (item.get("titulo") or "").strip() or len((item.get("titulo") or "")) > 100:
        problemas.append("título vazio ou com mais de 100 caracteres")
    if len((item.get("roteiro") or "").split()) < 25:
        problemas.append("roteiro curto demais")
    cobertura = _cobertura_do_tema(item)
    if cobertura:
        problemas.append(cobertura)
    info = _ffprobe(video)
    if info["h"] <= info["w"]:
        problemas.append("não é vertical (só Shorts são avaliados)")
    if not 12 <= info["dur"] <= 90:
        problemas.append(f"duração fora do esperado ({info['dur']:.0f}s)")
    p = trava_audio.problema(video, item.get("roteiro") or "")
    if p:
        problemas.append(f"áudio: {p}")
    if info["dur"] and _tela_preta(video, info["dur"]) > 0.12:
        problemas.append("mais de 12% do vídeo em tela preta")
    return problemas


def _quadros(video: str, n: int = 6) -> list[bytes]:
    return clipes_descritor._quadros(video, n)


def _perguntar(item: dict, imgs: list[bytes]) -> dict | None:
    prompt = (
        "Você é o revisor de qualidade de um canal de Shorts de anime. Estes são 6 quadros, em ordem, de um vídeo "
        f"vertical de {item.get('anime') or 'anime'}.\n"
        f"TÍTULO: {item.get('titulo')}\nROTEIRO NARRADO: {(item.get('roteiro') or '')[:1200]}\n\n"
        "ESTILO DO CANAL (não é defeito): legenda de 1 a 3 palavras por vez em maiúsculas com uma palavra colorida, "
        "que acompanha a fala (por isso cada quadro mostra só um pedaço da frase); título grande no começo; avatar da "
        "narradora (garota de cabelo roxo) no canto; cenas reais do anime recortadas para vertical. Texto_cortado é só "
        "letra saindo da tela ou escondida.\n"
        "Dê notas de 0 a 10 (seja exigente; 8 = bom o bastante para publicar):\n"
        "- imagem_combina_com_fala: as imagens combinam com o assunto do roteiro? Ser do anime certo não basta: se o "
        "roteiro cita personagens, objetos ou golpes específicos e os quadros mostram só o protagonista genérico, "
        "capas ou cenas sem relação com eles, dê 5 ou menos.\n"
        "- gancho: a primeira frase do roteiro prende a atenção e já entrega o assunto?\n"
        "- visual: os quadros são nítidos, bem enquadrados, com legenda legível e sem cortes estranhos?\n"
        "- clareza: o roteiro é claro, correto e com final que convida a comentar?\n"
        "Marque defeitos graves só se aparecerem de verdade: texto_cortado, imagem_quebrada, tela_preta, "
        "conteudo_improprio, narracao_estranha (roteiro com instrução ou texto que não é narração).\n"
        'Responda SOMENTE com JSON: {"imagem_combina_com_fala":0,"gancho":0,"visual":0,"clareza":0,'
        '"defeitos":[],"motivo":"uma frase em português"}')
    resp = llm_local.chat(prompt, imgs, pensar=True, max_tokens=4000, temperatura=0.1, como_json=True)
    dados = llm_local.extrair_json(resp.texto)
    if dados is not None:
        dados["_juiz"] = resp.modelo
    return dados


def avaliar(item: dict) -> dict:
    """Retorna {aprovado, nota, motivo, notas, defeitos, problemas, avaliado}."""
    res = {"aprovado": False, "nota": 0.0, "motivo": "", "notas": {}, "defeitos": [], "problemas": [],
           "avaliado": False, "minimo": nota_minima()}
    res["problemas"] = _checagens(item)
    if res["problemas"]:
        res["motivo"] = "; ".join(res["problemas"])
        return res
    dados = None
    for _ in range(2):
        try:
            imgs = _quadros(item["video_path"])
            if imgs:
                dados = _perguntar(item, imgs)
            if dados:
                break
        except (llm_local.Indisponivel, OSError, ValueError) as exc:
            logger.warning(f"auto-revisão #{item['id']}: LLM falhou: {exc}")
    if not dados:
        res["motivo"] = "a LLM local não respondeu; fica para revisão manual"
        return res
    notas = {}
    for c in CRITERIOS:
        try:
            notas[c] = max(0.0, min(10.0, float(dados.get(c))))
        except (TypeError, ValueError):
            res["motivo"] = f"resposta da LLM sem a nota '{c}'"
            return res
    res["avaliado"] = True
    res["juiz"] = dados.get("_juiz", "")
    res["notas"] = notas
    res["nota"] = round(sum(notas.values()) / len(notas), 1)
    res["defeitos"] = [d for d in (dados.get("defeitos") or []) if d in DEFEITOS]
    res["motivo"] = str(dados.get("motivo") or "")[:300]
    res["aprovado"] = res["nota"] >= res["minimo"] and not res["defeitos"] and min(notas.values()) >= 5
    return res


def _max_rodadas() -> int:
    try:
        return max(0, int(settings.load().get("auto_revisao_tentativas", 2)))
    except (TypeError, ValueError):
        return 2


def _notas_para_roteiro(res: dict) -> str:
    fracos = [f"{c.replace('_', ' ')}: {n:g}/10" for c, n in res["notas"].items() if n < res["minimo"]]
    partes = [f"notas baixas: {', '.join(fracos)}" if fracos else "", res.get("motivo") or "",
              f"defeitos: {', '.join(res['defeitos'])}" if res["defeitos"] else ""]
    return " | ".join(p for p in partes if p)[:600]


def _escolher_acao(res: dict, item: dict, feitas: set) -> str | None:
    """'cenas' (remonta com imagens melhores) ou 'roteiro' (volta à fila com roteiro novo)."""
    d = set(res["defeitos"])
    if "conteudo_improprio" in d:
        return None  # decisão humana
    if res["nota"] >= res["minimo"] and not d & {"imagem_quebrada", "tela_preta", "narracao_estranha"}:
        return None  # o que sobrou (texto cortado) não se resolve trocando cena nem roteiro
    pior = min(CRITERIOS, key=lambda c: res["notas"][c])
    candidatas = (["roteiro"] if "narracao_estranha" in d else []) + (
        ["cenas"] if d & {"imagem_quebrada", "tela_preta"} else [])
    candidatas += ["cenas", "roteiro"] if pior in ("imagem_combina_com_fala", "visual") else ["roteiro", "cenas"]
    extra = item.get("extra") or {}
    for acao in candidatas:
        if acao in feitas:
            continue
        if acao == "roteiro" and (not settings.load().get("auto_revisao_reescrever", True)
                                  or int(extra.get("reescritas") or 0) >= 1):
            continue
        return acao
    return None


def _ask_local(prompt: str, folhas: list[str]) -> str:
    imgs = []
    for caminho in folhas:
        with open(caminho, "rb") as fh:
            imgs.append(fh.read())
    return llm_local.chat(prompt, imgs, pensar=True, max_tokens=4000, temperatura=0.1).texto


def _trocar_cenas(item: dict):
    """O Qwen4 revisa as cenas e o editor troca as erradas. Retorna (mudou, desfazer)."""
    from app.estudio import producer
    from app.services import scene_matcher

    video = item["video_path"]
    task_dir = os.path.dirname(video)
    plano = scene_matcher.load_plan(task_dir)
    if not plano or not item.get("task_id"):
        return False, None
    backup = video + ".pre-melhoria"
    shutil.copyfile(video, backup)

    def desfazer():
        if os.path.isfile(backup):
            os.replace(backup, video)
        scene_matcher.save_plan(task_dir, plano)

    try:
        equipe = producer.review_and_fix(item["task_id"], producer.build_params(item), video, ask=_ask_local)
        if not equipe.get("correcoes"):
            os.remove(backup)
            return False, None
        producer._com_shion(video)  # a remontagem sai sem a narradora
        return True, desfazer
    except Exception as exc:
        logger.warning(f"auto-revisão #{item['id']}: troca de cenas falhou: {exc}")
        desfazer()
        return False, None


def _pedir_roteiro_novo(item: dict, res: dict, historico: list) -> None:
    extra = {k: v for k, v in (item.get("extra") or {}).items() if k != "auto_revisao"}
    extra.update(notas_revisor=_notas_para_roteiro(res), reescritas=int(extra.get("reescritas") or 0) + 1,
                 auto_revisao_anterior={"nota": res["nota"], "motivo": res["motivo"], "rodadas": historico})
    db.update(item["id"], status=db.STATUS_FILA, extra=extra)
    logger.info(f"auto-revisão: #{item['id']} nota {res['nota']} → volta à fila com roteiro novo")


def revisar(item: dict) -> bool:
    """Avalia; com nota baixa tenta consertar e reavalia. Grava o resultado em extra e aprova se a
    nota for boa. Retorna se aprovou."""
    res = avaliar(item)
    historico, feitas = [], set()
    for _ in range(_max_rodadas()):
        if res["aprovado"] or not res["avaliado"]:
            break
        acao = _escolher_acao(res, item, feitas)
        if not acao:
            break
        feitas.add(acao)
        if acao == "roteiro":
            historico.append({"acao": acao, "nota_antes": res["nota"]})
            _pedir_roteiro_novo(item, res, historico)
            return False
        mudou, desfazer = _trocar_cenas(item)
        rodada = {"acao": acao, "nota_antes": res["nota"], "mudou": mudou}
        historico.append(rodada)
        if not mudou:
            continue
        novo = avaliar(item)
        rodada["nota_depois"] = novo["nota"]
        if novo["avaliado"] and (novo["aprovado"] or novo["nota"] > res["nota"]):
            rodada["mantida"] = True
            res = novo
        else:
            rodada["mantida"] = False
            desfazer()
    if historico:
        res["rodadas"] = historico
    extra = {**(item.get("extra") or {}), "auto_revisao": res}
    if res["aprovado"]:
        db.update(item["id"], status=db.STATUS_APROVADO, extra=extra)
        logger.success(f"auto-revisão: #{item['id']} nota {res['nota']} → aprovado ({res['motivo']})")
    else:
        db.update(item["id"], extra=extra)
        logger.info(f"auto-revisão: #{item['id']} nota {res['nota']} → fica em revisão "
                    f"({res['motivo'] or res['defeitos']})")
    return res["aprovado"]


def varrer(limite: int = 1) -> int:
    """Avalia os vídeos em revisão que ainda não foram avaliados (pega o que já estava parado)."""
    if not ligado():
        return 0
    n = 0
    for item in db.list_by_status(db.STATUS_REVISAO):
        if n >= limite:
            break
        if (item.get("extra") or {}).get("auto_revisao"):
            continue
        revisar(item)
        n += 1
    return n
