"""ファイルの長さを調べる（ffprobe）・VOICEVOX のセリフを読む"""
from __future__ import annotations

from .busy import run as busy_run
import json
import os
import re
import shutil
import subprocess

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".mts", ".ts", ".flv", ".wmv", ".mpg", ".mpeg"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
VOICE_EXT = {".wav"}
AUDIO_EXT = {".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wav"}


def ext(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def tools_ok() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def probe(path: str) -> dict:
    """長さ・映像/音声の有無を返す"""
    info = {"duration": 0.0, "has_video": False, "has_audio": False}
    try:
        out = busy_run(
            ["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=30,
        ).stdout
        d = json.loads(out or "{}")
    except Exception:
        return info
    try:
        info["duration"] = float(d.get("format", {}).get("duration", 0) or 0)
    except ValueError:
        pass
    for s in d.get("streams", []):
        t = s.get("codec_type")
        if t == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0:
            info["has_video"] = True
        elif t == "audio":
            info["has_audio"] = True
        if not info["duration"]:
            try:
                info["duration"] = float(s.get("duration", 0) or 0)
            except ValueError:
                pass
    return info


def voicevox_text(wav_path: str) -> str:
    """VOICEVOX のセリフを探す。
    1) 同じ名前の .txt（VOICEVOX の「テキストファイルを書き出し」）
    2) ファイル名「001_ずんだもん（ノーマル）_こんにちは….wav」の 3 つ目以降
    """
    txt = os.path.splitext(wav_path)[0] + ".txt"
    if os.path.exists(txt):
        for enc in ("utf-8-sig", "utf-8", "cp932"):
            try:
                with open(txt, encoding=enc) as f:
                    s = f.read().strip()
                if s:
                    return s
            except (UnicodeDecodeError, OSError):
                continue
    stem = os.path.splitext(os.path.basename(wav_path))[0]
    parts = stem.split("_")
    if len(parts) >= 3 and re.fullmatch(r"\d+", parts[0]):
        s = "_".join(parts[2:]).rstrip("…").strip()
        return s
    return ""


def fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:05.2f}"


def parse_srt(path):
    """字幕ファイル（.srt）を読む → [(始まり秒, 終わり秒, 文字)]"""
    import re
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read().replace("\r\n", "\n").replace("\r", "\n")
    tm = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")

    def sec(h, m, s, ms):
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = tm.search(line)
            if m:
                body = "\n".join(lines[i + 1:]).strip()
                if body:
                    out.append((sec(*m.groups()[:4]), sec(*m.groups()[4:]), body))
                break
    if not out and text.strip():
        raise ValueError("字幕の時間（00:00:01,000 --> 00:00:03,000 の形）が見つかりません")
    return out
