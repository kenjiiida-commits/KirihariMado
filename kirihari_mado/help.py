"""ヘルプ画面（F1）：目次・検索・画面の説明・困ったとき"""
from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QSplitter,
                               QTextBrowser, QVBoxLayout, QWidget, QLabel)

HELP_DIR = os.path.join(os.path.dirname(__file__), "help")

KEY = "<span style='background:#eee;border:1px solid #bbb;border-radius:3px;padding:0 4px;'>{}</span>"


def k(x):
    return KEY.format(x)


# (ID, 目次の名前, 本文 HTML)
TOPICS = [
    ("welcome", "🏠 きりはり窓でできること", f"""
<h2>きりはり窓へようこそ</h2>
<p>きりはり窓は、Ubuntu で YouTube 用の動画を作るための動画編集ソフトです。
ずんだもんなど VOICEVOX の声で話す解説動画を、できるだけかんたんに作れるようにしています。</p>
<h3>作り方は 3 とおり</h3>
<table cellpadding="6" border="1" style="border-collapse:collapse">
<tr><th>作り方</th><th>こんなときに</th></tr>
<tr><td><b>🪄 おまかせ</b></td><td>台本と素材を渡して、あとは全部まかせたい（いちばんかんたん）</td></tr>
<tr><td><b>🤝 Claude と相談</b></td><td>どんな動画にするか、Claude と相談しながら決めたい</td></tr>
<tr><td><b>自分で組み立てる</b></td><td>タイムラインで 1 つずつ並べて、細かく作りたい</td></tr>
</table>
<p>どの作り方でも、できあがったあとでタイムラインで手直しできます。
困ったら {k('Ctrl')}+{k('Z')} でいつでも元に戻せます。</p>
<h3>はじめての方へのおすすめ</h3>
<ol>
<li>まず「<a href="#auto">🪄 おまかせで作る</a>」を読んで、1 本作ってみる</li>
<li>「<a href="#screen">🖥 画面の見かた</a>」と「<a href="#timeline">✂ タイムラインの使い方</a>」で手直しのしかたを覚える</li>
<li>慣れたら「<a href="#claude">🤝 Claude と相談</a>」も試す</li>
</ol>
"""),
    ("auto", "🪄 おまかせで作る（いちばんかんたん）", f"""
<h2>🪄 おまかせで作る</h2>
<p>台本と素材を渡すだけで、声・テロップ・映像の並び・ズーム・効果音・BGM まで自動で組み立てます。</p>
<h3>手順</h3>
<ol>
<li><b>VOICEVOX を起動しておく</b>（開いておくだけで OK）</li>
<li>画面上のオレンジ色の <b>「🪄 おまかせ」</b> を押す</li>
<li>① に台本を書く（書き方は「<a href="#script">📜 台本の書き方</a>」）</li>
<li>② に映像の素材（背景の画像や画面録画）を入れる。<b>上から順番に</b>「# 見出し」ごとに使われます</li>
<li>③ で仕上げを選ぶ（止まった所を切る・自動ズーム・効果音・BGM）</li>
<li><b>「🪄 おまかせで作る」</b> を押す</li>
<li>できたら {k('スペース')} キーで再生して確かめ、<b>「💾 動画を書き出す」</b></li>
</ol>
<h3>コツ</h3>
<ul>
<li>見出し（# ではじまる行）の数だけ素材を用意すると、場面ごとに映像が切り替わります</li>
<li>立ち絵は「<a href="#chara">🧍 キャラと立ち絵</a>」で登録しておくと、台本の名前を見て自動で付きます</li>
<li>気に入らなければ {k('Ctrl')}+{k('Z')} で、おまかせの前に戻せます</li>
</ul>
"""),
    ("claude", "🤝 Claude と相談して作る", """
<h2>🤝 Claude と相談して作る</h2>
<p>素材を Claude に見せて、どんな動画にするか相談できます。
Claude が台本と編集の指示が入った <b>編集指示.json</b> を作ってくれるので、それを読み込むとその通りに組み立てます。</p>
<h3>手順</h3>
<ol>
<li>「🤝 Claudeと相談 ▾」→ <b>「① 相談用の zip を作る」</b> で、使いたい動画・画像・BGM を選ぶ<br>
（ビデオフォルダの「きりはり窓_相談」に zip ができます）</li>
<li>その zip を Claude に送って、作りたい動画のことを話す<br>
例：「この画面録画で、Ubuntu の設定のしかたを、ずんだもんとめたんが 3 分くらいで説明する動画にしたい。編集指示.json を作って」</li>
<li>Claude が作った編集指示.json をダウンロードする</li>
<li>「🤝 Claudeと相談 ▾」→ <b>「② Claude の編集指示を読み込む」</b> で選ぶ（ウィンドウにドラッグしても OK）</li>
<li>VOICEVOX を起動しておけば、声を作って組み立てます</li>
</ol>
<h3>知っておくと安心</h3>
<ul>
<li>相談用 zip の動画は、小さく軽くしたものです。仕上がりには<b>元のきれいな動画</b>が使われます</li>
<li>素材はファイル名で探します。見つからないときは、元の素材のフォルダか zip を選んでください</li>
<li>zip の中には、Claude 向けの説明書（CLAUDE_README.md）が入っているので、どの Claude に送っても大丈夫です</li>
<li>「直して」と頼んで作り直してもらった編集指示も、同じように読み込めます</li>
</ul>
"""),
    ("screen", "🖥 画面の見かた", """
<h2>🖥 画面の見かた</h2>
<p><img src="screen_overview.png" width="640"></p>
<table cellpadding="6">
<tr><td><b>①</b></td><td><b>上のボタン</b>（左から作業の順）<br>
「📁 ファイル」（新規・開く・保存・⭐ いつもの設定）・↶ 戻す・↷ やり直す・動画の形<br>
<b>① 作る</b>（おまかせ・Claude と相談） → <b>② 書き出す</b>（右の ⚙ で書き出しの設定） → <b>③ 投稿</b>（サムネイル・投稿の準備・ショート）</td></tr>
<tr><td><b>②</b></td><td><b>プレビュー</b><br>できあがりの見本。テロップ・立ち絵・ズームも入った状態で再生されます。下の ▶ か {sp} キーで再生。
立ち絵やテロップは、つかんで動かせます</td></tr>
<tr><td><b>③</b></td><td><b>設定</b><br>タイムラインで選んだものの設定が出ます。何も選んでいないときは「はじめかた」が出ます</td></tr>
<tr><td><b>④</b></td><td><b>直す道具</b><br>✂ 分割・🗑 削除・🔇 無音カット・🔖 チャプター</td></tr>
<tr><td><b>⑤</b></td><td><b>タイムライン</b><br>映像・声・テロップ・重ね・キャラ・BGM が、時間の順に並んでいます。
<b>素材を入れるときは、段の名前の横の「＋」</b>を押します（声の「＋」からは台本で声を作れます）</td></tr>
</table>
<p>画面のいちばん下には、マウスを乗せた所で何ができるかが出ます。迷ったら見てください。</p>
""".replace("{sp}", k("スペース"))),
    ("timeline", "✂ タイムラインの使い方", f"""
<h2>✂ タイムラインの使い方</h2>
<p><img src="timeline.png" width="640"></p>
<table cellpadding="6">
<tr><td><b>①</b></td><td><b>目盛り</b>：クリック・ドラッグで再生位置（赤い線）を動かす</td></tr>
<tr><td><b>②</b></td><td><b>素材の端</b>：つまんで左右に動かすと、長さを切り詰めたり伸ばしたりできる</td></tr>
<tr><td><b>③</b></td><td><b>素材の真ん中</b>：ドラッグで順番を入れ替える。クリックで選ぶと、右側に設定が出る</td></tr>
<tr><td><b>④</b></td><td><b>赤い線</b>：今の再生位置。✂ 分割はこの線の所で切る</td></tr>
</table>
<h3>いらない所を切るには</h3>
<ol>
<li>赤い線を、切りたい所に合わせる</li>
<li>{k('S')} キー（または「✂ 分割」）で 2 つに分ける</li>
<li>いらない方をクリックして選び、{k('Delete')} キー（または「🗑 削除」）</li>
</ol>
<h3>そのほか</h3>
<ul>
<li>声・テロップ・重ねは、ドラッグで時間を動かせます（近くの区切りに吸い付きます）</li>
<li>テロップをダブルクリックすると、文字を直せます</li>
<li>右クリックで、その場所に合ったメニューが出ます</li>
<li>{k('Ctrl')}+マウスホイールで、タイムラインを拡大・縮小</li>
<li>ファイルをタイムラインにドラッグしても入れられます</li>
</ul>
"""),
    ("script", "📜 台本の書き方", """
<h2>📜 台本の書き方</h2>
<pre style="background:#f4f4f4;padding:8px">
# はじめに
ずんだもん：こんにちは、ずんだもんなのだ！
めたん：四国めたんよ。今日はUbuntuの話をするわ。

# 動画編集
ずんだもん：きりはり窓を使えば、かんたんなのだ。
名前を書かない行は、前と同じ人が話すのだ。
</pre>
<ul>
<li><b>「名前：セリフ」</b> で 1 行ずつ書きます（「：」は全角でも半角でも OK）</li>
<li>名前を書かない行は、<b>ひとつ前と同じ人</b>が話します</li>
<li><b>空いた行</b>は、少し長めの間（ま）になります</li>
<li><b>「# 見出し」</b> はチャプター（YouTube の目次）になり、おまかせでは映像の切り替わりになります</li>
<li>名前から VOICEVOX の声を自動で選びます（ずんだもん → ずんだもん（ノーマル））。台本の画面で変えられます</li>
<li>1 行が長すぎると、テロップが読みにくくなります。40 字くらいまでがおすすめです</li>
</ul>
<p>台本から声だけ作るときは、タイムラインの「🗣 声」の横の「＋」→「📜 台本から声を作る」を押します。</p>
<h3>📖 読み方の辞書（読み間違いを直す）</h3>
<p>ずんだもんたちが「Ubuntu」などを変な読み方をするときは、辞書に登録します。</p>
<ol>
<li>台本の画面の「📖 読み方の辞書」か、声を選んだときの右側の「📖 読み方の辞書」を押す</li>
<li>書き方（例：Ubuntu）と読み（例：ウブントゥ）を入れて「＋ 足す」。「▶ 試しに聞く」で確かめられます</li>
<li>「保存して閉じる」</li>
</ol>
<p>テロップの文字はそのままで、声だけ正しく読みます。もう作ってある声は、声を選んで
「🔄 この声を作り直す」か「🔄 全部の声を作り直す」で直せます。セリフの文字を直したときも同じです。</p>
"""),
    ("chara", "🧍 キャラと立ち絵", """
<h2>🧍 キャラと立ち絵</h2>
<p>話す人ごとに、立ち絵・口パク・テロップの色を決められます。</p>
<h3>立ち絵を登録する（はじめに 1 回だけ）</h3>
<ol>
<li>タイムラインの「🧍 キャラ」の横の「＋」を押して、「＋ 新しく登録」</li>
<li><b>キャラ名</b>は台本の「名前：」と同じにする（例：ずんだもん）</li>
<li>口を閉じた絵・口を開けた絵を選ぶ（開けた絵がなければ、しゃべっている間ぴょこぴょこ動きます）</li>
<li><b>クレジット</b>（作者・入手先）を書いて登録</li>
</ol>
<p>次からは、台本に同じキャラ名があれば、自動で立ち絵が付きます。クレジットは「投稿の準備」の概要欄に自動で入ります。</p>
<h3>1 枚の絵から口パク・まばたきを作る</h3>
<p>口を開けた絵がなくても、1 枚の絵から口パクとまばたきを作れます。</p>
<ol>
<li>タイムラインの「🧍 キャラ」の行をクリックして、右側の <b>「🪄 1枚の絵から口パク・まばたきを作る」</b></li>
<li>絵の上で、<b>左の目 → 右の目 → 口</b> の順に、マウスでドラッグして四角く囲む</li>
<li>右の見本で、口が「閉じる → 半開き → 全開」、目が「開く → 半目 → 閉じる」と動くのを確かめる</li>
<li>ずれていたら「囲み直す」。よければ「この口パク・まばたきを使う」</li>
</ol>
<p>声の大きさに合わせて口の開き方が 3 段階で変わり、数秒ごとに自然にまばたきします。
登録した立ち絵なら、囲んだ位置も覚えておくので、次からは作り直さなくて大丈夫です。</p>
<p>コツ：目や口に髪がかかっているときは、髪に重ならないよう小さめに囲むと自然になります。</p>
<h3>背景が白い絵（生成 AI の絵など）</h3>
<p>背景が透明でない絵を選ぶと「背景を消しますか？」と聞かれます。前と後を見比べながら、消す強さを調整できます。
生成 AI で作るときは、プロンプトに <code>simple white background</code> を入れると、きれいに消せます。</p>
<h3>そのほか</h3>
<ul>
<li><b>プレビューの立ち絵をマウスでつかんで、好きな場所へ動かせます</b>。右側の「左右・上下にずらす」でも細かく直せます</li>
<li>タイムラインの「🧍 キャラ」の行をクリックすると、場所・大きさ・左右反転・口パクの感度・テロップの色を変えられます</li>
<li>キャラの利用規約（クレジットの書き方など）は、必ず確かめてください</li>
</ul>
"""),
    ("telop", "💬 テロップ", f"""
<h2>💬 テロップ（字幕）</h2>
<ul>
<li>声を入れると、セリフのテロップが自動で付きます（「🔗」の付いたもの。声と一緒に動きます）</li>
<li>自分で足すときは、赤い線を合わせて「💬 テロップ」の横の「＋」</li>
<li>テロップをクリックすると、右側で文字・時間・場所・大きさ・色・帯を変えられます</li>
<li>「🎨 この見た目を全部のテロップに」で、見た目をそろえられます</li>
<li><b>プレビューの文字をマウスでつかんで動かせます</b>。セリフのテロップは全部いっしょに動きます
（1 つだけ動かすときは {k('Shift')} を押しながら）</li>
<li>ダブルクリックで、すぐに文字を直せます</li>
<li>長い文は自動で折り返します（「。」などが行の頭に来ないようにしています）</li>
</ul>
"""),
    ("sound", "🎵 BGM と効果音", """
<h2>🎵 BGM と効果音</h2>
<h3>BGM</h3>
<ol>
<li>タイムラインの「♪ BGM」の横の「＋」を押す</li>
<li>「🌐 探しに行く」のボタンで、フリー BGM のサイトを開く</li>
<li>聞いて、<b>利用規約を確かめてから</b>ダウンロード</li>
<li>きりはり窓が見つけて「登録しますか？」と聞くので、曲名・作曲者・サイトを選んで登録（クレジットのひな形が自動で入ります）</li>
<li>次からは、一覧から選ぶだけ</li>
</ol>
<ul>
<li>BGM は動画の長さに合わせて自動でくり返し、最後は小さくなって終わります</li>
<li>声が出ている間は、自動で BGM が小さくなります</li>
</ul>
<h3>効果音</h3>
<ul>
<li>赤い線を合わせて「✨ 重ね」の横の「＋」→「🔊 効果音を入れる」</li>
<li>ピコン・ドン・キラーン・ブッブー・シュッ・ポン の 6 種類が入っています。自分の音も使えます</li>
</ul>
"""),
    ("overlay", "✨ 画像の重ね・ズーム", """
<h2>✨ 画像の重ね・ズーム</h2>
<ul>
<li><b>画像を重ねる</b>：「✨ 重ね」の横の「＋」→「🖼 画像を重ねる」。矢印や説明の画像を、好きな時間だけ出せます。
右側で場所と大きさを変えられます</li>
<li><b>ズーム</b>：「✨ 重ね」の横の「＋」→「🔍 ズームを入れる」。右側の「横の位置」「縦の位置」で大きくしたい所に合わせます</li>
<li><b>自動ズーム</b>：画面録画を選んで「🔍 動いた所を自動でズーム」。操作している所を見つけて大きくします</li>
<li><b>無音カット</b>：画面録画を選んで「🔇 無音カット」。しゃべっていない所・画面が止まっている所をまとめて切ります</li>
</ul>
"""),
    ("output", "💾 書き出し・ショート・サムネイル", """
<h2>💾 書き出し・ショート・サムネイル・投稿の準備</h2>
<ul>
<li><b>💾 動画を書き出す</b>：MP4 で保存します。「動画の形」で横長（1920×1080・1280×720）か縦長（ショート）を選べます</li>
<li><b>📱 ショート</b>：見出しを選ぶだけで、その部分を縦長のショート動画にします</li>
<li><b>🖼 サムネイル</b>：今の場面を背景に、大きな文字と立ち絵でサムネイル（1280×720）を作ります</li>
<li><b>📝 投稿の準備</b>：タイトルの案、概要欄の文章（見どころ・ダウンロード先・VOICEVOX・立ち絵・BGM のクレジット・ハッシュタグつき）、
チャプター、字幕ファイル（.srt）を作ります。「🏷 タイトル」のページで「紹介するもの」「一言でいうと」「ダウンロード先」を書くと、
タイトルの案と概要欄の下書きができます。「📋 コピーする」で YouTube Studio に貼り付けられます</li>
</ul>
<p>⚠ 素材と同じ名前のファイルには書き出せません。「○○_完成.mp4」のように別の名前にしてください。</p>
<h3>📋 書き出す前のおさらい</h3>
<p>書き出すとき、よくある見落としを調べて一覧にします：声の重なり、テロップと立ち絵の重なり、画面からはみ出したテロップ、
クレジットの書き忘れ、見つからないファイル、短すぎるチャプターなど。行をダブルクリックすると、その場所へ移動します。
「このまま書き出す」でそのまま書き出せます。書き出しボタンの右の ⚙ で、しない設定にもできます。</p>
<h3>🚀 書き出しを速くする</h3>
<p>パソコンのグラフィック機能（NVIDIA の公式ドライバー、または AMD・Intel の VA-API）が使えるときは、自動でそれを使って速く書き出します。
うまくいかなかったときは、自動でふつうの方法（CPU）でやり直します。⚙ →「グラフィック機能が使えるか調べる」で確かめられます。
書き出しが終わると、かかった時間が出ます。</p>
<h3>🎬 終わりの画面（エンド画面）</h3>
<p>「✨ 重ね」の横の「＋」→「🎬 終わりの画面を付ける」で、動画の最後に「おすすめの動画」と「チャンネル登録」の枠がある画面（5〜20 秒）を付けます。
キャラにひとこと言わせることもできます。投稿したら、YouTube Studio の<b>「終了画面」</b>で、動画とチャンネル登録ボタンを枠に合わせて置いてください。</p>
<h3>🎞 最後に入れる映像</h3>
<p>毎回、動画の一番最後に同じ映像（しめくくりの映像）を入れたいときに使います。</p>
<ol>
<li>「✨ 重ね」の横の「＋」→「🎞 最後に入れる映像を登録する」で、ファイルを選ぶか、タイムラインで選んでいる映像（切った長さのまま）を登録します</li>
<li>動画ができたら「✨ 重ね」の横の「＋」→「🎞 最後に入れる映像を付ける」。何度押しても二重にはなりません</li>
</ol>
<p>付け忘れて書き出そうとすると「付けますか？」と聞きます。終わりの画面も付けるときは、終わりの画面のあとに、この映像がいちばん最後に来ます。</p>
<h3>⭐ いつもの設定</h3>
<p>気に入った動画ができたら、上の「⭐ いつもの設定」→「今の設定を保存」。キャラの場所・大きさ・色、BGM、セリフのテロップの見た目、動画の形を覚えます。
次からは、新しく作るときや、台本・編集指示で声を作るときに、自動で同じ形になります。</p>
"""),
    ("keys", "⌨ キーボードの近道", f"""
<h2>⌨ キーボードの近道</h2>
<table cellpadding="6">
<tr><td>{k('スペース')}</td><td>再生／一時停止</td></tr>
<tr><td>{k('S')}</td><td>赤い線の所で分割</td></tr>
<tr><td>{k('Delete')}</td><td>選んでいるものを消す</td></tr>
<tr><td>{k('←')} {k('→')}</td><td>1 コマ動かす（{k('Shift')} を押しながらだと 1 秒）</td></tr>
<tr><td>{k('Home')} {k('End')}</td><td>最初へ／最後へ</td></tr>
<tr><td>{k('Ctrl')}+{k('Z')}</td><td>元に戻す</td></tr>
<tr><td>{k('Ctrl')}+{k('Shift')}+{k('Z')}</td><td>やり直す</td></tr>
<tr><td>{k('Ctrl')}+{k('S')}</td><td>保存</td></tr>
<tr><td>{k('Ctrl')}+ホイール</td><td>タイムラインの拡大・縮小</td></tr>
<tr><td>{k('Esc')}</td><td>選ぶのをやめる（「はじめかた」に戻る）</td></tr>
<tr><td>{k('F1')}</td><td>このヘルプ</td></tr>
</table>
"""),
    ("trouble", "🆘 困ったとき", f"""
<h2>🆘 困ったとき</h2>
<h3>VOICEVOX につながらない</h3>
<ul><li>VOICEVOX を起動してから、もう一度押してください（開いておくだけで大丈夫です）</li>
<li>VOICEVOX の起動直後は、準備に少し時間がかかることがあります</li></ul>
<h3>音が出ない・プレビューがずれる</h3>
<ul><li>Ubuntu の音量や出力先（右上の設定）を確かめてください</li>
<li>プレビューは軽く見せるための再生なので、少しずれることがあります。書き出した動画では正しくそろいます</li></ul>
<h3>書き出しに失敗した</h3>
<ul><li>素材と同じ名前のファイルに書き出そうとしていないか確かめてください</li>
<li>素材のファイルを動かしたり消したりしていないか確かめてください（「見つからないファイル」と出ます）</li></ul>
<h3>まちがえて消してしまった</h3>
<ul><li>{k('Ctrl')}+{k('Z')} で元に戻せます（100 回まで）</li></ul>
<h3>急に落ちてしまった</h3>
<ul><li>1 分ごとに自動保存しています。次に起動したとき「復元しますか？」と聞かれるので、「復元する」を押してください</li></ul>
<h3>動作が重い</h3>
<ul><li>長い動画は、サムネイルや波形を作るのに少し時間がかかります。しばらく待つと軽くなります</li>
<li>4K や高画質の録画は、プレビュー用の軽いコピーを裏で自動で作ります。できあがると、なめらかに動くようになります
（書き出しは元の画質のままです）</li>
<li>「動画の形」を 1280×720 にすると、書き出しが速くなります</li></ul>
<h3>それでも分からないとき</h3>
<ul><li>画面のスクリーンショットを Claude に見せて聞いてみてください</li></ul>
"""),
]


def _plain(html):
    return re.sub(r"<[^>]+>", "", html)


class HelpDialog(QDialog):
    def __init__(self, parent=None, topic="welcome"):
        super().__init__(parent)
        self.setWindowTitle("❓ きりはり窓のヘルプ")
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1080, 760)
        self.search = QLineEdit()
        self.search.setPlaceholderText("🔍 調べたい言葉（例：切る、BGM、口パク）")
        self.search.setClearButtonEnabled(True)
        self.list = QListWidget()
        self.list.setMinimumWidth(260)
        self.view = QTextBrowser()
        self.view.setSearchPaths([HELP_DIR])
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self.on_link)
        f = self.view.font()
        f.setPointSizeF(f.pointSizeF() + 1)
        self.view.setFont(f)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.search)
        ll.addWidget(self.list, 1)
        self.count = QLabel()
        self.count.setStyleSheet("color:#888;")
        ll.addWidget(self.count)
        sp = QSplitter()
        sp.addWidget(left)
        sp.addWidget(self.view)
        sp.setStretchFactor(1, 1)
        sp.setSizes([280, 800])
        lay = QHBoxLayout(self)
        lay.addWidget(sp)
        self.search.textChanged.connect(self.filter)
        self.list.currentItemChanged.connect(self.show_item)
        self.filter("")
        self.open_topic(topic)

    def filter(self, text):
        words = [w for w in text.lower().split() if w]
        cur = self.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.list.currentItem() else None
        self.list.clear()
        n = 0
        for tid, title, html in TOPICS:
            body = (title + _plain(html)).lower()
            if all(w in body for w in words):
                it = QListWidgetItem(title)
                it.setData(Qt.ItemDataRole.UserRole, tid)
                self.list.addItem(it)
                n += 1
        self.count.setText(f"{n} 件見つかりました" if words else "")
        self._words = words
        if self.list.count():
            ids = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
            self.list.setCurrentRow(ids.index(cur) if cur in ids else 0)
        else:
            self.view.setHtml("<p>見つかりませんでした。ほかの言葉で探してみてください。</p>")

    def show_item(self, it, _prev=None):
        if it is None:
            return
        tid = it.data(Qt.ItemDataRole.UserRole)
        html = next(h for t, _, h in TOPICS if t == tid)
        for w in getattr(self, "_words", []):   # 探した言葉に色を付ける
            html = re.sub(f"(?i)(?<![<\\w/=\"])({re.escape(w)})(?![^<]*>)",
                          r"<span style='background:#fff176'>\1</span>", html)
        self.view.setHtml(html)

    def open_topic(self, tid):
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == tid:
                self.list.setCurrentRow(i)
                return

    def on_link(self, url: QUrl):
        if url.scheme() in ("http", "https"):
            import webbrowser
            webbrowser.open(url.toString())
        elif url.fragment():
            if self.search.text():
                self.search.clear()
            self.open_topic(url.fragment())
