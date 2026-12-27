#!/bin/zsh
# Crea "PDF a EPUB.app" en la carpeta del proyecto.
set -e
cd "$(dirname "$0")"
DIR="$PWD"
APP="$DIR/PDF a EPUB.app"
TMP=$(mktemp -d)
LAUNCHER="$DIR/launcher.sh"

cat >"$TMP/app.applescript" <<SCRIPT
on run
	try
		do shell script quoted form of "$LAUNCHER" & " start"
	on error msg
		display alert "No se pudo abrir PDF a EPUB" message msg
		quit
		return
	end try
	open location "http://127.0.0.1:5057"
end run

on reopen
	open location "http://127.0.0.1:5057"
end reopen

on quit
	do shell script quoted form of "$LAUNCHER" & " stop"
	continue quit
end quit
SCRIPT

rm -rf "$APP"
osacompile -s -o "$APP" "$TMP/app.applescript"

# Icono propio
.venv/bin/python make_icon.py "$TMP/icon.png"
mkdir "$TMP/icon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$TMP/icon.png" --out "$TMP/icon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$TMP/icon.png" --out "$TMP/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$TMP/icon.iconset" -o "$APP/Contents/Resources/applet.icns"
rm -f "$APP/Contents/Resources/Assets.car"
/usr/libexec/PlistBuddy -c "Delete :CFBundleIconName" "$APP/Contents/Info.plist" 2>/dev/null || true
codesign --force --deep -s - "$APP"
rm -rf "$TMP"
echo "Creada: $APP"
