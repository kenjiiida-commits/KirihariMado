#!/bin/bash
# きりはり窓の DEB パッケージを作る:  ./build_deb.sh
set -e
cd "$(dirname "$0")"
VER=$(python3 -c "import re;print(re.search(r'\"(.+?)\"',open('kirihari_mado/__init__.py').read()).group(1))")
PKG=kirihari-mado
B=build/${PKG}_${VER}_all
rm -rf "$B"
mkdir -p "$B/DEBIAN" "$B/usr/bin" "$B/usr/lib/$PKG" "$B/usr/share/applications" \
         "$B/usr/share/icons/hicolor/scalable/apps" "$B/usr/share/doc/$PKG"
cp -r kirihari_mado "$B/usr/lib/$PKG/"
find "$B" -name "__pycache__" -prune -exec rm -rf {} +
install -m 755 kirihari-mado "$B/usr/lib/$PKG/kirihari-mado"
ln -s "../lib/$PKG/kirihari-mado" "$B/usr/bin/kirihari-mado"
install -m 644 kirihari-mado.desktop "$B/usr/share/applications/"
install -m 644 kirihari-mado.svg "$B/usr/share/icons/hicolor/scalable/apps/"
install -m 644 LICENSE README.md "$B/usr/share/doc/$PKG/"
cp -r examples "$B/usr/share/doc/$PKG/"
SIZE=$(du -sk "$B/usr" | cut -f1)
cat > "$B/DEBIAN/control" <<CTRL
Package: $PKG
Version: $VER
Section: video
Priority: optional
Architecture: all
Installed-Size: $SIZE
Depends: python3, python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtmultimedia, python3-pyside6.qtmultimediawidgets, python3-numpy, ffmpeg, fonts-noto-cjk
Maintainer: Kenji Iida <kenjiiida-commits@users.noreply.github.com>
Homepage: https://github.com/kenjiiida-commits/KirihariMado
Description: Simple video editor for YouTube creators
 Kirihari-mado is an easy video editor for Ubuntu, designed for
 people moving from Windows. Make lip sync and blinking from a single character image
 (just mark the eyes and mouth), or from layered PSD character files.
 BGM library: open popular free music sites, register the tracks
 you download with their credits, and pick them next time.
 Character library: register
 character images with their credits once, then just pick them;
 credits are added to the video description automatically.
 Plan with Claude: export a small
 consultation zip for Claude, then load the edit plan file
 (JSON) that Claude writes, and the video is built as planned.
 Auto edit: give a script and some
 images or screen recordings, and it builds the whole video
 (voices, captions, scene changes, auto zoom, sound effects, BGM).
 It can also make vertical Shorts. Write a script and it creates the
 voices with VOICEVOX, with captions and chapters. Supports
 dialogue between several characters, sound effects, image
 overlays, zoom, and a posting helper (chapters, description
 with credits, SRT subtitles). Cut and join clips, add captions,
 place VOICEVOX voice files (captions are created automatically
 from the lines), show a talking character with lip sync, cut
 silent or frozen parts automatically, add background music with
 auto ducking, and export MP4 in 1080p, 720p or vertical (Shorts)
 size. Built-in help (F1) with pictures and search.
 A YouTube thumbnail maker (1280x720) is built in.
 Thumbnails and waveforms on the timeline, undo, and autosave
 with recovery are included.
CTRL
cat > "$B/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -f /usr/share/icons/hicolor || true
POST
chmod 755 "$B/DEBIAN/postinst"
dpkg-deb --root-owner-group --build "$B" "build/${PKG}_${VER}_all.deb"
echo "できました: build/${PKG}_${VER}_all.deb"
