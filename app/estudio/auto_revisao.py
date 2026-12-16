"""Auto-revisão: a LLM local (Ollama, com visão) dá nota ao vídeo pronto; nota boa publica sozinho.

Passa por três portas, e só aprova se passar em todas:
1. checagens de código: arquivo existe, duração e formato certos, áudio sem a instrução lida
   (trava_audio), sem tela preta, título e roteiro preenchidos;
2. a LLM local olha 6 quadros + roteiro + título e dá notas de 0 a 10 (imagem×narração, gancho,
   visual, clareza) e aponta defeitos graves (texto cortado, imagem quebrada, tela preta);
3. a média das notas precisa chegar a `auto_revisao_nota` (padrão 8) e nenhum defeito grave.

Se a LLM não responde, o vídeo fica em revisão: nunca se aprova sem avaliação.
Configuração em settings.json: `auto_revisao` (liga/desliga), `auto_revisao_nota`.
"""

import base64
import json
import os
import re
import subprocess
import tempfile
import urllib.request

from loguru import logger

from app.estudio import db, settings, trava_audio
from app.services import clipes_descritor

MODELO = "qwen3.5:4b"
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
        "- imagem_combina_com_fala: as imagens combinam com o assunto do roteiro (personagem/anime certo)?\n"
        "- gancho: a primeira frase do roteiro prende a atenção e já entrega o assunto?\n"
        "- visual: os quadros são nítidos, bem enquadrados, com legenda legível e sem cortes estranhos?\n"
        "- clareza: o roteiro é claro, correto e com final que convida a comentar?\n"
        "Marque defeitos graves só se aparecerem de verdade: texto_cortado, imagem_quebrada, tela_preta, "
        "conteudo_improprio, narracao_estranha (roteiro com instrução ou texto que não é narração).\n"
        'Responda SOMENTE com JSON: {"imagem_combina_com_fala":0,"gancho":0,"visual":0,"clareza":0,'
        '"defeitos":[],"motivo":"uma frase em português"}')
    body = {"model": MODELO, "stream": False, "think": False, "format": "json",
            "options": {"temperature": 0.1, "num_predict": 300},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(b).decode() for b in imgs]}]}
    req = urllib.request.Request(clipes_descritor._ollama_url() + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    resp = json.load(urllib.request.urlopen(req, timeout=600))
    txt = (resp.get("message") or {}).get("content", "")
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0)) if m else None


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
        except Exception as exc:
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
    res["notas"] = notas
    res["nota"] = round(sum(notas.values()) / len(notas), 1)
    res["defeitos"] = [d for d in (dados.get("defeitos") or []) if d in DEFEITOS]
    res["motivo"] = str(dados.get("motivo") or "")[:300]
    res["aprovado"] = res["nota"] >= res["minimo"] and not res["defeitos"] and min(notas.values()) >= 5
    return res


def revisar(item: dict) -> bool:
    """Avalia, grava o resultado em extra e aprova se a nota for boa. Retorna se aprovou."""
    res = avaliar(item)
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
