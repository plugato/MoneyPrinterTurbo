"""Pergunta ao Claude (CLI da assinatura) sobre imagens.

O provider claude_code normal roda sem ferramentas. Aqui liberamos só a
ferramenta Read, presa a uma pasta temporária com cópias das imagens, para o
modelo poder enxergá-las.
"""

import json
import os
import shutil
import subprocess
import tempfile

from loguru import logger

from app.config import config
from app.services import llm

SYSTEM_PROMPT = (
    "You are a meticulous video reviewer. Open every image you are asked about "
    "with the Read tool before answering. Output only what the user asks for."
)


def available() -> bool:
    return str(config.app.get("llm_provider", "")).lower() == "claude_code" and bool(
        shutil.which(config.app.get("claude_code_cli_path") or "claude")
    )


def ask(prompt: str, image_paths: list[str], timeout: float = 600) -> str:
    """Envia o prompt; as imagens ficam em <pasta>/img_N.ext e são citadas no texto."""
    cli = config.app.get("claude_code_cli_path") or "claude"
    model = config.app.get("claude_code_model_name") or ""
    with tempfile.TemporaryDirectory(prefix="visao-") as work:
        names = []
        for i, src in enumerate(image_paths):
            name = os.path.join(work, f"img_{i}{os.path.splitext(src)[1] or '.png'}")
            shutil.copyfile(src, name)
            names.append(name)
        full = prompt + "\n\nImagens (abra todas com Read):\n" + "\n".join(names)
        command = [
            cli, "-p", "--output-format", "json", "--safe-mode",
            "--system-prompt", SYSTEM_PROMPT,
            "--tools", "Read", "--allowedTools", "Read", "--add-dir", work,
        ]
        if model:
            command += ["--model", model]
        env, _ = llm.build_claude_code_env()
        done = subprocess.run(
            command, input=full, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, cwd=work, env=env,
        )
    try:
        payload = json.loads((done.stdout or "").strip())
    except json.JSONDecodeError:
        raise RuntimeError(f"claude cli: resposta inválida: {(done.stderr or done.stdout)[:300]}")
    if payload.get("is_error"):
        raise RuntimeError(f"claude cli: {str(payload.get('result'))[:300]}")
    logger.info(f"claude_vision: {len(image_paths)} imagem(ns) analisada(s)")
    return str(payload.get("result") or "")
