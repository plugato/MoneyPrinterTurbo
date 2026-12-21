"""Revisor: assiste (por quadros) o vídeo pronto e aponta o que está errado.

1. Tira um quadro do meio de cada cena do vídeo final.
2. Monta folhas de contato numeradas (6 cenas por folha).
3. O Claude olha as folhas, lê o que é falado em cada cena e diz quais cenas
   mostram algo sem relação, qual imagem do catálogo deveria entrar e dá uma
   nota geral (imagem e roteiro).
"""

import json
import os
import re
import subprocess
import tempfile

from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from app.services import claude_vision, llm
from app.utils import utils

PER_SHEET = 6
THUMB_W, THUMB_H = 300, 533


def _font(size: int):
    try:
        return ImageFont.truetype(os.path.join(utils.font_dir(), "BeVietnamPro-Bold.ttf"), size)
    except OSError:
        return ImageFont.load_default()


def _frame(video: str, t: float, out: str) -> bool:
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", video,
           "-frames:v", "1", "-vf", f"scale={THUMB_W}:{THUMB_H}", out]
    return subprocess.run(cmd, capture_output=True).returncode == 0 and os.path.isfile(out)


def contact_sheets(video: str, cenas: list[dict], work: str) -> list[str]:
    frames = []
    for c in cenas:
        out = os.path.join(work, f"f{c['bloco']:03d}.png")
        mid = c["inicio"] + (c["fim"] - c["inicio"]) * 0.6
        frames.append(out if _frame(video, mid, out) else "")
    sheets, font = [], _font(44)
    for s in range(0, len(cenas), PER_SHEET):
        chunk = list(zip(cenas[s:s + PER_SHEET], frames[s:s + PER_SHEET]))
        sheet = Image.new("RGB", (THUMB_W * 3 + 40, THUMB_H * 2 + 30), (30, 30, 30))
        for k, (c, f) in enumerate(chunk):
            x, y = 10 + (k % 3) * (THUMB_W + 10), 10 + (k // 3) * (THUMB_H + 10)
            if f:
                sheet.paste(Image.open(f).convert("RGB"), (x, y))
            d = ImageDraw.Draw(sheet)
            d.rectangle((x, y, x + 74, y + 58), fill=(220, 0, 0))
            d.text((x + 10, y + 4), str(c["bloco"]), font=font, fill="white")
        path = os.path.join(work, f"folha_{s // PER_SHEET}.png")
        sheet.save(path)
        sheets.append(path)
    return sheets


def _prompt(plan: dict) -> str:
    cat = plan["catalogo"]
    lista = "\n".join(f"{i}: {c['tipo']} - {c['nome']}" for i, c in enumerate(cat))
    cenas = "\n".join(
        f"cena {c['bloco']} ({c['inicio']}-{c['fim']}s) | fala: \"{c['fala']}\" | imagem escolhida: "
        f"{c['imagem']} ({cat[c['imagem']]['nome']})"
        for c in plan["cenas"]
    )
    return f"""Você é o revisor de qualidade de um canal de shorts de anime ({plan.get('anime')}).
As imagens anexadas são folhas de contato do vídeo pronto: cada quadro tem o número da cena no canto vermelho.

Roteiro narrado:
{plan['roteiro']}

O que é falado em cada cena e qual imagem o editor escolheu:
{cenas}

Catálogo de imagens disponíveis (número: tipo - nome):
{lista}

Avalie CADA cena olhando o quadro: a imagem tem relação clara com o que está sendo falado naquele momento?
- Errado: personagem diferente de quem é citado, imagem sem relação com a fala, quadro preto, texto ou legenda cobrindo rostos.
- Aceitável: capa do anime ou personagem ligado ao assunto quando ninguém específico é citado.
Para cada cena errada, indique pelo NOME a melhor imagem do catálogo (copie o nome exatamente como na lista), ou null se nenhuma servir.
Não aponte como erro o que for só gosto pessoal; foque no que confunde quem assiste.
Também avalie o roteiro: algum erro de fato evidente sobre o anime? O gancho é forte?

Responda APENAS com JSON:
{{"cenas_erradas": [{{"cena": 0, "problema": "...", "trocar_por": "Nome da imagem"}}],
  "nota_visual": 0-10, "nota_roteiro": 0-10,
  "fatos_duvidosos": ["..."],
  "comentario": "2-3 frases para o dono do canal"}}"""


def review(video: str, plan: dict, ask=None) -> dict:
    """`ask(prompt, caminhos_das_folhas) -> texto` troca o revisor visual (padrão: Claude)."""
    if ask is None:
        if not claude_vision.available():
            return {"pulado": "revisor visual precisa do provider claude_code"}
        ask = claude_vision.ask
    with tempfile.TemporaryDirectory(prefix="revisao-") as work:
        sheets = contact_sheets(video, plan["cenas"], work)
        text = ask(_prompt(plan), sheets)
    match = re.search(r"\{.*\}", llm._strip_code_fence(text), re.S)
    if not match:
        raise ValueError(f"revisor sem JSON: {text[:200]}")
    report = json.loads(match.group(0))
    names = {c["nome"].strip().lower(): i for i, c in enumerate(plan["catalogo"])}
    report["cenas_erradas"] = [
        c for c in report.get("cenas_erradas") or []
        if isinstance(c, dict) and isinstance(c.get("cena"), int) and 0 <= c["cena"] < len(plan["cenas"])
    ]
    for c in report["cenas_erradas"]:
        alvo = str(c.get("trocar_por") or "").strip().lower()
        c["trocar_por"] = names.get(alvo)
        c["trocar_por_nome"] = plan["catalogo"][c["trocar_por"]]["nome"] if c["trocar_por"] is not None else None
    logger.info(
        f"revisor: visual {report.get('nota_visual')}/10, roteiro {report.get('nota_roteiro')}/10, "
        f"cenas erradas {[c['cena'] for c in report['cenas_erradas']]}"
    )
    return report


def notes_for_editor(plan: dict, report: dict) -> str:
    """Anotações do revisor no formato que o editor entende."""
    lines = []
    for c in report.get("cenas_erradas") or []:
        dica = f" Use \"{c['trocar_por_nome']}\"." if c.get("trocar_por_nome") else ""
        atual = plan["catalogo"][plan["cenas"][c["cena"]]["imagem"]]["nome"]
        lines.append(f"- cena {c['cena']} (hoje: {atual}): {c.get('problema', '')}{dica}")
    return "\n".join(lines)
