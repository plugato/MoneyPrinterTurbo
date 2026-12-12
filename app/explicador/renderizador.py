"""Renderizador do PC: faz o render 3D (Blender) dos pedidos do Estúdio.

    python3 -m app.explicador.renderizador        (no PC, fora do Docker)

O Estúdio roda no Docker e o Blender (flatpak) no PC. O produtor do Estúdio
grava storage/explicador/<pasta>/render.json com status "pedido" e espera; este
serviço pega o pedido, renderiza as tomadas na GPU (ou CPU, se a GPU estiver
ocupada) e marca "pronto" ou "erro". Só usa a biblioteca padrão + Pillow.
Instalado como serviço do usuário: ~/.config/systemd/user/explicador-render.service
"""

import glob
import json
import os
import time
import traceback

from app.explicador import produzir

BASE = os.path.join(produzir.PROJ, "storage", "explicador")
HEARTBEAT = os.path.join(BASE, "renderizador.heartbeat")
POLL = 10


def _ler(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _gravar(path: str, dados: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def atender(job_path: str) -> None:
    pasta = os.path.dirname(job_path)
    job = _ler(job_path)
    job.update(status="renderizando", inicio=time.time(), erro="")
    _gravar(job_path, job)
    plano = json.load(open(os.path.join(pasta, "plano.json"), encoding="utf-8"))
    t0 = time.time()

    def progresso(k, total, tom):
        _heartbeat()
        _folha(pasta)
        job.update(feitas=k, total=total, atual=f"{tom['id']} {tom['tipo']}",
                   gpu=produzir.vram_livre_mb() >= 3500, decorrido=round(time.time() - t0))
        _gravar(job_path, job)

    try:
        produzir.render(pasta, plano, preview=job.get("qualidade") == "rapida", progresso=progresso)
        _folha(pasta)
        job.update(status="pronto", feitas=len(plano["tomadas"]), fim=time.time(), decorrido=round(time.time() - t0))
    except Exception as exc:
        job.update(status="erro", erro=str(exc)[:800], fim=time.time())
        traceback.print_exc()
    _gravar(job_path, job)
    print(f"{pasta}: {job['status']} em {time.time() - t0:.0f}s", flush=True)


def _folha(pasta: str):
    """Atualiza progresso.jpg (uma miniatura por cena) para a aba Produção."""
    try:
        from app.explicador import previa
        previa.previa(pasta)  # a parte do vídeo precisa do ffmpeg do Docker; a folha sai antes
    except Exception:
        pass


def _heartbeat():
    try:
        with open(HEARTBEAT, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def main():
    print("renderizador do explicativo 3D no ar", flush=True)
    while True:
        _heartbeat()
        pedidos = sorted((p for p in glob.glob(os.path.join(BASE, "*", "render.json"))
                          if _ler(p).get("status") in ("pedido", "renderizando")),
                         key=lambda p: _ler(p).get("pedido_em", 0))
        if pedidos:
            atender(pedidos[0])
        else:
            time.sleep(POLL)


if __name__ == "__main__":
    main()
