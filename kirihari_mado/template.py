"""いつもの設定：キャラの場所・大きさ、BGM、セリフのテロップの見た目、動画の形を覚えておき、次の動画で使う"""
from __future__ import annotations

import json
import os

TEMPLATE_PATH = os.path.join(os.path.expanduser("~"), ".local", "share", "kirihari-mado", "template.json")

# キャラのうち、覚えておく見た目（声や立ち絵の絵そのものは登録した立ち絵のほうで決まる）
CAST_KEYS = ("color", "outline", "position", "size", "flip", "dx", "dy", "sens", "style_id", "style_label",
             "blink", "blink_every")
TELOP_KEYS = ("position", "size", "color", "outline", "box", "dx", "dy")


def load():
    try:
        with open(TEMPLATE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def exists():
    return os.path.exists(TEMPLATE_PATH)


def make(proj):
    """今のプロジェクトから「いつもの設定」を作る"""
    said = [t for t in proj.telops if t.voice_uid]
    tp = said[-1] if said else None
    d = {
        "width": proj.width, "height": proj.height,
        "casts": [dict({k: getattr(c, k) for k in CAST_KEYS}, name=c.name,
                       path=c.path if not c.lib_id else "", path_open=c.path_open if not c.lib_id else "",
                       credit=c.credit if not c.lib_id else "", lib_id=c.lib_id)
                  for c in proj.casts],
        "telop": {k: getattr(tp, k) for k in TELOP_KEYS} if tp else None,
        "bgm": ({"path": proj.bgm.path, "volume": proj.bgm.volume, "duck": proj.bgm.duck,
                 "fade_out": proj.bgm.fade_out, "credit": proj.bgm.credit} if proj.bgm.path else None),
    }
    return d


def save(proj):
    d = make(proj)
    os.makedirs(os.path.dirname(TEMPLATE_PATH), exist_ok=True)
    tmp = TEMPLATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, TEMPLATE_PATH)
    return d


def summary(d):
    if not d:
        return "（まだ保存していません）"
    parts = []
    if d.get("casts"):
        parts.append("キャラ：" + "、".join(c["name"] for c in d["casts"]))
    if d.get("bgm"):
        parts.append("BGM：" + os.path.splitext(os.path.basename(d["bgm"]["path"]))[0])
    if d.get("telop"):
        parts.append("セリフのテロップ：" + {"top": "上", "center": "真ん中"}.get(d["telop"]["position"], "下"))
    parts.append(f"動画の形：{d.get('width')}×{d.get('height')}")
    return "\n".join(parts)


def cast_look(d, name):
    """そのキャラ名の、いつもの見た目（なければ None）"""
    for c in (d or {}).get("casts", []):
        if c.get("name") == name:
            return c
    return None


def apply_cast(cast, look):
    for k in CAST_KEYS:
        if k in look and k not in ("style_id", "style_label"):
            setattr(cast, k, look[k])
    # 声は、まだ決まっていないときだけ
    if cast.style_id < 0 and int(look.get("style_id", -1)) >= 0:
        cast.style_id = int(look["style_id"])
        cast.style_label = look.get("style_label", "")
    if not cast.path and look.get("path") and os.path.exists(look["path"]):
        cast.path, cast.path_open = look["path"], look.get("path_open", "")
        cast.credit = cast.credit or look.get("credit", "")


def apply_bgm(proj, d):
    b = (d or {}).get("bgm")
    if not b or proj.bgm.path or not os.path.exists(b.get("path", "")):
        return False
    proj.bgm.path = b["path"]
    proj.bgm.volume = float(b.get("volume", proj.bgm.volume))
    proj.bgm.duck = bool(b.get("duck", True))
    proj.bgm.fade_out = float(b.get("fade_out", proj.bgm.fade_out))
    proj.bgm.credit = b.get("credit", "")
    return True
