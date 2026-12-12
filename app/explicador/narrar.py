"""Narra cada cena do roteiro separadamente (duração exata por cena).

Uso no contêiner: python -m app.explicador.narrar <pasta>
Gera <pasta>/voz/<id>.mp3, <pasta>/voz/<id>.srt e <pasta>/tempos.json.
"""

import json
import os
import sys
import time

from app.config import config
from app.services import voice

RESERVA = "pt-BR-FranciscaNeural-Female"


def narrar(pasta: str, voz: str | None = None) -> dict:
    rot = json.load(open(os.path.join(pasta, "roteiro.json"), encoding="utf-8"))
    os.makedirs(os.path.join(pasta, "voz"), exist_ok=True)
    # Mesma voz e mesmo estilo do canal (config do projeto): Leda, feminina,
    # sotaque japonês leve em português. EXPLICADOR_VOZ troca só se pedido.
    voz = voz or os.environ.get("EXPLICADOR_VOZ") or config.ui.get("voice_name") or RESERVA
    tempos = {}
    for cena in rot["cenas"]:
        mp3 = os.path.join(pasta, "voz", cena["id"] + ".mp3")
        srt = mp3[:-4] + ".srt"
        if not os.path.isfile(mp3):
            usada = None
            for v in (voz, RESERVA, RESERVA, RESERVA):
                sub = voice.tts(text=cena["narracao"], voice_name=v, voice_rate=1.0, voice_file=mp3, voice_volume=1.0)
                if sub is not None and os.path.isfile(mp3) and os.path.getsize(mp3) > 1000:
                    voice.create_subtitle(sub_maker=sub, text=cena["narracao"], subtitle_file=srt)
                    usada = v
                    break
                time.sleep(5)
            if not usada:
                raise RuntimeError(f"voz falhou na cena {cena['id']}")
            print(cena["id"], "->", usada)
        _limpar(mp3, cena["narracao"])
        tempos[cena["id"]] = _dur(mp3)
    json.dump(tempos, open(os.path.join(pasta, "tempos.json"), "w"), indent=1)
    return tempos


_whisper = None


def _norm(t: str) -> list[str]:
    import re
    import unicodedata
    t = unicodedata.normalize("NFD", t.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", t)


def _limpar(mp3: str, texto: str) -> None:
    """A voz Gemini às vezes lê a instrução de estilo antes do texto. Transcreve
    e corta tudo antes do trecho em que a narração de verdade começa."""
    global _whisper
    marca = mp3 + ".ok"
    if os.path.isfile(marca):
        return
    from faster_whisper import WhisperModel
    from pydub import AudioSegment
    if _whisper is None:
        _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    segs, _ = _whisper.transcribe(mp3, language="pt", word_timestamps=True)
    words = [w for s in segs for w in (s.words or [])]
    alvo = _norm(texto)[:3]
    corte = None
    toks = [(_norm(w.word), w.start) for w in words]
    flat = [(t, st) for ts, st in toks for t in ts]
    for i in range(len(flat) - len(alvo) + 1):
        if [t for t, _ in flat[i:i + len(alvo)]] == alvo:
            corte = flat[i][1]
            break
    if corte and corte > 0.6:
        seg = AudioSegment.from_file(mp3)
        seg[max(0, int(corte * 1000) - 120):].export(mp3, format="mp3", bitrate="192k")
        srt = mp3[:-4] + ".srt"
        if os.path.isfile(srt):
            os.remove(srt)  # tempos antigos não valem mais; legenda sai da transcrição
        print(os.path.basename(mp3), f"cortado em {corte:.1f}s (instrução lida em voz alta)")
    open(marca, "w").close()


def _dur(path: str) -> float:
    from pydub import AudioSegment
    return len(AudioSegment.from_file(path)) / 1000.0


if __name__ == "__main__":
    print(narrar(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
