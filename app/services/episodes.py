"""Biblioteca de episódios do usuário, para os vídeos longos.

Você coloca os episódios em storage/episodios/<anime>/ (mp4, mkv...). O número
do episódio vem do nome do arquivo ("Black Clover - 020.mkv", "S01E20", "ep20").

Para achar o momento que o roteiro cita, cada episódio precisa de legenda:
1. arquivo ao lado com o mesmo nome (.srt, .ass, .ssa, .vtt; aceita .pt-BR.srt);
2. legenda embutida no arquivo (mkv), em português de preferência;
3. senão, transcrição local com o Whisper (lenta na 1ª vez, depois fica em cache).

Os trechos são cortados sem o áudio original, já no tamanho do vídeo final.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unicodedata

from loguru import logger

from app.utils import utils

VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v")
SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
_NOT_EPISODE = {480, 540, 576, 720, 1080, 1440, 2160, 264, 265, 10, 8}


def root() -> str:
    d = os.path.join(utils.storage_dir("", create=True), "episodios")
    os.makedirs(d, exist_ok=True)
    return d


def _cache_dir() -> str:
    d = os.path.join(root(), ".cache")
    os.makedirs(d, exist_ok=True)
    return d


def _tokens(text: str) -> set[str]:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return {t for t in re.findall(r"[a-z0-9]+", text) if len(t) > 1 and t not in ("no", "the", "season")}


def episode_number(filename: str) -> int | None:
    name = os.path.splitext(os.path.basename(filename))[0]
    name = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", name)  # [grupo] (1080p) [hash]
    for pat in (r"[Ss]\d{1,2}\s*[Ee](\d{1,4})", r"(?:ep(?:is[oó]dio|isode)?|cap)[\s._-]*(\d{1,4})",
                r"\s-\s(\d{1,4})(?:\D|$)", r"#(\d{1,4})"):
        m = re.search(pat, name, re.I)
        if m:
            return int(m.group(1))
    nums = [int(n) for n in re.findall(r"(?<![\dxXhH])(\d{1,4})(?!\d|p\b)", name)]
    nums = [n for n in nums if n not in _NOT_EPISODE and not 1900 <= n <= 2100]
    return nums[-1] if nums else None


def library() -> dict[str, dict]:
    """{pasta: {"caminho": ..., "episodios": {num: arquivo}}}"""
    out = {}
    base = root()
    for folder in sorted(os.listdir(base)):
        path = os.path.join(base, folder)
        if folder.startswith(".") or not os.path.isdir(path):
            continue
        eps: dict[int, str] = {}
        for dirpath, _, files in os.walk(path):
            for f in sorted(files):
                if f.lower().endswith(VIDEO_EXTS):
                    n = episode_number(f)
                    if n is not None and n not in eps:
                        eps[n] = os.path.join(dirpath, f)
        out[folder] = {"caminho": path, "episodios": dict(sorted(eps.items()))}
    return out


def find_anime(anime: str) -> dict:
    """Pasta da biblioteca que corresponde ao anime ({} se não houver)."""
    want = _tokens(anime)
    best, score = {}, 0.0
    for folder, info in library().items():
        have = _tokens(folder)
        if not have or not want:
            continue
        s = len(want & have) / len(want | have)
        if s > score:
            best, score = info, s
    return best if score >= 0.5 else {}


# ------------------------------------------------------------- legendas
def _run(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def duration(path: str) -> float:
    r = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], 60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _sidecar(video: str) -> str:
    base = os.path.splitext(video)[0]
    folder = os.path.dirname(video)
    stem = os.path.basename(base)
    cands = [f for f in os.listdir(folder) if f.lower().endswith(SUB_EXTS) and f.startswith(stem)]
    cands.sort(key=lambda f: (not re.search(r"\b(pt|por|pt-br|ptbr)\b", f, re.I), len(f)))
    return os.path.join(folder, cands[0]) if cands else ""


def _embedded_index(video: str) -> int | None:
    r = _run(["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
              "stream=index,codec_name:stream_tags=language", "-of", "json", video], 60)
    try:
        streams = json.loads(r.stdout or "{}").get("streams", [])
    except ValueError:
        return None
    text = [s for s in streams if s.get("codec_name") in ("subrip", "ass", "ssa", "mov_text", "webvtt", "text")]
    if not text:
        return None
    text.sort(key=lambda s: {"por": 0, "pob": 0, "pt": 0, "eng": 1, "en": 1}.get(
        ((s.get("tags") or {}).get("language") or "").lower(), 2))
    return int(text[0]["index"])  # índice global do stream (para -map 0:N)


def _whisper(video: str, out_srt: str) -> bool:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return False
    wav = out_srt + ".wav"
    _run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], 900)
    if not os.path.isfile(wav):
        return False
    try:
        logger.info(f"episódios: transcrevendo {os.path.basename(video)} (Whisper, pode levar alguns minutos)")
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(wav, vad_filter=True)
        with open(out_srt, "w", encoding="utf-8") as fh:
            for i, s in enumerate(segments, 1):
                fh.write(f"{i}\n{_ts(s.start)} --> {_ts(s.end)}\n{s.text.strip()}\n\n")
        return True
    finally:
        os.remove(wav)


def _ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _parse_srt(path: str) -> list[tuple[float, float, str]]:
    with open(path, encoding="utf-8", errors="ignore") as fh:
        raw = fh.read()
    cues = []
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", block)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        text = " ".join(block[m.end():].strip().splitlines())
        text = re.sub(r"<[^>]+>|\{[^}]*\}", "", text).strip()
        if text:
            cues.append((start, end, text))
    return cues


def subtitles(video: str, transcribe: bool = True) -> tuple[list[tuple[float, float, str]], str]:
    """(falas, origem). Origem: arquivo | embutida | whisper | ''."""
    st = os.stat(video)
    key = hashlib.md5(f"{os.path.abspath(video)}|{st.st_size}".encode()).hexdigest()[:16]
    cached = os.path.join(_cache_dir(), f"{key}.srt")
    origin_file = cached + ".origem"
    if os.path.isfile(cached):
        origin = open(origin_file).read().strip() if os.path.isfile(origin_file) else "cache"
        return _parse_srt(cached), origin
    origin = ""
    side = _sidecar(video)
    if side:
        if side.lower().endswith(".srt"):
            with open(side, "rb") as a, open(cached, "wb") as b:
                b.write(a.read())
        else:
            _run(["ffmpeg", "-loglevel", "error", "-y", "-i", side, cached], 120)
        origin = "arquivo"
    if not os.path.isfile(cached):
        idx = _embedded_index(video)
        if idx is not None:
            _run(["ffmpeg", "-loglevel", "error", "-y", "-i", video, "-map", f"0:{idx}", "-f", "srt", cached], 300)
            origin = "embutida"
    if (not os.path.isfile(cached) or os.path.getsize(cached) < 50) and transcribe:
        if _whisper(video, cached):
            origin = "whisper"
    if not os.path.isfile(cached):
        return [], ""
    with open(origin_file, "w") as fh:
        fh.write(origin)
    return _parse_srt(cached), origin


def subtitle_status(video: str) -> str:
    """Sem transcrever: diz de onde viria a legenda."""
    st = os.stat(video)
    key = hashlib.md5(f"{os.path.abspath(video)}|{st.st_size}".encode()).hexdigest()[:16]
    if os.path.isfile(os.path.join(_cache_dir(), f"{key}.srt")):
        return "pronta"
    if _sidecar(video):
        return "arquivo"
    if _embedded_index(video) is not None:
        return "embutida"
    return "whisper"


# ----------------------------------------------------------------- corte
def cut(video: str, start: float, seconds: float, out: str, size: tuple[int, int] = (1920, 1080), fps: int = 30) -> str:
    """Trecho sem áudio, preenchendo a tela (corta as bordas se precisar)."""
    w, h = size
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},"
          f"fps={fps},format=yuv420p")
    tmp = out + ".part.mp4"
    r = _run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{max(0.0, start):.3f}", "-i", video,
              "-t", f"{seconds:.3f}", "-map", "0:v:0", "-an", "-sn", "-dn", "-map_chapters", "-1",
              "-map_metadata", "-1", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
              "-crf", "18", tmp], 600)
    if r.returncode != 0 or not os.path.isfile(tmp):
        raise RuntimeError(f"ffmpeg não cortou {os.path.basename(video)}: {r.stderr[-300:]}")
    os.replace(tmp, out)
    return out
