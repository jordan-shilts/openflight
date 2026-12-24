# Playing away from home: the launch monitor is all you bring

The Pi runs three things: the launch monitor (kiosk + swing recorder), its own
copy of the Open-Birdie game, and, when it finds no known Wi-Fi, its own Wi-Fi
network. A phone, iPad or laptop joins that network and plays the game in its
browser, drawn by that device's own graphics. The 7-inch screen keeps showing
the numbers.

## Checklist

1. Power the Pi on and wait about a minute.
2. If the kiosk says **Radar not answering**, press RESET on the red radar
   board (keep the case still). It carries on by itself.
3. On the phone, iPad or laptop, join the Wi-Fi network **OpenFlight**. It
   appears about 45 s after the Pi finds no known network. The password is in
   `~/.config/openflight/hotspot.txt` on the Pi.
4. Open the game: `http://10.42.0.1:8222`
5. Hit. Every shot goes to the game on the Pi, and from there to your browser.

At home the same pages are at the Pi's home address:
`http://<pi-home-address>:8222`.

| Page | Address (away / home) |
| --- | --- |
| Game | `http://10.42.0.1:8222` / `http://<pi-home-address>:8222` |
| Monitor screens | `http://10.42.0.1:8080` / `http://<pi-home-address>:8080` |
| Shot history | `http://10.42.0.1:8080/history` / `http://<pi-home-address>:8080/history` |

## What works without internet

- Shots, the game, every course already on the Pi (`~/open-birdie-data`), skies.
- Shot history: every screen shows the Pi's own logs first. Shots wait on the Pi
  (`~/.local/share/openflight/supabase-outbox.jsonl`) and upload to Supabase
  the next time it has internet; nothing is lost and nothing is stored twice.

What does not: building a new course (that needs the cloud builder, which
lives on the Mac), and loading a course that was never downloaded.

## How it is wired

- `open-birdie.service`: `node server.js` in `~/open-birdie`, data in
  `~/open-birdie-data`, page on port 8222, Open Connect on **9921** (921 needs
  root on Linux). It runs at low priority (`Nice=10`) so the camera's 240
  frames a second and the shot fit come first; it idles at about 0% CPU and
  450 MB.
- `~/openflight/config/sim.json` lists every game the kiosk can send shots to,
  each with a `label`: the Mac's two (`:921` "Mac", `:930` "Mac (for PC)") and
  the Pi's own (`127.0.0.1:9921` "Pi", marked `"fallback": true`). A shot plays
  in one place: a fallback game gets shots only while no other game is
  connected, so at home with the Mac's game running it plays on the Mac, and
  with no Mac it plays on the Pi. A game that is away costs one quiet
  connection attempt every 10 s and is picked up within 10 s of coming back;
  a shot hit while one is reconnecting waits up to 20 s for it.
- Which one is it? **More**, then **Troubleshooting**, on the kiosk lists each
  game by its place and whether it is connected (the Ready line says only when none is). The game's own monitor badge and
  browser tab lead with the place it runs on (`BIRDIE_PLACE`; the Pi's unit
  sets "Pi", a Mac says "Mac" by itself).
- The club and the player are picked on the kiosk; every connected game
  follows. A game that (re)starts takes the kiosk's club and player, never the
  other way round.
- Network fallback: `scripts/setup/network-fallback/` (see `docs/setup/no-wifi.md`).

## Updating the Pi's game

`~/deploy-nov28/update_open_birdie.sh <build.tgz> <version>` swaps the build
(made with `git archive`), keeps `node_modules` when the lock file is the same,
and leaves the previous build in `~/open-birdie.prev`. Keep it on the same
build as the Mac's games.

## Not yet checked

- A phone or iPad actually joining the OpenFlight network and playing (the
  hotspot itself came up in 3.7 s when tested on 2026-11-10; no device joined).
- How well a phone's graphics handle the HD courses: start on Low.
