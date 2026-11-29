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

    @property
    def length(self) -> float:
        return max(0.05, self.out_s - self.in_s)


@dataclass
class Voice:
    """声（VOICEVOX などで作った音声ファイル）"""
    path: str
    start: float = 0.0           # 動画全体の中での開始秒
    length: float = 1.0
    text: str = ""
    volume: float = 1.0
    uid: str = field(default_factory=new_uid)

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
    voice_uid: str = ""          # 声とつながっている場合、その声の uid
    uid: str = field(default_factory=new_uid)


@dataclass
class Bgm:
    path: str = ""
    volume: float = 0.15
    fade_out: float = 2.0
    duck: bool = True            # 声が出ている間は BGM を小さくする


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
    chara: Chara = field(default_factory=Chara)
    thumb: Thumb = field(default_factory=Thumb)
    width: int = 1920
    height: int = 1080
    fps: int = 30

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
        return t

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
            "chara": asdict(self.chara),
            "thumb": asdict(self.thumb),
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
        p.chara = Chara(**d.get("chara", {}))
        p.thumb = Thumb(**d.get("thumb", {}))
        return p

    def save(self, path: str):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))
