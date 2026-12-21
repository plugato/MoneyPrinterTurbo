"""Cliente do LLM local do PC para o Estúdio: Qwen4 servido pelo Strata (API OpenAI, com visão).

O Strata escuta em 127.0.0.1:8082; os contêineres chegam nele pela `strata-bridge` do compose
(172.20.0.1:8082). Se o Strata estiver fora, cai para o Ollama (qwen3.5:4b, também com visão),
a menos que `llm_local_ollama` esteja desligado. Sem nenhum dos dois, levanta `Indisponivel`:
quem chama decide o que fazer (a auto-revisão, por exemplo, nunca aprova sem avaliação).
"""

import base64
import json
import re
import time
import urllib.request
from collections import namedtuple

from loguru import logger

from app.estudio import settings

BASES_PADRAO = ("http://172.20.0.1:8082/v1", "http://127.0.0.1:8082/v1")
OLLAMA_MODELO = "qwen3.5:4b"

Resposta = namedtuple("Resposta", "texto modelo")

_modelos: dict[str, tuple[str, float]] = {}


class Indisponivel(RuntimeError):
    """Nenhum LLM local respondeu."""


def _bases() -> list[str]:
    cfg = str(settings.load().get("llm_local_url") or "").strip().rstrip("/")
    return ([cfg] if cfg else []) + [b for b in BASES_PADRAO if b != cfg]


def _http(url: str, body: dict | None = None, timeout: float = 10) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _modelo(base: str) -> str:
    """Modelo carregado no Strata (cache de 1 min); `llm_local_modelo` força um nome."""
    forcado = str(settings.load().get("llm_local_modelo") or "").strip()
    if forcado:
        return forcado
    hit = _modelos.get(base)
    if hit and time.time() - hit[1] < 60:
        return hit[0]
    ids = [m.get("id") for m in (_http(base + "/models", timeout=5).get("data") or []) if m.get("id")]
    if not ids:
        raise Indisponivel(f"{base} sem modelo carregado")
    _modelos[base] = (ids[0], time.time())
    return ids[0]


def _conteudo(prompt: str, imagens: list[bytes] | None):
    if not imagens:
        return prompt
    partes: list[dict] = [{"type": "text", "text": prompt}]
    for img in imagens:
        url = "data:image/jpeg;base64," + base64.b64encode(img).decode()
        partes.append({"type": "image_url", "image_url": {"url": url}})
    return partes


def _chat_strata(base, prompt, imagens, pensar, max_tokens, temperatura, timeout) -> Resposta:
    modelo = _modelo(base)
    body = {
        "model": modelo,
        "messages": [{"role": "user", "content": _conteudo(prompt, imagens)}],
        "max_tokens": max_tokens,
        "temperature": temperatura,
        # pensar=True dá notas mais criteriosas (~30 s); False responde em poucos segundos.
        "chat_template_kwargs": {"enable_thinking": bool(pensar)},
    }
    escolha = (_http(base + "/chat/completions", body, timeout).get("choices") or [{}])[0]
    texto = ((escolha.get("message") or {}).get("content") or "").strip()
    if not texto:
        raise ValueError(f"resposta vazia ({escolha.get('finish_reason')})")
    return Resposta(texto, f"strata:{modelo}")


def _chat_ollama(prompt, imagens, pensar, max_tokens, temperatura, como_json, timeout) -> Resposta:
    from app.services import clipes_descritor

    msg = {"role": "user", "content": prompt}
    if imagens:
        msg["images"] = [base64.b64encode(b).decode() for b in imagens]
    body = {"model": OLLAMA_MODELO, "stream": False, "think": bool(pensar), "messages": [msg],
            "options": {"temperature": temperatura, "num_predict": max_tokens}}
    if como_json:
        body["format"] = "json"
    texto = ((_http(clipes_descritor._ollama_url() + "/api/chat", body, timeout).get("message") or {})
             .get("content") or "").strip()
    if not texto:
        raise ValueError("resposta vazia do Ollama")
    return Resposta(texto, f"ollama:{OLLAMA_MODELO}")


def disponivel() -> bool:
    for base in _bases():
        try:
            _modelo(base)
            return True
        except (OSError, ValueError, Indisponivel):
            continue
    return False


def chat(prompt: str, imagens: list[bytes] | None = None, *, pensar: bool = False, max_tokens: int = 1500,
         temperatura: float = 0.2, como_json: bool = False, timeout: float = 300) -> Resposta:
    """Pergunta ao LLM local. `imagens` são JPEGs/PNGs em bytes. Levanta `Indisponivel`."""
    erros = []
    for base in _bases():
        try:
            return _chat_strata(base, prompt, imagens, pensar, max_tokens, temperatura, timeout)
        except (OSError, ValueError, KeyError, Indisponivel) as exc:
            erros.append(f"{base}: {exc}")
    if settings.load().get("llm_local_ollama", True):
        try:
            logger.warning(f"llm_local: Strata fora ({'; '.join(erros)}); usando o Ollama")
            return _chat_ollama(prompt, imagens, pensar, max_tokens, temperatura, como_json, timeout)
        except (OSError, ValueError, KeyError) as exc:
            erros.append(f"ollama: {exc}")
    raise Indisponivel("; ".join(erros))


def extrair_json(texto: str) -> dict | None:
    """Primeiro objeto JSON do texto (aceita cerca ```json e conversa em volta)."""
    m = re.search(r"\{.*\}", texto or "", re.S)
    if not m:
        return None
    try:
        dados = json.loads(m.group(0))
    except ValueError:
        return None
    return dados if isinstance(dados, dict) else None
