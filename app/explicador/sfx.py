"""Efeitos sonoros sintetizados (sem arquivos de terceiros, sem direitos autorais).

Gera WAVs 48 kHz em storage/explicador/sfx/<nome>.wav na primeira vez.
"""

import os
import wave

import numpy as np

SR = 48000
ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    "storage", "explicador", "sfx")


def _env(n, attack, decay_k):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return a * np.exp(-t * decay_k)


def _bandnoise(n, lo, hi, rng):
    x = rng.standard_normal(n)
    f = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    f[(freqs < lo) | (freqs > hi)] = 0
    y = np.fft.irfft(f, n)
    return y / (np.abs(y).max() + 1e-9)


def whoosh(rng):
    n = int(0.7 * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    # varredura de filtro: soma de faixas com envelopes deslocados
    for k, (lo, hi) in enumerate([(200, 600), (500, 1400), (1200, 3000), (2500, 6000)]):
        e = np.exp(-((t - (0.25 + k * 0.06)) ** 2) / (2 * 0.09 ** 2))
        out += _bandnoise(n, lo, hi, rng) * e * (1.0 - k * 0.15)
    return out * 0.6


def impacto(rng):
    n = int(1.2 * SR)
    t = np.arange(n) / SR
    f = 38 + 70 * np.exp(-t * 18)  # queda de afinação: "bum"
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 4.5)
    click = _bandnoise(n, 800, 6000, rng) * np.exp(-t * 60) * 0.5
    sub = np.sin(2 * np.pi * 30 * t) * np.exp(-t * 3) * 0.5
    return np.tanh((body + click + sub) * 1.6) * 0.9


def vidro(rng):
    n = int(1.8 * SR)
    t = np.arange(n) / SR
    out = _bandnoise(n, 2000, 12000, rng) * np.exp(-t * 14) * 0.6
    out += _bandnoise(n, 300, 2000, rng) * np.exp(-t * 25) * 0.5
    for _ in range(90):  # tilintar dos cacos, espalhados no tempo
        t0 = abs(rng.normal(0.0, 0.35))
        f = rng.uniform(2500, 9000)
        i0 = int(t0 * SR)
        if i0 >= n:
            continue
        tt = t[: n - i0]
        out[i0:] += np.sin(2 * np.pi * f * tt) * np.exp(-tt * rng.uniform(25, 60)) * rng.uniform(0.05, 0.25)
    return out / (np.abs(out).max() + 1e-9) * 0.85


def carimbo(rng):
    n = int(0.8 * SR)
    t = np.arange(n) / SR
    thump = np.sin(2 * np.pi * (60 + 120 * np.exp(-t * 40)) * t) * np.exp(-t * 14)
    slap = _bandnoise(n, 600, 5000, rng) * np.exp(-t * 45)
    return np.tanh((thump + slap * 0.7) * 2.0) * 0.9


def brilho(rng):
    n = int(1.4 * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for k, f in enumerate([1318.5, 1760, 2093, 2637, 3136]):
        i0 = int(k * 0.06 * SR)
        tt = t[: n - i0]
        out[i0:] += np.sin(2 * np.pi * f * tt) * np.exp(-tt * 4) * 0.2
    return out


def agua(rng):
    n = int(1.6 * SR)
    t = np.arange(n) / SR
    out = _bandnoise(n, 150, 2500, rng) * np.exp(-t * 3.5) * 0.6
    for _ in range(40):  # bolhas
        i0 = int(abs(rng.normal(0.2, 0.3)) * SR)
        if i0 >= n:
            continue
        tt = t[: n - i0]
        f0 = rng.uniform(400, 1200)
        out[i0:] += np.sin(2 * np.pi * (f0 + 900 * tt) * tt) * np.exp(-tt * 30) * 0.15
    return out / (np.abs(out).max() + 1e-9) * 0.7


def mar(rng):
    n = int(12 * SR)
    t = np.arange(n) / SR
    base = _bandnoise(n, 80, 1800, rng)
    swell = 0.55 + 0.45 * np.sin(2 * np.pi * t / 5.5) ** 2
    return base * swell * 0.35


GERADORES = {"whoosh": whoosh, "impacto": impacto, "vidro": vidro, "carimbo": carimbo, "brilho": brilho,
             "agua": agua, "mar": mar}


def caminho(nome: str) -> str | None:
    if nome not in GERADORES:
        return None
    path = os.path.join(ROOT, nome + ".wav")
    if not os.path.isfile(path):
        os.makedirs(ROOT, exist_ok=True)
        y = GERADORES[nome](np.random.default_rng(abs(hash(nome)) % 2**32))
        y = np.clip(y, -1, 1)
        fade = int(0.01 * SR)
        y[-fade:] *= np.linspace(1, 0, fade)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((y * 32767).astype(np.int16).tobytes())
    return path


if __name__ == "__main__":
    for k in GERADORES:
        print(caminho(k))
