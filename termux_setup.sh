#!/data/data/com.termux/files/usr/bin/bash
# Listen Along: one-time setup on Android (Termux). Run it from the folder you cloned.
set -e
APP="$(cd "$(dirname "$0")" && pwd)"
cd "$APP"
echo "== Listen Along setup (Android / Termux) =="
echo "[1/6] Installing Python and tools (a few minutes)..."
yes | pkg update >/dev/null 2>&1 || true
pkg install -y python procps >/dev/null
pip install --upgrade --quiet spotify_monitor

echo "[2/6] Spotify login cookie (sp_dc). See README step 3 for how to get it."
if ! grep -q "^SP_DC_COOKIE=" .env 2>/dev/null; then
  python -m spotify_monitor --set-sp-dc --env-file .env
fi

echo "[3/6] Your Spotify developer app Client ID (README step 2)"
if [ ! -f config.json ]; then
  read -r -p "Paste your Client ID: " CID
  printf '{"client_id": "%s"}\n' "$CID" > config.json
fi

echo "[4/6] Log in to your developer app: tap the link, click Agree, come back here"
python listen_along.py login

echo "[5/6] Creating the 'la' launcher, autostart and home-screen shortcut"
cat > "$HOME/la" <<EOS
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
cd "$APP" && python listen_along.py --local
EOS
chmod +x "$HOME/la"
grep -q "listen_along autostart" ~/.bashrc 2>/dev/null || echo "pgrep -f listen_along.py >/dev/null || (cd \"$APP\" && termux-wake-lock && nohup python listen_along.py --local > log.txt 2>&1 &) # listen_along autostart" >> ~/.bashrc
mkdir -p ~/.shortcuts/tasks ~/.termux/boot
cat > ~/.shortcuts/tasks/ListenAlong <<EOS
#!/data/data/com.termux/files/usr/bin/bash
cd "$APP"
URL="http://127.0.0.1:8777/?k=\$(cat .listen_along_key)"
up(){ python -c "import urllib.request as u,sys; u.urlopen(sys.argv[1],timeout=2)" "\$URL" >/dev/null 2>&1; }
if ! up; then pkill -f listen_along.py; termux-wake-lock; nohup python listen_along.py --local > log.txt 2>&1 & for i in \$(seq 1 20); do sleep 1; up && break; done; fi
termux-open-url "\$URL"
EOS
chmod +x ~/.shortcuts/tasks/ListenAlong
cat > ~/.termux/boot/listen-along <<EOS
#!/data/data/com.termux/files/usr/bin/bash
termux-wake-lock
cd "$APP" && python listen_along.py --local > log.txt 2>&1
EOS
chmod +x ~/.termux/boot/listen-along

echo "[6/6] Starting Listen Along"
pkill -f listen_along.py 2>/dev/null || true
nohup python listen_along.py --local > log.txt 2>&1 &
sleep 4
echo
echo "== Done =="
echo "Open this in your browser:  http://127.0.0.1:8777/?k=$(cat .listen_along_key 2>/dev/null)"
echo "Then use the browser menu: 'Add app to Home screen' / 'Install app'."
