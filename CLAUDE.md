# Listen Along: notes for Claude Code

Follows a chosen Spotify friend and plays what they play, without Blend or Jam and without the friend doing anything.
Runs mainly on an Android phone in Termux, with a Windows laptop as backup. README.md covers setup.
Visual style: follow `DESIGN.md`.

## Files

- `listen_along.py`: the whole app. Feed reader, `Engine` (follow logic, stats, notifications), web server, and the
  page itself in the `PAGE` string (HTML, CSS and JS).
- `spotify_sidebar.py`: shared Spotify login and HTTP helpers.
- `docs/`: the installable app page on GitHub Pages. **Generated**: never edit by hand, run `python make_shell.py`.
- `tests/`: `python tests/run_all.py` (`--quick` skips the slow playback simulations). No Spotify login needed.
  `test_profile.py` also needs playwright and Chrome.

## Making a change

1. Edit `listen_along.py`. Check the page's JS too (extract the last `<script>` from `la.PAGE`, run `node --check`):
   one bad quote or newline blanks the whole page. In `PAGE`, JS escapes need a double backslash.
2. Run the tests. For a playback bug, first add a simulation that reproduces it.
3. Bump `VERSION` (last digit = fix, middle = feature) and add a line at the top of `WHATS_NEW`.
4. Run `python make_shell.py`, commit, push. Pages updates about a minute later.
5. The user installs by putting the new `listen_along.py` in Downloads and tapping **Install update** on the page.
   The phone does not update itself from GitHub.

## Never commit

`.env` (Spotify cookie), `config.json`, `accounts/`, `.listen_along_key`, `listen_along_settings/stats/log.json*`,
`phone_login.env`. All are in `.gitignore`. This repo is public: no real friends' names or listening data
in tests, commits or issues. Never print the cookie or key.

## How it works

- **Friend activity** comes from `spotify_monitor` (imported, GPL-3) using the web-player cookie. Playback uses the
  user's own Spotify developer app instead, because the cookie token gets rate limited (429) on playback.
- **Loop** (`_loop_once`): read feed, alerts, `_tally` (stats), `_record` (playlist saving), `_step` (follow),
  `_check_me` (watch the user's own playback). Polls every 2s near song changes, slower otherwise.
- **Song endings**: pause about 0.9s before the end if the friend hasn't changed song, so none of the user's own songs
  sneaks in between.
- **Friend offline**: after `OFFLINE_AFTER` (90s) the offline action runs **once** per time they go offline
  (`follow["armed"]`). If the user was paused waiting for them, their own music resumes.
- **User stops** (`AWAY_AFTER`, 120s paused): `_park_quietly` leaves the friend's last song as the user's last played.
- **App page**: Firefox on Android only installs HTTPS pages as a standalone app, so the page is hosted on Pages and
  calls `http://127.0.0.1:8777` with a private key (CORS allows `*.github.io`).
- **Profiles**: public playlists are only fetched when a profile is opened, never in the background. Playlists that go
  private are not archived. Recent songs carry no play times. Keep it that way.

## Bugs already fixed (don't bring them back)

- The friend's last song came on after every one of the user's own songs while they were offline. The feed kept
  changing which song it called their last (`sim_offline_flapping_feed.py`).
- Raw `spotify:track:...` showing as "Playing from": a friend playing one song on its own has a track as its context.
- Playing a DJ or Daily Mix context starts a fresh one for the user (`shareable_context` skips `37i9dQZF1E...`).
- "Liked Songs" links open the user's own Liked Songs, so they get no link.
- `spotify_monitor` timeouts use signals, which only work on the main thread (`_start_timeout_alarm` is patched).
- Queue then skip can play a song the user queued: check the queue first.
- Settings are saved through a temp file plus `.bak`; a half-written file once risked losing everything.

## Not confirmed on real devices yet

As of v2.4.0 (22 December 2026), ask the user before assuming these work:

- The installed Firefox app page reaching `127.0.0.1` from HTTPS.
- Friend profiles: the public playlists endpoint has only been tested with fake data.
- "What everyone plays from": Spotify giving no context for the user's own song is counted as a single song.

The user has reported there are still a few issues. Ask which ones, and for the **Debug log** (bottom of the page).
