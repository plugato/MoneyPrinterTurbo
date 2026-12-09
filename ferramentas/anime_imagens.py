"""Atalho de linha de comando; o mesmo recurso está na WebUI (fonte "Arquivo local").

Uso dentro do container:
    docker exec moneyprinterturbo-api python ferramentas/anime_imagens.py "Bleach Sennen Kessen-hen"
"""

import sys

from app.services import anime_images

if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    slug, files = anime_images.fetch_collection(sys.argv[1:])
    print(slug, len(files))
