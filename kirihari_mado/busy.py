"""時間のかかる外部コマンド（ffmpeg など）を、画面を止めずに動かす

subprocess.run の代わりに run() を使うと、コマンドが終わるのを待つ間も画面の再描画を続ける。
（待っている間に画面を描き直さないと、Ubuntu が「応答がありません」と出してしまう）
"""
from __future__ import annotations

import subprocess
import threading
import time


def _main_thread_app():
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
    except Exception:
        return None
    app = QApplication.instance()
    if app is None or QThread.currentThread() is not app.thread():
        return None
    return app


def call(fn, *args, **kw):
    """fn(*args, **kw) を別のスレッドで動かし、終わるまで画面を動かし続けて待つ"""
    app = _main_thread_app()
    if app is None:
        return fn(*args, **kw)
    from PySide6.QtCore import QEventLoop
    box = {}

    def work():
        try:
            box["r"] = fn(*args, **kw)
        except BaseException as e:   # noqa: BLE001  呼んだ側で同じ例外を出す
            box["e"] = e

    th = threading.Thread(target=work, daemon=True)
    th.start()
    flags = QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
    while th.is_alive():
        app.processEvents(flags, 30)
        th.join(0.03)
    if "e" in box:
        raise box["e"]
    return box.get("r")


def run(*args, **kw):
    """subprocess.run と同じ使い方。待つ間も画面を止めない"""
    return call(subprocess.run, *args, **kw)
