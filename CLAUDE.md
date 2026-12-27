# Listen Along: notes for Claude Code

Follows a chosen Spotify friend and plays what they play, without Blend or Jam and without the friend doing anything.
Runs mainly on an Android phone in Termux, with a Windows laptop as backup. README.md covers setup.
Visual style: follow `DESIGN.md`.

## Files

- `listen_along.py`: the whole app. Feed reader, `Engine` (follow logic, stats, notifications), web server, and the
  page itself in the `PAGE` string (HTML, CSS and JS).
- `spotify_sidebar.py`: shared Spotify login and HTTP helpers.
- `docs/`: the installable app page on GitHub Pages. **Generated**: never edit by hand, run `python make_shell.py`.
- `tests/`: `_fake.py` is a pretend Spotify on a virtual clock (lag, lost commands, queue): use it for new playback
  tests. `python tests/run_all.py` (`--quick` skips the slow playback simulations). No Spotify login needed.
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
- **Loop** (`_loop_once`): read feed, `_step` (follow), `_check_me` (watch the user's own playback), and only then
  alerts, `_tally` (stats) and `_note_songs`. Polls every 2s near song changes, slower otherwise. Nothing slow goes on
  this path: song/playlist names, pushes and playlist saving run in the background (`Background`).
- **Playlist saving**: `_note_songs` lists songs in the `to_save` setting, `_save_waiting` adds them and retries.
- **Switch check**: after a switch, `_check_switch_landed` resends it if the user's Spotify never changed song.
- **Song endings**: the user runs a few seconds behind, so the last `FINISH_MS` of a song plays out. Pause
  about 0.9s before the end if the friend hasn't changed song, so none of the user's own songs sneaks in between.
- **Friend offline**: after `OFFLINE_AFTER` (90s) the offline action (default: none) runs **once** per time they go offline
  (`follow["armed"]`). If the user was paused waiting for them, their own music resumes.
- **User stops** (`AWAY_AFTER`, 120s paused): `_park_quietly` leaves the friend's last song as the user's last
  played, only if they stopped on a song listen along gave them (never over their own music).
- **App page**: Firefox on Android only installs HTTPS pages as a standalone app, so the page is hosted on Pages and
  calls `http://127.0.0.1:8777` with a private key (CORS allows `*.github.io`). Confirmed working on the user's phone.
  It shows the page from `main`, so page changes on a branch only appear at the local address.
- **Field report** (`Feed.report_fields`): logs the names and types of friend feed fields, once each, never contents or
  usernames. Checked on a real phone (December 2026): the feed sends only what the app already uses.
- **Profiles**: public playlists are only fetched when a profile is opened, never in the background. Playlists that go
  private are not archived. Recent songs carry no play times. Keep it that way.

## Bugs already fixed (don't bring them back)

- The friend's last song came on after every one of the user's own songs while they were offline. The feed kept
  changing which song it called their last (`sim_offline_flapping_feed.py`).
- Raw `spotify:track:...` showing as "Playing from": a friend playing one song on its own has a track as its context.
- Playing a DJ or Daily Mix context starts a fresh one for the user (`shareable_context` skips `37i9dQZF1E...`).
- "Liked Songs" links open the user's own Liked Songs, so they get no link.
- `spotify_monitor` timeouts use signals, which only work on the main thread (`_start_timeout_alarm` is patched).
- Never put a song in the user's queue to skip to it: the API can't take it out again, so it plays later.
- Spotify's status lags by seconds and may show the same song under another id (`Player.my_state` maps it back):
  neither means the switch failed, so don't start the song again (`_landed`).
- Spotify answers some playback commands with non-JSON text and a 200: that is success (`http` in `listen_along.py`,
  since updates don't replace `spotify_sidebar.py`).
- One 5xx, timeout or "Restriction violated" must not switch to desktop mode, which lasts until a restart.
- After a restart, don't start music unless the user is already playing (`follow["asked"]` = they tapped Listen along).
- A song running out, or a status hiccup, isn't the user pausing.
- Settings are saved through a temp file plus `.bak`; a half-written file once risked losing everything.

## Not confirmed on real devices yet

As of v2.4.1 (27 December 2026), ask the user before assuming these work:

- All v2.4.1 fixes: tested against the pretend Spotify only.
- Friend profiles: the public playlists endpoint has only been tested with fake data.
- "What everyone plays from": Spotify giving no context for the user's own song is counted as a single song.

For new issues, ask for the **Debug log** (bottom of the page, **Save log to Downloads**).
