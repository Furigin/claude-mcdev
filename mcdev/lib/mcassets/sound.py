"""
Синтез звуков для модов: numpy → OGG Vorbis (soundfile). Обобщение gen_sounds.py из coredetonation/arrival.

Правила Minecraft/Vorbis, выверенные на прогонах:
  * МОНО — Minecraft позиционирует в пространстве только моно (стерео играет «в ушах» без направления);
  * пик 0.7, не 1.0 — Vorbis даёт перехлёст пиков до ~1.2 и хрип;
  * зацикленные звуки: частоты кратны 1/длина_цикла + loop_crossfade, иначе щелчок на стыке;
  * регистрация: sounds.json (model.sounds_json_add), в реестре SoundEvent не обязателен —
    сервер может слать Holder.direct(SoundEvent.createVariableRangeEvent(id)).

    from mcassets.sound import *
    x = impact(110, 38, 1.2) + 0.3 * chime([311, 467], 1.2)
    save_ogg(x, assets / "sounds/boom.ogg")
"""
import os

import numpy as np

SR = 48000
_rng = np.random.default_rng(7)


def seed(n):
    global _rng
    _rng = np.random.default_rng(n)


def t_axis(seconds):
    return np.arange(int(SR * seconds)) / SR


# ------------------------------------------------------------------ генераторы

def sine(freq, seconds):
    """freq — число или массив (свип) длиной как t."""
    t = t_axis(seconds)
    f = np.broadcast_to(np.asarray(freq, dtype=float), t.shape)
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def saw(freq, seconds):
    t = t_axis(seconds)
    f = np.broadcast_to(np.asarray(freq, dtype=float), t.shape)
    ph = np.cumsum(f) / SR
    return 2 * (ph % 1.0) - 1


def square(freq, seconds, duty=0.5):
    t = t_axis(seconds)
    f = np.broadcast_to(np.asarray(freq, dtype=float), t.shape)
    ph = (np.cumsum(f) / SR) % 1.0
    return np.where(ph < duty, 1.0, -1.0)


def noise(seconds, color="white"):
    """white | pink | brown."""
    n = int(SR * seconds)
    x = _rng.normal(0, 1, n)
    if color == "white":
        return x / 3
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = 1
    spec /= np.sqrt(f) if color == "pink" else f
    y = np.fft.irfft(spec, n)
    return y / (np.max(np.abs(y)) or 1)


def sweep(f0, f1, seconds, curve="exp"):
    """Массив частот для свипа (подставлять в sine/saw)."""
    t = t_axis(seconds) / seconds
    if curve == "exp":
        return f0 * (f1 / f0) ** t
    return f0 + (f1 - f0) * t


# ------------------------------------------------------------------ обработка

def _fft_filter(x, cutoff, kind, slope=0.15):
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    w = max(1.0, cutoff * slope)  # мягкий скат, без звона
    g = 1 / (1 + np.exp((f - cutoff) / w)) if kind == "low" else 1 / (1 + np.exp((cutoff - f) / w))
    return np.fft.irfft(spec * g, n)


def lowpass(x, cutoff):
    return _fft_filter(x, cutoff, "low")


def highpass(x, cutoff):
    return _fft_filter(x, cutoff, "high")


def bandpass(x, lo, hi):
    return highpass(lowpass(x, hi), lo)


def env(x, attack=0.005, decay=0.0, sustain=1.0, release=0.1, curve=2.0):
    """ADSR по длине x (секунды); release в конце, степень curve делает спад естественнее."""
    n = len(x)
    e = np.ones(n) * sustain
    a, d, r = int(attack * SR), int(decay * SR), int(release * SR)
    if a:
        e[:a] = np.linspace(0, 1, a)
    if d:
        e[a:a + d] = np.linspace(1, sustain, min(d, max(0, n - a)))
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** curve
    return x * e


def decay(x, rate):
    """Экспоненциальный спад: rate — во сколько раз «гаснет» за секунду (e^-rate·t)."""
    return x * np.exp(-t_axis(len(x) / SR) * rate)


def soft_clip(x, drive=2.0):
    return np.tanh(x * drive) / np.tanh(drive)


def echo(x, delay_s=0.18, feedback=0.35, taps=4):
    out = np.concatenate([x, np.zeros(int(delay_s * SR * taps))])
    d = int(delay_s * SR)
    for k in range(1, taps + 1):
        out[k * d:k * d + len(x)] += x * feedback ** k
    return out


def mix(*parts):
    """Сложить звуки разной длины (короткие дополняются тишиной)."""
    n = max(len(p) for p in parts)
    out = np.zeros(n)
    for p in parts:
        out[:len(p)] += p
    return out


def concat(*parts, gap=0.0):
    g = np.zeros(int(gap * SR))
    seq = []
    for p in parts:
        seq += [p, g]
    return np.concatenate(seq[:-1] if gap else seq)


def loop_crossfade(x, fade_s=0.25):
    """Сшить конец с началом для бесшовного цикла."""
    f = int(fade_s * SR)
    head, tail = x[:f].copy(), x[-f:].copy()
    ramp = np.linspace(0, 1, f)
    y = x[:-f].copy()
    y[:f] = head * ramp + tail * (1 - ramp)
    return y


def norm(x, peak=0.7):
    m = np.max(np.abs(x))
    return x * (peak / m) if m > 0 else x


def save_ogg(x, path, peak=0.7):
    import soundfile as sf
    path = str(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    sf.write(path, norm(np.asarray(x, dtype=float), peak).astype(np.float32), SR, format="OGG", subtype="VORBIS")
    return path


def save_wav(x, path, peak=0.7):
    """WAV — прослушать на ПК пользователя без игры."""
    import soundfile as sf
    sf.write(str(path), norm(np.asarray(x, dtype=float), peak).astype(np.float32), SR)
    return str(path)


# ------------------------------------------------------------------ заготовки

def impact(f_start=110, f_end=38, seconds=1.2, click=0.6):
    """Тяжёлый удар: синус с провалом высоты + щелчок атаки."""
    t = t_axis(seconds)
    f = f_end + (f_start - f_end) * np.exp(-t * 18)
    body = decay(sine(f, seconds), 3.2)
    clk = lowpass(decay(noise(seconds), 90), 2500) * click
    return soft_clip(body * 1.2 + clk, 1.6)


def whoosh(seconds=0.6, lo=300, hi=3000):
    """Взмах/пролёт: шум с «проезжающей» полосой и нарастанием-спадом."""
    x = noise(seconds, "pink")
    t = t_axis(seconds) / seconds
    shape = np.sin(np.pi * t) ** 2
    return bandpass(x, lo, hi) * shape


def zap(seconds=0.35, f0=2400, f1=180):
    """Электрический разряд: пила с падающей частотой + треск."""
    x = saw(sweep(f0, f1, seconds), seconds) * 0.6 + highpass(noise(seconds), 3000) * 0.5
    return env(soft_clip(x, 2.5), 0.002, release=0.15)


def chime(freqs=(880, 1320, 1760), seconds=1.5, rate=3.0):
    """Звон/колокольчик: сумма синусов с экспоненциальным затуханием."""
    x = sum(sine(f, seconds) / (i + 1) for i, f in enumerate(freqs))
    return decay(env(x, 0.003, release=0.05), rate)


def pop(seconds=0.12, f0=900, f1=250):
    return env(sine(sweep(f0, f1, seconds), seconds), 0.001, release=0.08)


def rumble_loop(seconds=4.0, base=55.0):
    """Бесшовный гул: частоты кратны 1/seconds (при base=55 и 4 с — 220 периодов)."""
    t = t_axis(seconds * 2)
    k = 1 / seconds
    b = round(base / k) * k
    x = (0.6 * (2 * ((b * t) % 1) - 1) + 0.35 * np.sin(2 * np.pi * (b * 1.5) * t)
         + 0.4 * np.sin(2 * np.pi * (b - k) * t))
    x = lowpass(x, 900) * (0.8 + 0.2 * np.sin(2 * np.pi * k * 2 * t))
    return x[len(x) // 2:]  # вторая половина — фильтр уже «разогнан», стык ровный
