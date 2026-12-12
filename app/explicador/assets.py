"""Baixa assets CC0 do Poly Haven (modelos glTF, HDRIs, texturas PBR) com cache.

Tudo do Poly Haven é CC0: pode usar em vídeo monetizado sem crédito obrigatório.
Roda no host ou no contêiner (só biblioteca padrão).

    python3 -m app.explicador.assets model wooden_crate_02
    python3 -m app.explicador.assets hdri belfast_sunset_puresky
    python3 -m app.explicador.assets tex brown_planks_05
"""

import json
import os
import sys
import urllib.request

ROOT = os.environ.get("EXPLICADOR_ASSETS") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "storage", "explicador", "assets")
API = "https://api.polyhaven.com"
UA = {"User-Agent": "explicador-3d/1.0"}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
        return r.read()


def _save(url: str, path: str) -> str:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data = _get(url)
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
    return path


def _files(asset: str) -> dict:
    return json.loads(_get(f"{API}/files/{asset}"))


def model(asset: str, res: str = "2k") -> str:
    """Caminho do .gltf (texturas ao lado)."""
    folder = os.path.join(ROOT, "models", asset)
    done = os.path.join(folder, asset + ".gltf")
    if os.path.isfile(done):
        return done
    g = _files(asset)["gltf"]
    g = g.get(res) or g[sorted(g)[0]]
    main = g["gltf"]
    for rel, info in main.get("include", {}).items():
        _save(info["url"], os.path.join(folder, rel))
    return _save(main["url"], done)


def hdri(asset: str, res: str = "2k") -> str:
    path = os.path.join(ROOT, "hdri", f"{asset}_{res}.hdr")
    if os.path.isfile(path):
        return path
    h = _files(asset)["hdri"]
    return _save((h.get(res) or h["1k"])["hdr"]["url"], path)


def texture(asset: str, res: str = "2k") -> dict:
    """{'diff','rough','nor','disp'} -> caminhos jpg (os que existirem)."""
    folder = os.path.join(ROOT, "tex", asset)
    want = {"diff": "Diffuse", "rough": "Rough", "nor": "nor_gl", "disp": "Displacement", "arm": "arm"}
    idx = os.path.join(folder, "index.json")
    if os.path.isfile(idx):
        return json.load(open(idx))
    fs = _files(asset)
    out = {}
    for k, key in want.items():
        if key not in fs:
            continue
        r = fs[key].get(res) or fs[key][sorted(fs[key])[0]]
        f = r.get("jpg") or r.get("png") or next(iter(r.values()))
        out[k] = _save(f["url"], os.path.join(folder, f"{k}.{f['url'].rsplit('.', 1)[-1]}"))
    os.makedirs(folder, exist_ok=True)
    json.dump(out, open(idx, "w"))
    return out


if __name__ == "__main__":
    kind, name = sys.argv[1], sys.argv[2]
    print({"model": model, "hdri": hdri, "tex": texture}[kind](name))
