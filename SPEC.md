# きりはり窓（KirihariMado）仕様書

対象バージョン：v0.22.0

## 1. 目的

YouTube に動画を出したい人のための、Ubuntu 用かんたん動画編集ソフト。
Windows から Ubuntu に来た人が、迷わず「切る・並べる・テロップ・書き出し」をできることを目指す。

## 2. 動作環境

- Ubuntu、Python 3、PySide6、numpy、FFmpeg（ffmpeg / ffprobe）、fonts-noto-cjk
- VOICEVOX（任意）：台本から声を作るときに起動しておく
- 配布形式：DEB（`kirihari-mado_<版>_all.deb`、`./build_deb.sh` で作成）
- ライセンス：MIT

## 3. 画面

- 上：プレビュー / 右：選んだものの設定 / 下：タイムライン
- 上部のボタンは「① 作る → ② 書き出す → ③ 投稿」の順
- F1 でヘルプ

## 4. 機能

| 分類 | 内容 |
|---|---|
| 基本編集 | 並べ替え、分割、切り詰め、速さ変更、元に戻す／やり直す |
| テロップ | 位置・色・ふち・帯、声との連動、場所の名前 |
| 声 | 台本から VOICEVOX で生成、掛け合い、読み方の辞書、字幕(.srt)を声に |
| 立ち絵 | 口パク、まばたき、表情の切り替え、PSD 対応、背景の透明化、登録とクレジット |
| 音 | 効果音、BGM（登録・クレジット・途中切り替え・声の間は小さく） |
| 自動化 | おまかせ編集、無音・静止カット、自動ズーム、ショート動画 |
| 書き出し | MP4（1920×1080 / 1280×720 / 1080×1920）、GPU（NVENC / VAAPI）、使えなければ CPU |
| 投稿 | タイトル案・概要欄・チャプター・字幕、サムネイル、投稿パック、書き出し前チェック |
| 仕上げ | 最後に入れる映像、終わりの画面、いつもの設定 |

## 5. 他ソフトとの連携

- **そらみ窓**：台本（.txt）と録画から編集指示を自動で作る（AI を使わない）
- **きき窓**：書き出したフォルダ（音声.mp3・台本.txt・字幕.srt・概要欄.txt）から勉強用動画を作る。章フォルダのまとめ書き出しも可能
- **かざり窓**：今の場面をサムネイル作成用ファイル（.kazari）にして渡す
- **Claude**：相談用 zip（素材と `CLAUDE_README.md`）を作り、返ってきた `編集指示.json` を読み込んで組み立てる

## 6. ファイル形式

### 6.1 プロジェクト（`*.kirihari`）

UTF-8 の JSON。`"app": "kirihari-mado"`、`"format": 1`。

| キー | 内容 |
|---|---|
| width / height / fps | 画面の大きさ（初期値 1920×1080、30fps） |
| clips | 映像・静止画（path, kind, in_s, out_s, speed, volume） |
| voices | 声（path, start, length, text, cast, face） |
| telops | テロップ（text, start, end, position, align, size, color） |
| bgm | 曲、音量、フェードアウト、クレジット、途中切り替え（parts） |
| casts | 話す人（声の ID、立ち絵、位置、口パク、表情） |
| overlays | 画像・効果音・ズーム |
| chapters | チャプター（t, title） |
| script / thumb / post | 台本、サムネイル設定、投稿の準備 |
| duck_clips / focus | 映像の音を下げる / 話者を目立たせる |

v0.4 までの立ち絵設定（`chara`）は読み込み時に `casts` へ引き継ぐ。

### 6.2 編集指示（`編集指示.json`）

`"format": "kirihari-plan"`、`"version": 1`。
主なキー：title、video_size、casts、bgm、scenes（title、lines、video、telops、sounds）。
見本は `examples/編集指示の見本.json`。

## 7. データの保存場所

| 内容 | 場所 |
|---|---|
| 自動保存（1分ごと） | `~/.local/share/kirihari-mado/autosave.kirihari` |
| 立ち絵の登録 | `~/.local/share/kirihari-mado/library` |
| BGM の登録 | `~/.local/share/kirihari-mado/bgm` |
| 最後に入れる映像 | `~/.local/share/kirihari-mado/end` |
| 相談用 zip | `~/ビデオ/きりはり窓_相談/` |

## 8. ソースの構成（`kirihari_mado/`）

| ファイル | 役割 |
|---|---|
| main.py | メイン画面 |
| model.py | プロジェクトのデータ |
| timeline.py / preview.py / render.py | タイムライン / プレビュー / 書き出し |
| analysis.py / media.py / proxy.py / busy.py / gpu.py | 解析 / 情報取得 / 軽量コピー / 外部コマンド / GPU |
| voicevox.py / yomi.py / srtvoice.py | 声の生成 / 読み辞書 / 字幕を声に |
| library.py / quickreg.py / rig.py / looks.py / bgremove.py | 立ち絵 |
| psd.py / psdtachie.py | PSD 立ち絵 |
| bgmlib.py | BGM 登録 |
| auto.py / plan.py / soratour.py / kikimado.py | 自動組み立て・連携 |
| post.py / pack.py / check.py / thumbnail.py / kazari.py | 投稿まわり |
| endscreen.py / template.py / help.py | 終わりの画面 / いつもの設定 / ヘルプ |
