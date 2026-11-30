"""書き出しをグラフィック機能（GPU）で速くする

・NVIDIA（公式ドライバー）… h264_nvenc
・AMD / Intel（Radeon の内蔵グラフィックなど）… h264_vaapi
実際に小さな動画を作ってみて、うまくいったものだけ使う。だめなら今までどおり CPU（libx264）。
"""
from __future__ import annotations

import glob
import subprocess

from .busy import run as busy_run

_cache = {}


def _try(args):
    try:
        r = busy_run(args, capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect():
    """使える GPU の書き出し方法 → {"kind": "nvenc"|"vaapi", "device": ..., "label": ...} か None"""
    if "r" in _cache:
        return _cache["r"]
    res = None
    src = ["-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=0.5"]
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if _try(base + src + ["-vf", "format=yuv420p", "-c:v", "h264_nvenc", "-f", "null", "-"]):
        res = {"kind": "nvenc", "device": "", "label": "NVIDIA のグラフィック機能"}
    else:
        for dev in sorted(glob.glob("/dev/dri/renderD*")):
            if _try(base + ["-vaapi_device", dev] + src +
                    ["-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", "22", "-f", "null", "-"]):
                res = {"kind": "vaapi", "device": dev, "label": "グラフィック機能（VA-API）"}
                break
    _cache["r"] = res
    return res


def forget():
    _cache.pop("r", None)
