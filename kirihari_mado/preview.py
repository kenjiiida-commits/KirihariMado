"""プレビュー：タイムラインのとおりに、映像・テロップ・声・BGM をその場で再生する"""
from __future__ import annotations

from PySide6.QtCore import QObject, QElapsedTimer, QRectF, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPixmap, QTransform
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsTextItem, QGraphicsView)

from .analysis import ENV_RATE, lip_frames
from .rig import blink_level, frame_path, mouth_levels, rig_ok
from .looks import HOP_SIZE, Timeline, darken
from .render import bgm_segments, telop_image


class MediaSlot(QObject):
    """1 つの再生機。ファイルの切り替えと「あるべき位置」への追従をする"""

    def __init__(self, parent, video_output=None, loop=False):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        if video_output is not None:
            self.player.setVideoOutput(video_output)
        if loop:
            self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.path = None
        self.ready = False
        self.pending = None
        self.key = None            # 何を再生しているか（声の uid など）
        self.player.mediaStatusChanged.connect(self._status)

    def _status(self, st):
        if st in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia) and not self.ready:
            self.ready = True
            if self.pending:
                pos, play = self.pending
                self.pending = None
                self.sync(self.path, pos, play)

    def load(self, path):
        if path != self.path:
            self.path = path
            self.ready = False
            self.player.setSource(QUrl.fromLocalFile(path) if path else QUrl())

    def sync(self, path, pos_s, play, tol=0.3):
        self.load(path)
        if not self.ready:
            self.pending = (pos_s, play)
            return
        cur = self.player.position() / 1000.0
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if play:
            if not playing:
                self.player.setPosition(int(pos_s * 1000))
                self.player.play()
            elif abs(cur - pos_s) > tol:
                self.player.setPosition(int(pos_s * 1000))
        else:
            if self.player.playbackState() != QMediaPlayer.PlaybackState.PausedState:
                self.player.pause()
            if abs(cur - pos_s) > 0.02:
                self.player.setPosition(int(pos_s * 1000))

    def set_rate(self, r):
        if abs(self.player.playbackRate() - r) > 1e-3:
            self.player.setPlaybackRate(r)

    def pause(self):
        self.pending = None
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()

    def stop(self):
        self.pending = None
        self.key = None
        self.player.stop()

    def set_volume(self, v):
        self.audio.setVolume(max(0.0, min(1.0, v)))


class PreviewView(QGraphicsView):
    files_dropped = Signal(list)
    item_pressed = Signal(object)            # 立ち絵などをつかんだ（その物）
    item_moved = Signal(object, float, float)  # 動かし終わった（物, 横の移動 px, 縦の移動 px）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drag = None
        self.setMouseTracking(True)
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setBackgroundBrush(QBrush(QColor("#0c0c0d")))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setAcceptDrops(True)
        self.bg = self.scene_.addRect(QRectF(0, 0, 1920, 1080), Qt.PenStyle.NoPen, QBrush(QColor("#000")))
        # 映像はこの枠の中だけに見える（ズームしてもはみ出さない）
        self.frame = QGraphicsRectItem(QRectF(0, 0, 1920, 1080))
        self.frame.setPen(Qt.PenStyle.NoPen)
        self.frame.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)
        self.scene_.addItem(self.frame)
        self.video = QGraphicsVideoItem(self.frame)
        self.image = QGraphicsPixmapItem(self.frame)
        self.image.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.pools: dict[str, list[QGraphicsPixmapItem]] = {}
        self.hint = QGraphicsTextItem()
        self.hint.setDefaultTextColor(QColor("#9aa0a8"))
        self.scene_.addItem(self.hint)
        self.set_resolution(1920, 1080)

    def set_resolution(self, W, H):
        self.W, self.H = W, H
        self.scene_.setSceneRect(0, 0, W, H)
        self.bg.setRect(QRectF(0, 0, W, H))
        self.frame.setRect(QRectF(0, 0, W, H))
        self.video.setSize(QSizeF(W, H))
        f = QFont()
        f.setPixelSize(int(min(W, H) * 0.045))
        self.hint.setFont(f)
        self.hint.setTextWidth(W * 0.8)
        self.hint.setHtml("<div align='center'>ここに 動画・画像・声(.wav)・BGM を<br>"
                          "ドラッグして入れられます<br><br>"
                          "<span style='font-size:70%'>または 右の「はじめかた」のボタンから</span></div>")
        self.hint.setPos(W * 0.1, H * 0.32)
        self.fit()

    def fit(self):
        self.fitInView(self.scene_.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def show_pool(self, name, items, z):
        """items: [(QPixmap, x, y)] を重ねて表示（立ち絵 z=5・画像 z=7・テロップ z=10）"""
        pool = self.pools.setdefault(name, [])
        while len(pool) < len(items):
            it = QGraphicsPixmapItem()
            it.setZValue(z)
            it.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            self.scene_.addItem(it)
            pool.append(it)
        for k, it in enumerate(pool):
            if k < len(items):
                pm, x, y = items[k][:3]
                obj = items[k][3] if len(items[k]) > 3 else None
                if self._drag and self._drag["item"] is it and self._drag["obj"] is obj:
                    x += self._drag["dx"]       # つかんで動かしている最中
                    y += self._drag["dy"]
                it.setData(0, obj)
                it.setPixmap(pm)
                it.setPos(x, y)
                it.show()
            else:
                it.setData(0, None)
                it.hide()

    # ---- 立ち絵・画像・テロップをつかんで動かす ----
    def _pick(self, pos):
        sp = self.mapToScene(pos)
        best = None
        for name in ("telop", "overlay", "chara"):
            for it in self.pools.get(name, []):
                if not it.isVisible() or it.data(0) is None:
                    continue
                lp = it.mapFromScene(sp)
                pm = it.pixmap()
                if not it.boundingRect().contains(lp):
                    continue
                # 透明な所はつかめない（立ち絵のすき間で下の物をつかめるように）
                img = self._alpha_img(pm)
                ix, iy = int(lp.x()), int(lp.y())
                if 0 <= ix < img.width() and 0 <= iy < img.height() and img.pixelColor(ix, iy).alpha() < 20 \
                        and name != "telop":
                    continue
                if best is None or it.zValue() > best.zValue():
                    best = it
        return best

    def _alpha_img(self, pm):
        c = getattr(self, "_aimg", None)
        if c is None or c[0] != pm.cacheKey():
            self._aimg = c = (pm.cacheKey(), pm.toImage())
        return c[1]

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            it = self._pick(e.position().toPoint())
            if it is not None:
                self._drag = {"item": it, "obj": it.data(0), "start": self.mapToScene(e.position().toPoint()),
                              "base": it.pos(), "dx": 0.0, "dy": 0.0}
                self.item_pressed.emit(it.data(0))
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        d = self._drag
        if d is not None:
            sp = self.mapToScene(e.position().toPoint())
            d["dx"] = sp.x() - d["start"].x()
            d["dy"] = sp.y() - d["start"].y()
            d["item"].setPos(d["base"].x() + d["dx"], d["base"].y() + d["dy"])
            e.accept()
            return
        over = self._pick(e.position().toPoint()) is not None
        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if over else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        d = self._drag
        if d is not None and e.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            if abs(d["dx"]) > 1 or abs(d["dy"]) > 1:
                self.item_moved.emit(d["obj"], d["dx"], d["dy"])
            e.accept()
            return
        super().mouseReleaseEvent(e)

    # ドラッグ＆ドロップ
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        self.files_dropped.emit([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])


class Engine(QObject):
    """再生のかなめ。再生位置 t を持ち、各再生機を t に合わせる"""
    tick = Signal(float)
    playing_changed = Signal(bool)

    def __init__(self, view: PreviewView, parent=None, cache=None):
        super().__init__(parent)
        self.proxy = None           # 重い動画の軽いコピー（ProxyMaker）
        self.view = view
        self.cache = cache
        self._chara_cache = {}
        self.proj = None
        self.t = 0.0
        self.playing = False
        self.vslot = MediaSlot(self, view.video)
        self.voslots = [MediaSlot(self), MediaSlot(self)]     # 声（掛け合いで重なっても 2 つまで）
        self.seslots = [MediaSlot(self), MediaSlot(self)]     # 効果音
        self.bslot = MediaSlot(self, loop=True)
        self.clock = QElapsedTimer()
        self.t_at_start = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self._on_timer)
        self._img_cache = {}
        self._telop_cache = {}
        self._bgm_len = 0.0
        self.bslot.player.durationChanged.connect(lambda d: setattr(self, "_bgm_len", d / 1000.0))

    def set_project(self, p):
        self.pause()
        self.proj = p
        self.view.set_resolution(p.width, p.height)
        self._telop_cache.clear()
        self._img_cache.clear()
        self.refresh()

    def set_resolution(self, W, H):
        self.view.set_resolution(W, H)
        self._chara_cache.clear()
        self._telop_cache.clear()
        self._img_cache.clear()
        self.refresh()

    # ---- 再生の操作 ----
    def play(self):
        if not self.proj:
            return
        total = self.proj.total_length()
        if total <= 0:
            return
        if self.t >= total - 0.05:
            self.t = 0.0
        self.playing = True
        self.t_at_start = self.t
        self.clock.start()
        self.timer.start()
        self.playing_changed.emit(True)
        self.refresh()

    def pause(self):
        if not self.playing:
            return
        self.playing = False
        self.timer.stop()
        for s in [self.vslot, self.bslot] + self.voslots + self.seslots:
            s.pause()
        self.playing_changed.emit(False)
        self.refresh()

    def toggle(self):
        self.pause() if self.playing else self.play()

    def seek(self, t):
        self.t = max(0.0, t)
        if self.playing:
            self.t_at_start = self.t
            self.clock.restart()
        self.refresh()
        self.tick.emit(self.t)

    def _on_timer(self):
        self.t = self.t_at_start + self.clock.elapsed() / 1000.0
        total = self.proj.total_length()
        if self.t >= total:
            self.t = total
            self.pause()
        else:
            self.refresh()
        self.tick.emit(self.t)

    # ---- 絵と音を t に合わせる ----
    def clip_at(self, t):
        acc = 0.0
        clips = self.proj.clips
        for i, c in enumerate(clips):
            if t < acc + c.length:
                return i, t - acc
            acc += c.length
        if clips:  # 動画より後ろ：最後の絵のまま
            return len(clips) - 1, clips[-1].length - 0.04
        return None, 0.0

    def _image(self, path):
        pm = self._img_cache.get(path)
        if pm is None:
            pm = QPixmap(path)
            if not pm.isNull():
                pm = pm.scaled(self.view.W, self.view.H, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
            self._img_cache[path] = pm
        return pm

    def _telop(self, tp):
        W, H = self.view.W, self.view.H
        key = (tp.text, tp.size, tp.color, tp.outline, tp.box, tp.position, tp.dx, tp.dy,
               getattr(tp, "align", "center"), W, H)
        v = self._telop_cache.get(key)
        if v is None:
            img, x, y = telop_image(tp, W, H)
            v = (QPixmap.fromImage(img), x, y)
            if len(self._telop_cache) > 300:
                self._telop_cache.clear()
            self._telop_cache[key] = v
        return v

    def _assign(self, slots, items):
        """再生するもの [(key, path, pos, volume)] を再生機に割り当てる"""
        keys = {k for k, *_ in items}
        free = []
        for sl in slots:
            if sl.key not in keys:
                sl.pause()
                sl.key = None
                free.append(sl)
        for key, path, pos, vol in items:
            sl = next((x for x in slots if x.key == key), None)
            if sl is None:
                if not free:
                    continue
                sl = free.pop(0)
                sl.key = key
            sl.set_volume(min(1.0, vol))
            sl.sync(path, pos, True, tol=0.25)

    def _overlay_pm(self, path, scale):
        key = ("ov", path, scale, self.view.W)
        pm = self._chara_cache.get(key)
        if pm is None:
            pm = QPixmap(path)
            if not pm.isNull():
                pm = pm.scaledToWidth(max(2, int(self.view.W * scale)), Qt.TransformationMode.SmoothTransformation)
            self._chara_cache[key] = pm
        return pm

    def _chara_pm(self, path, size, flip, dim=False):
        key = (path, size, flip, self.view.H, dim)
        pm = self._chara_cache.get(key)
        if pm is None:
            pm = QPixmap(path)
            if not pm.isNull():
                pm = pm.scaledToHeight(max(2, int(self.view.H * size)), Qt.TransformationMode.SmoothTransformation)
                if flip:
                    pm = pm.transformed(QTransform().scale(-1, 1))
                if dim:
                    pm = QPixmap.fromImage(darken(pm.toImage()))
            if len(self._chara_cache) > 120:
                self._chara_cache.clear()
            self._chara_cache[key] = pm
        return pm

    def rig_state(self, t, cast):
        """1 枚の絵から作った口パク：(口 0〜2, 目 0〜2)"""
        e = blink_level(t, cast.blink_every if cast.blink else 0, cast.uid)
        voice = next((v for v in self.proj.voices if v.start <= t < v.end
                      and (self.proj.cast_of_voice(v) is cast)), None)
        if voice is None:
            return 0, e
        env = self.cache.envelope(voice.path) if self.cache else None
        if env:
            lv = mouth_levels(env, cast.sens)
            i = int((t - voice.start) * ENV_RATE)
            return (lv[i] if 0 <= i < len(lv) else 0), e
        return [0, 1, 2, 1][int(t * 12) % 4], e

    def speaking(self, t, cast):
        """t の時点で、そのキャストが口を開けるか"""
        voice = next((v for v in self.proj.voices if v.start <= t < v.end
                      and (self.proj.cast_of_voice(v) is cast)), None)
        if voice is None:
            return False
        env = self.cache.envelope(voice.path) if self.cache else None
        if env:
            fr = lip_frames(env, cast.sens)
            i = int((t - voice.start) * ENV_RATE)
            return 0 <= i < len(fr) and fr[i]
        return int(t * 8) % 2 == 0      # 波形の準備中はとりあえずパクパク

    def refresh(self):
        P = self.proj
        if P is None:
            return
        t, play = self.t, self.playing
        empty = not (P.clips or P.voices or P.telops or P.bgm.path or P.casts or P.overlays)
        self.view.hint.setVisible(empty)

        # 映像
        i, local = self.clip_at(t)
        beyond = t >= P.video_length()
        if i is None:
            self.view.video.hide()
            self.view.image.hide()
            self.vslot.pause()
        else:
            c = P.clips[i]
            if c.kind == "image":
                self.vslot.pause()
                self.view.video.hide()
                pm = self._image(c.path)
                self.view.image.setPixmap(pm)
                self.view.image.setPos((self.view.W - pm.width()) / 2, (self.view.H - pm.height()) / 2)
                self.view.image.show()
            else:
                self.view.image.hide()
                self.view.video.show()
                self.vslot.set_volume(c.volume if c.has_audio else 0.0)
                src = self.proxy.get(c.path) if self.proxy is not None else c.path
                sp = max(0.25, c.speed) if c.kind == "video" else 1.0
                self.vslot.set_rate(sp)
                self.vslot.sync(src, c.in_s + max(0.0, local) * sp, play and not beyond)

        # ズーム
        z, zx, zy = 1.0, 0.5, 0.5
        for o in P.overlays:
            if o.kind == "zoom" and o.start <= t < o.end:
                ramp = min(1.0, min(t - o.start, o.end - t) / 0.35)
                z, zx, zy = 1 + (o.zoom - 1) * ramp, o.x, o.y
                break
        W, H = self.view.W, self.view.H
        tr = QTransform()
        if z > 1.001:
            ox, oy = (W - W / z) * zx, (H - H / z) * zy
            tr.translate(-ox * z, -oy * z)
            tr.scale(z, z)
        self.view.video.setTransform(tr)
        self.view.image.setTransform(tr)

        # 立ち絵（キャストごと）：表情・話している人を目立たせる
        TL = Timeline(P)
        charas = []
        for ch in P.casts:
            if not ch.path:
                continue
            lk = TL.look(ch, t)
            dy = 0
            if rig_ok(lk.rig_dir):
                m, _e = self.rig_state(t, ch)
                e = blink_level(t, lk.blink_every if lk.blink else 0, ch.uid)
                path = frame_path(lk.rig_dir, m, e)
            else:
                talk = self.speaking(t, ch)
                path = lk.path
                if talk and lk.path_open:
                    path = lk.path_open
                elif talk:
                    dy = -max(2, int(H * 0.015))
            dim = TL.dim(ch, t)
            pm = self._chara_pm(path, ch.size, ch.flip, dim)
            if pm is None or pm.isNull():
                pm = self._chara_pm(ch.path, ch.size, ch.flip, dim)
                if pm is None or pm.isNull():
                    continue
            dy -= int(H * HOP_SIZE * TL.hop(ch, t))
            mx = int(W * 0.02)
            x = {"left": mx, "center": (W - pm.width()) // 2}.get(ch.position, W - pm.width() - mx) + int(W * ch.dx)
            charas.append((pm, x, H - pm.height() + dy + int(H * ch.dy), ch))
        self.view.show_pool("chara", charas, 5)

        # 重ねる画像
        ims = []
        for o in P.overlays:
            if o.kind == "image" and o.start <= t < o.end and o.path:
                pm = self._overlay_pm(o.path, o.scale)
                if not pm.isNull():
                    ims.append((pm, int(o.x * W - pm.width() / 2), int(o.y * H - pm.height() / 2), o))
        self.view.show_pool("overlay", ims, 7)

        # テロップ
        self.view.show_pool("telop", [self._telop(tp) + (tp,) for tp in P.telops
                                      if tp.start <= t < tp.end and tp.text.strip()], 10)

        # 声（重なっていれば 2 つまで）
        active = [v for v in P.voices if v.start <= t < v.end][:2] if play else []
        self._assign(self.voslots, [(v.uid, v.path, t - v.start, v.volume) for v in active])
        voice = active[0] if active else None

        # 効果音
        ses = [o for o in P.overlays if o.kind == "sound" and o.start <= t < o.end][:2] if play else []
        self._assign(self.seslots, [(o.uid, o.path, t - o.start, o.volume) for o in ses])

        # BGM（途中で曲を切り替えられる）
        b = P.bgm
        total = P.total_length()
        seg = next((x for x in bgm_segments(P, total) if x[0] <= t < x[1]), None)
        if play and seg:
            t0, t1, path, vol0 = seg
            vol = vol0 * (0.35 if (b.duck and voice is not None) else 1.0)
            if b.fade_out > 0 and t > total - b.fade_out:
                vol *= max(0.0, (total - t) / b.fade_out)
            self.bslot.set_volume(min(1.0, vol * 1.6))
            if self.bslot.key != path:
                self.bslot.key = path
                self._bgm_len = 0.0
            pos = (t - t0) % self._bgm_len if self._bgm_len > 0 else (t - t0)
            self.bslot.sync(path, pos, True, tol=0.5)
        else:
            self.bslot.pause()
