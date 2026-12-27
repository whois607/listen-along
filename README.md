# Listen Along

Pick a Spotify friend and your Spotify plays what they play, **without Blend, Jam or Discord, and without your friend doing anything**. It reads the normal Spotify *Friend Activity* feed (the one in the desktop app's sidebar), then plays the same songs on your account.

Runs on a Windows/Mac/Linux PC or on an Android phone (via Termux), with a web page you can install as an app.

## Features

- **Listen along**: their new song starts for you from the top, so you're in sync from each song change. Handles skipping, pauses, song changes Spotify loses, and autoplay sneaking in between songs.
- **Respects you**: pause Spotify and it stops starting songs on you until you press play.
- **When they go offline**: your music is left alone. If you prefer, it can queue or switch to their last song.
- **Last played**: when you stop while on one of their songs, it leaves their last song as your last played (with a self-check that keeps it matched).
- **Notifications** (free [ntfy](https://ntfy.sh) app): friend started listening, went offline, "sync moments" when you both land on the same song, and a weekly recap.
- **Playlists**: every song a friend plays (20 seconds or more) is saved to a private playlist named after them. Songs that can't be saved right away are saved later.
- **Stats and graphs**: listening time, time together (same song / different songs), by day and by hour, top artists and songs, songs you shared most.
- **Installable app page**, one-tap **Install update**, a health line, a watchdog, and crash-safe settings.

## Before you start: read this

- This uses Spotify's **unofficial** friend-activity feed through [spotify_monitor](https://github.com/misiektoja/spotify_monitor), logged in with your browser's `sp_dc` cookie. That is **against Spotify's terms**, can break whenever Spotify changes things, and is used **at your own risk**. Your friends must share their listening activity (the Spotify default) and you must follow them.
- Playing songs on your account uses the official Web API through **your own free Spotify developer app**. Spotify only allows remote playback control for **Premium** accounts, and a developer app in Development Mode allows up to 5 users.
- Everything runs on your own device. Nothing is sent anywhere except to Spotify and, if you turn notifications on, ntfy.sh.

## Setup

### 1. Get the files
Download this repository (**Code → Download ZIP**) and unzip it, or `git clone` it.

### 2. Create your Spotify developer app (5 minutes)
1. Go to <https://developer.spotify.com/dashboard> and click **Create app**.
2. Give it any name and description.
3. **Redirect URI**: `http://127.0.0.1:8888/callback` (exactly this; Spotify doesn't accept `localhost`). Click **Add**.
4. Tick **Web API**, agree to the terms, and save.
5. Copy the **Client ID**. You don't need the secret.

### 3a. Windows
1. Double-click **`setup.bat`**. It installs Python if needed and `spotify_monitor`, saves your Spotify cookie (it imports it from Firefox, or walks you through copying `sp_dc` from Chrome or Edge), asks for your Client ID, and logs you in.
2. Double-click **`start.bat`**. The page opens in your browser.

Mac and Linux: `pip install spotify_monitor`, then `spotify_monitor --import-browser-cookie --browser firefox --env-file .env`, copy `config.example.json` to `config.json` with your Client ID, then run `python3 listen_along.py login` and `python3 listen_along.py`.

### 3b. Android (Termux)
1. Install **Termux** from F-Droid or GitHub (not the Play Store version). Optional: also install **Termux:Widget** and **Termux:Boot** from the *same* place.
2. In Termux: `pkg install git && git clone https://github.com/whois607/listen-along && cd listen-along && bash termux_setup.sh`
3. You'll need your `sp_dc` cookie. Phones can't easily read browser cookies, so get it on a computer: log in at open.spotify.com, open DevTools (F12) → Application → Cookies → copy **sp_dc**, and paste it when asked.
4. Open the link it prints, then use the browser menu → **Add app to Home screen** / **Install app**.
5. In Android settings, set Termux's battery use to **Unrestricted** so it keeps running.

## Using it
- Tap **Listen along** on a friend. The bell turns on notifications, and 💾 turns playlist saving on or off.
- **Switch songs by**: if you ever hear a stray song between theirs, try the other method.
- The **Debug log** at the bottom shows exactly what it did and why.
- Phone and PC each keep their own settings and stats. Run one at a time.

## Updating
Download the new `listen_along.py` into your Downloads folder. The page shows **Install update** within a couple of minutes; tap it. It checks the file for errors and keeps a backup of the old version. Or use `git pull`.

## Files it creates (all git-ignored, never share them)
`.env` (your Spotify cookie), `config.json`, `accounts/` (login tokens), `.listen_along_key`, and the `listen_along_*.json` files (settings, stats, log).

## Licence
GPL-3.0-or-later, the same as spotify_monitor, which this builds on. Not affiliated with or endorsed by Spotify.

## Install it as an app (phone)

Firefox and Chrome only install a page as a standalone app over HTTPS, so the app page is hosted on GitHub Pages
(`docs/`, built by `python make_shell.py`). It only shows the page: all data stays on your phone, and the page talks
to Listen Along running locally at `http://127.0.0.1:8777` using your private key.

1. Start Listen Along in Termux and open its page from your shortcut.
2. Tap **Open as app**. This opens the hosted page and pairs it with your key.
3. In the browser menu, choose **Install** / **Add to Home screen**.

If you fork this project, enable Pages (Settings > Pages > Branch `main`, folder `/docs`) and change `SHELL_URL`
in `listen_along.py`.
