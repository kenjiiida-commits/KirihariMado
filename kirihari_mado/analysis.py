"""音と絵を調べる：波形（音の大きさ）・サムネイル・口パク・無音／静止の検出"""
from __future__ import annotations

from .busy import run as busy_run
import array
import os
import re
import subprocess

from PySide6.QtCore import QObject, QProcess, Signal
from PySide6.QtGui import QImage

try:
    import numpy as np
except ImportError:  # numpy が無くても動く（少し遅い）
    np = None

ENV_RATE = 30          # 1 秒あたりの波形の点の数
_SR = 3000             # 波形用に読み込むときのサンプリング周波数
_PER = _SR // ENV_RATE

ENV_CACHE: dict[str, list[float]] = {}     # path -> 音の大きさ（RMS）
_LIP_CACHE: dict = {}


def env_args(path):
    return ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1", "-ar", str(_SR),
            "-f", "f32le", "-"]


def parse_env(raw: bytes) -> list[float]:
    n = len(raw) // 4
    if n == 0:
        return []
    if np is not None:
        a = np.frombuffer(raw[:n * 4], dtype=np.float32)
        m = len(a) // _PER
        if m == 0:
            return [float(np.sqrt(np.mean(a * a)))]
        b = a[:m * _PER].reshape(m, _PER)
        return np.sqrt((b * b).mean(axis=1)).astype(float).tolist()
    a = array.array("f")
    a.frombytes(raw[:n * 4])
    out = []
    for i in range(0, len(a), _PER):
        s = a[i:i + _PER]
        out.append((sum(x * x for x in s) / len(s)) ** 0.5)
    return out


def envelope_sync(path: str) -> list[float]:
    """すぐに波形が必要なとき（書き出し）"""
    if path in ENV_CACHE:
        return ENV_CACHE[path]
    try:
        raw = busy_run(env_args(path), capture_output=True, timeout=600).stdout
        env = parse_env(raw)
    except Exception:
        env = []
    ENV_CACHE[path] = env
    return env


def lip_frames(env: list[float], sens: int) -> list[bool]:
    """口を開けるかどうか（1/30 秒ごと）。
    sens: 1（鈍い）〜10（敏感）。ずっと開きっぱなしにならないよう、ときどき閉じる"""
    key = (id(env), len(env), sens)
    if key in _LIP_CACHE:
        return _LIP_CACHE[key]
    if not env:
        return []
    peak = max(env) or 1.0
    k = 0.55 - 0.05 * max(1, min(10, sens))        # sens=5 → 0.30
    thr = max(0.004, peak * k)
    raw = [v > thr for v in env]
    out = []
    run = 0
    for o in raw:
        if o:
            run += 1
            out.append((run - 1) % 6 < 4)   # 4 コマ開いて 2 コマ閉じる
        else:
            run = 0
            out.append(False)
    if len(_LIP_CACHE) > 200:
        _LIP_CACHE.clear()
    _LIP_CACHE[key] = out
    return out


def open_intervals(proj, cast) -> list[tuple[float, float]]:
    """そのキャストの口が開いている時間（書き出し用）"""
    sens = cast.sens
    spans = []
    for v in proj.voices:
        c = proj.cast_of_voice(v)
        if c is None or c.uid != cast.uid:
            continue
        fr = lip_frames(envelope_sync(v.path), sens)
        n = min(len(fr), int(v.length * ENV_RATE) + 1)
        i = 0
        while i < n:
            if fr[i]:
                j = i
                while j < n and fr[j]:
                    j += 1
                spans.append((v.start + i / ENV_RATE, v.start + j / ENV_RATE))
                i = j
            else:
                i += 1
    spans.sort()
    merged = []
    for s, e in spans:
        if merged and s <= merged[-1][1] + 1e-3:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


class MediaCache(QObject):
    """波形とサムネイルを裏で作る（画面が固まらないように）"""
    updated = Signal()

    def __init__(self, workdir, parent=None):
        super().__init__(parent)
        self.workdir = workdir
        self.thumbs_: dict[str, tuple[float, list[QImage]]] = {}
        self.queue: list[tuple] = []
        self.busy: set = set()
        self.running = 0

    def envelope(self, path):
        if path in ENV_CACHE:
            return ENV_CACHE[path]
        self._request(("env", path))
        return None

    def thumbs(self, path, duration):
        if path in self.thumbs_:
            return self.thumbs_[path]
        self._request(("thumb", path, duration))
        return None

    def _request(self, job):
        key = job[:2]
        if key in self.busy:
            return
        self.busy.add(key)
        self.queue.append(job)
        self._pump()

    def _pump(self):
        while self.running < 2 and self.queue:
            job = self.queue.pop(0)
            self.running += 1
            proc = QProcess(self)
            buf = bytearray()
            if job[0] == "env":
                args = env_args(job[1])
                proc.readyReadStandardOutput.connect(lambda p=proc, b=buf: self._read(p, b))
            else:
                path, dur = job[1], job[2]
                step = max(1.0, dur / 200.0)
                d = os.path.join(self.workdir, "thumbs", str(abs(hash(path))))
                os.makedirs(d, exist_ok=True)
                for f in os.listdir(d):
                    os.remove(os.path.join(d, f))
                args = ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-an",
                        "-vf", f"fps=1/{step:.3f},scale=-2:54", "-q:v", "6", os.path.join(d, "%05d.jpg")]
                job = job + (step, d)
            proc.finished.connect(lambda code, st, p=proc, j=job, b=buf: self._done(p, j, b))
            proc.start(args[0], args[1:])

    @staticmethod
    def _read(proc, buf):
        try:
            buf.extend(bytes(proc.readAllStandardOutput()))
        except RuntimeError:
            pass

    def stop_all(self):
        """終了するときに、裏で動いている処理を止める"""
        self.queue.clear()
        for proc in self.findChildren(QProcess):
            try:
                proc.finished.disconnect()
                proc.kill()
                proc.waitForFinished(1000)
            except (RuntimeError, TypeError):
                pass

    def _done(self, proc, job, buf):
        try:
            self._done2(proc, job, buf)
        except RuntimeError:
            pass

    def _done2(self, proc, job, buf):
        self.running -= 1
        if job[0] == "env":
            buf.extend(bytes(proc.readAllStandardOutput()))
            ENV_CACHE[job[1]] = parse_env(bytes(buf))
        else:
            _, path, _, step, d = job
            imgs = [QImage(os.path.join(d, f)) for f in sorted(os.listdir(d)) if f.endswith(".jpg")]
            self.thumbs_[path] = (step, [i for i in imgs if not i.isNull()])
        self.busy.discard(job[:2])
        proc.deleteLater()
        self.updated.emit()
        self._pump()


# ---------------------------------------------------------------------
# 無音・静止の検出
# ---------------------------------------------------------------------
MODES = ["sound", "freeze", "both"]


def detect_args(path, in_s, length, mode, noise_db, min_dur):
    a = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-ss", f"{in_s:.3f}", "-t", f"{length:.3f}", "-i", path]
    if mode in ("sound", "both"):
        a += ["-af", f"silencedetect=n={noise_db}dB:d={min_dur:.2f}"]
    else:
        a += ["-an"]
    if mode in ("freeze", "both"):
        a += ["-vf", f"scale=320:-2,freezedetect=n=-55dB:d={min_dur:.2f}"]
    else:
        a += ["-vn"]
    a += ["-progress", "pipe:1", "-f", "null", "-"]
    return a


def _pairs(text, start_key, end_key, length):
    starts = [float(x) for x in re.findall(start_key + r":\s*(-?[\d.]+)", text)]
    ends = [float(x) for x in re.findall(end_key + r":\s*(-?[\d.]+)", text)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else length
        out.append((max(0.0, s), min(length, e)))
    return out


def _intersect(a, b):
    out = []
    i = j = 0
    while i < len(a) and j < len(b):
        s, e = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if e > s:
            out.append((s, e))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def parse_detect(text, mode, length, min_dur):
    snd = _pairs(text, "silence_start", "silence_end", length)
    frz = _pairs(text, "freeze_start", "freeze_end", length)
    if mode == "sound":
        cuts = snd
    elif mode == "freeze":
        cuts = frz
    else:
        cuts = [c for c in _intersect(snd, frz) if c[1] - c[0] >= min_dur]
    return cuts


def keep_segments(cuts, length, pad):
    """切る区間から、残す区間を求める（前後に少し余白を残す）"""
    keep = []
    pos = 0.0
    for s, e in cuts:
        cs = s + pad if s > 0.01 else 0.0          # 先頭の無音は余白なしで切る
        ce = e - pad if e < length - 0.01 else length
        if ce - cs < 0.1:
            continue
        if cs > pos + 0.05:
            keep.append((pos, cs))
        pos = max(pos, ce)
    if length - pos > 0.05:
        keep.append((pos, length))
    return keep
