"""プロジェクトのデータ（素材・声・テロップ・BGM）"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict


def new_uid() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class Clip:
    """映像トラックに順番に並ぶ素材（動画 または 静止画）"""
    path: str
    kind: str = "video"          # "video" / "image"
    in_s: float = 0.0            # 使い始める位置（元ファイルの秒）
    out_s: float = 5.0           # 使い終わる位置（元ファイルの秒）
    src_duration: float = 5.0    # 元ファイルの長さ（静止画は 0）
    has_audio: bool = False
    volume: float = 1.0          # 素材の音の大きさ（0〜2）
    uid: str = field(default_factory=new_uid)
    speed: float = 1.0           # 再生の速さ（0.5〜2。1 より小さいとゆっくり）

    @property
    def length(self) -> float:
        """タイムラインの上での長さ（速さを変えると変わる）"""
        sp = self.speed if self.kind == "video" else 1.0
        return max(0.05, (self.out_s - self.in_s) / max(0.25, sp))


@dataclass
class Voice:
    """声（VOICEVOX などで作った音声ファイル）"""
    path: str
    start: float = 0.0           # 動画全体の中での開始秒
    length: float = 1.0
    text: str = ""
    volume: float = 1.0
    cast: str = ""               # 話す人（キャストの名前）。空なら 1 人目
    uid: str = field(default_factory=new_uid)
    face: str = ""               # このセリフからの表情（キャストの faces の ID。空ならふだんの絵）

    @property
    def end(self) -> float:
        return self.start + self.length


@dataclass
class Telop:
    """テロップ（字幕）"""
    text: str = "テロップ"
    start: float = 0.0
    end: float = 3.0
    position: str = "bottom"     # "bottom" / "top" / "center"
    size: int = 64               # 1080p のときの文字の大きさ(px)
    color: str = "#ffffff"
    outline: str = "#000000"
    box: bool = False            # 半透明の帯を敷く
    dx: float = 0.0              # 左右にずらす（画面の幅に対する割合。＋で右）
    dy: float = 0.0              # 上下にずらす（画面の高さに対する割合。＋で下）
    voice_uid: str = ""          # 声とつながっている場合、その声の uid
    align: str = "center"        # 横の置き場所 "center" / "left" / "right"
    uid: str = field(default_factory=new_uid)


@dataclass
class Bgm:
    path: str = ""
    volume: float = 0.15
    fade_out: float = 2.0
    duck: bool = True            # 声が出ている間は BGM を小さくする
    credit: str = ""             # BGM のクレジット（概要欄に入る）
    # 途中で曲を切り替える：[{"start": 秒, "path": 曲（空なら音なし）, "volume": 0〜1, "credit": ""}]
    parts: list = field(default_factory=list)


@dataclass
class Chara:
    """立ち絵（口パク）"""
    path: str = ""               # 口を閉じた画像
    path_open: str = ""          # 口を開けた画像（なくてもよい）
    position: str = "right"      # "right" / "left" / "center"
    size: float = 0.6            # 画面の高さに対する大きさ
    flip: bool = False           # 左右反転
    sens: int = 5                # 口パクの感度 1〜10


@dataclass
class Thumb:
    """YouTube のサムネイル"""
    bg: str = ""
    darken: int = 15
    text1: str = ""
    size1: int = 170
    color1: str = "#ffe600"
    outline1: str = "#000000"
    outer1: str = "#ffffff"
    vpos1: str = "bottom"        # "bottom" / "center" / "top"
    halign1: str = "center"      # "center" / "left" / "right"
    text2: str = ""
    color2: str = "#ffffff"
    band2: str = "#e53935"
    vpos2: str = "top"           # "top" / "bottom"
    show_chara: bool = True
    chara_border: bool = True
    chara_side: str = "right"
    chara_size: float = 0.95
    chara_flip: bool = False
    chara_path: str = ""         # 空なら動画と同じ立ち絵


CAST_COLORS = [("#ffffff", "#2e8b3a"), ("#ffffff", "#d0408a"), ("#ffffff", "#2f6fd6"),
               ("#ffffff", "#e07b00"), ("#ffffff", "#7b3fbf")]
CAST_POSITIONS = ["right", "left", "center"]


@dataclass
class Cast:
    """話す人（キャラ）：声・立ち絵・テロップの色"""
    name: str = "ずんだもん"
    style_id: int = -1           # VOICEVOX の話者スタイル ID（-1 = 未設定）
    style_label: str = ""        # 例「ずんだもん（ノーマル）」
    color: str = "#ffffff"       # テロップの文字色
    outline: str = "#2e8b3a"     # テロップのふち色
    path: str = ""               # 立ち絵：口を閉じた絵
    path_open: str = ""          # 立ち絵：口を開けた絵
    position: str = "right"
    size: float = 0.6
    flip: bool = False
    dx: float = 0.0              # 左右にずらす（画面の幅に対する割合。＋で右）
    dy: float = 0.0              # 上下にずらす（画面の高さに対する割合。＋で下）
    sens: int = 5
    credit: str = ""             # 立ち絵のクレジット（概要欄に入る）
    lib_id: str = ""             # 登録した立ち絵の ID
    rig: dict = field(default_factory=dict)   # 1 枚の絵から作る口パク：目と口の四角
    rig_dir: str = ""            # 作った絵（口 3 段階 × 目 3 段階）の場所
    blink: bool = True           # まばたきする
    blink_every: float = 4.0     # まばたきの間隔（秒）
    uid: str = field(default_factory=new_uid)
    faces: dict = field(default_factory=dict)  # 表情：{ID: {"label", "path", "path_open", "rig_dir", ...}}


@dataclass
class Overlay:
    """重ねるもの：画像・効果音・ズーム"""
    kind: str = "image"          # "image" / "sound" / "zoom"
    path: str = ""
    start: float = 0.0
    end: float = 2.0
    x: float = 0.5               # 中心の位置（画面の幅・高さに対する割合）
    y: float = 0.4
    scale: float = 0.35          # 画像の幅（画面の幅に対する割合）
    volume: float = 1.0          # 効果音の音量
    zoom: float = 1.6            # ズームの倍率
    auto: bool = False           # おまかせ編集で自動で入れたもの
    uid: str = field(default_factory=new_uid)


@dataclass
class Chapter:
    t: float = 0.0
    title: str = "はじめに"
    uid: str = field(default_factory=new_uid)


RESOLUTIONS = {
    "横長 1920×1080（通常の動画）": (1920, 1080),
    "横長 1280×720（軽め）": (1280, 720),
    "縦長 1080×1920（ショート）": (1080, 1920),
}


@dataclass
class Project:
    clips: list[Clip] = field(default_factory=list)
    voices: list[Voice] = field(default_factory=list)
    telops: list[Telop] = field(default_factory=list)
    bgm: Bgm = field(default_factory=Bgm)
    casts: list[Cast] = field(default_factory=list)
    overlays: list[Overlay] = field(default_factory=list)
    chapters: list[Chapter] = field(default_factory=list)
    thumb: Thumb = field(default_factory=Thumb)
    width: int = 1920
    height: int = 1080
    fps: int = 30
    script: str = ""             # 台本（声を作ったときの文章）
    post: dict = field(default_factory=dict)   # 投稿の準備（タイトル・紹介するもの・リンクなど）
    duck_clips: bool = False     # 声が出ている間は、映像の音（ゲームの音など）を小さくする
    focus: bool = False          # 話している人を目立たせる（ほかのキャラを少し暗く・話し始めに跳ねる）

    # ---- 長さの計算 ----
    def clip_offset(self, index: int) -> float:
        """index 番目の素材が動画全体の何秒目から始まるか"""
        return sum(c.length for c in self.clips[:index])

    def video_length(self) -> float:
        return sum(c.length for c in self.clips)

    def total_length(self) -> float:
        t = self.video_length()
        for v in self.voices:
            t = max(t, v.end)
        for tp in self.telops:
            t = max(t, tp.end)
        for o in self.overlays:
            t = max(t, o.end)
        return t

    # ---- キャスト ----
    def cast_by_name(self, name):
        for c in self.casts:
            if c.name == name:
                return c
        return None

    def cast_of_voice(self, v):
        """その声を話すキャスト（名前が無ければ 1 人目）"""
        c = self.cast_by_name(v.cast) if v.cast else None
        if c is None and self.casts:
            c = self.casts[0]
        return c

    @property
    def main_chara_path(self):
        for c in self.casts:
            if c.path:
                return c.path
        return ""

    def voice_by_uid(self, uid: str):
        for v in self.voices:
            if v.uid == uid:
                return v
        return None

    def sync_linked_telops(self):
        """声とつながったテロップの時間を、声に合わせる"""
        for tp in self.telops:
            if tp.voice_uid:
                v = self.voice_by_uid(tp.voice_uid)
                if v is None:
                    tp.voice_uid = ""
                else:
                    tp.start, tp.end = v.start, v.end

    # ---- 保存・読み込み ----
    def to_dict(self) -> dict:
        return {
            "app": "kirihari-mado",
            "format": 1,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "clips": [asdict(c) for c in self.clips],
            "voices": [asdict(v) for v in self.voices],
            "telops": [asdict(t) for t in self.telops],
            "bgm": asdict(self.bgm),
            "casts": [asdict(c) for c in self.casts],
            "overlays": [asdict(o) for o in self.overlays],
            "chapters": [asdict(c) for c in self.chapters],
            "script": self.script,
            "thumb": asdict(self.thumb),
            "post": dict(self.post),
            "duck_clips": self.duck_clips,
            "focus": self.focus,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Project":
        p = cls()
        p.width = int(d.get("width", 1920))
        p.height = int(d.get("height", 1080))
        p.fps = int(d.get("fps", 30))
        p.clips = [Clip(**c) for c in d.get("clips", [])]
        p.voices = [Voice(**v) for v in d.get("voices", [])]
        p.telops = [Telop(**t) for t in d.get("telops", [])]
        p.bgm = Bgm(**d.get("bgm", {}))
        p.casts = [Cast(**c) for c in d.get("casts", [])]
        if not p.casts and d.get("chara", {}).get("path"):   # v0.4 までの立ち絵を引き継ぐ
            ch = Chara(**d["chara"])
            p.casts = [Cast(name="キャラ1", path=ch.path, path_open=ch.path_open, position=ch.position,
                            size=ch.size, flip=ch.flip, sens=ch.sens)]
        p.overlays = [Overlay(**o) for o in d.get("overlays", [])]
        p.chapters = [Chapter(**c) for c in d.get("chapters", [])]
        p.script = d.get("script", "")
        p.thumb = Thumb(**d.get("thumb", {}))
        p.post = dict(d.get("post") or {}) if isinstance(d.get("post"), dict) else {}
        p.duck_clips = bool(d.get("duck_clips", False))
        p.focus = bool(d.get("focus", False))
        return p

    def save(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))
