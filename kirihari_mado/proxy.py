"""重い動画の「作業用の軽いコピー」を裏で作る

4K や高ビットレートの録画は、そのままだとプレビューがカクカクしたり止まったりする。
プレビューだけ軽いコピー（横 1280・30fps）で動かし、書き出しは元の動画を使う。
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from PySide6.QtCore import QObject, QProcess, Signal

PROXY_DIR = os.path.join(os.path.expanduser("~"), ".cache", "kirihari-mado", "proxy")

# これを超えたら「重い」とみなす
MAX_PIXELS = 1920 * 1080 * 1.05
MAX_BITRATE = 20_000_000     # 20 Mbps
MAX_FPS = 35


def proxy_path(src):
    try:
        st = os.stat(src)
    except OSError:
        return None
    h = hashlib.sha1(f"{os.path.abspath(src)}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8")).hexdigest()[:20]
    return os.path.join(PROXY_DIR, h + ".mp4")


def is_heavy(info):
    """ffprobe の JSON から、重い動画かどうか"""
    fmt = info.get("format", {})
    for s in info.get("streams", []):
        if s.get("codec_type") != "video" or s.get("disposition", {}).get("attached_pic", 0):
            continue
        w, h = int(s.get("width") or 0), int(s.get("height") or 0)
        if w * h > MAX_PIXELS:
            return True
        try:
            num, den = (s.get("avg_frame_rate") or "0/1").split("/")
            if float(den) and float(num) / float(den) > MAX_FPS:
                return True
        except ValueError:
            pass
        try:
            br = float(s.get("bit_rate") or fmt.get("bit_rate") or 0)
        except ValueError:
            br = 0
        if br > MAX_BITRATE:
            return True
        return False
    return False


def clean_old(days=30):
    """しばらく使っていないコピーを消す"""
    try:
        now = time.time()
        for n in os.listdir(PROXY_DIR):
            p = os.path.join(PROXY_DIR, n)
            if n.endswith(".part.mp4") or now - os.path.getmtime(p) > days * 86400:
                os.remove(p)
    except OSError:
        pass


class ProxyMaker(QObject):
    started = Signal(str)      # 元の動画
    ready = Signal(str)        # 元の動画（コピーができた）
    failed = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        os.makedirs(PROXY_DIR, exist_ok=True)
        clean_old()
        self.state: dict[str, str] = {}     # 元の動画 → "checking" / "light" / "making" / "ready" / "failed"
        self.queue: list[str] = []
        self.proc = None
        self.cur = None
        self.enabled = True

    def get(self, src):
        """プレビューで使うファイル（コピーがあればコピー、なければ元の動画）"""
        if not self.enabled or not src:
            return src
        st = self.state.get(src)
        if st == "ready":
            p = proxy_path(src)
            if p and os.path.exists(p):
                return p
            self.state.pop(src, None)
            st = None
        if st is None:
            p = proxy_path(src)
            if p and os.path.exists(p):
                self.state[src] = "ready"
                try:
                    os.utime(p)
                except OSError:
                    pass
                return p
            self.state[src] = "queued"
            self.queue.append(src)
            self._pump()
        return src

    def busy(self):
        return self.cur is not None or bool(self.queue)

    def _pump(self):
        if self.proc is not None or not self.queue:
            return
        src = self.queue.pop(0)
        self.cur = src
        self.state[src] = "checking"
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        self.proc.finished.connect(self._probed)
        self.proc.start("ffprobe", ["-v", "error", "-print_format", "json", "-show_format", "-show_streams", src])

    def _probed(self, *_):
        src, proc = self.cur, self.proc
        out = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        proc.deleteLater()
        self.proc = None
        try:
            info = json.loads(out or "{}")
        except ValueError:
            info = {}
        if not is_heavy(info):
            self.state[src] = "light"
            self.cur = None
            self._pump()
            return
        dst = proxy_path(src)
        if not dst:
            self.state[src] = "light"
            self.cur = None
            self._pump()
            return
        part = dst[:-4] + ".part.mp4"
        self.state[src] = "making"
        self.started.emit(src)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.finished.connect(lambda code, _st, s=src, d=dst, p=part: self._made(code, s, d, p))
        self.proc.start("ffmpeg", [
            "-y", "-loglevel", "error", "-i", src,
            "-map", "0:v:0", "-map", "0:a?",
            "-vf", "scale=w='min(1280,iw)':h=-2,fps=30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "15", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", part])

    def _made(self, code, src, dst, part):
        log = bytes(self.proc.readAll()).decode("utf-8", "replace") if self.proc else ""
        if self.proc:
            self.proc.deleteLater()
        self.proc = None
        self.cur = None
        if code == 0 and os.path.exists(part):
            try:
                os.replace(part, dst)
                self.state[src] = "ready"
                self.ready.emit(src)
            except OSError as e:
                self.state[src] = "failed"
                self.failed.emit(src, str(e))
        else:
            try:
                os.remove(part)
            except OSError:
                pass
            self.state[src] = "failed"
            self.failed.emit(src, log[-300:])
        self._pump()

    def stop_all(self):
        self.queue.clear()
        if self.proc is not None:
            self.proc.kill()
            self.proc.waitForFinished(2000)
