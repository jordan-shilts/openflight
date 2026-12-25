# Camera launch angles (garage rig)

The swing recorder fits each swing's camera clip for the ball's launch, once
the TI radar has its ball speed. On the garage rig this replaces the radar's
vertical launch (it had no shot-to-shot relation to the ball's flight on
2026-11-19) and gives each shot's start direction relative to the target line.

| What | Where it comes from |
| --- | --- |
| Ball speed | TI radar (unchanged) |
| Vertical launch | Camera fit when accepted, else the radar's, else the club table |
| Start direction | Camera fit minus the camera's straight line (below) |
| Spin | Club-anchored estimate, adjusted by the measured launch |
| Club speed | OPS243, once `--ops243-club-speed` is tested; else none |
| Club path / curve | Not yet: needs the camera club tracker |

Code: `src/openflight/camera/flight_fit.py` (the fit), `src/openflight/camera/aim.py`
(the straight line and bumps), `scripts/hardware-test/camera_motion_capture.py`
(`CameraLaunchReader`, `merge_camera_launch`), kiosk side in
`src/openflight/measured_shot.py`.

## One-time setup (no hitting)

Do this whenever the monitor is placed somewhere new.

### 1. Camera height

Vertical launch errs about 0.4 deg per centimetre of camera-height error, so
measure it once with a tape:

- `L` = height of the lens centre above the floor;
- `B` = height of the ball's centre above the same floor = mat surface + tee
  height + 2.1 cm (half a ball).

Then `--camera-height-above-ball-m` = (L - B) in metres. The default 0.08 came
from the tilt sensor and the mat edge in the image (+-2 deg of launch). Set it
in the recorder's systemd unit (`ExecStart=.../record.sh ... --camera-height-above-ball-m 0.07`)
and restart the recorder.

### 2. Straight line (two clubs on the mat)

1. Ball on the tee; lay two clubs (or alignment sticks) flat on the mat,
   parallel to the target line, one each side of the ball.
2. `sudo systemctl restart openflight-swing-recorder`. The new session folder
   (`~/openflight_sessions/camera_motion/<newest>/`) gets `aim.jpg` and
   `aim_mean.npy`.
3. `cd ~/openflight-motion-test && .venv/bin/python scripts/hardware-test/camera_aim.py grid <session>/aim_mean.npy /tmp/grid.png`
   and read two points along each club off the grid (every 20 px).
4. `.venv/bin/python scripts/hardware-test/camera_aim.py set-clubs <session>/aim_mean.npy --line1 X1,Y1,X2,Y2 --line2 X1,Y1,X2,Y2 --annotate /tmp/check.png`
   and look at `check.png`: the thick lines must lie on the clubs and their
   thin extensions meet far down the range.
5. Pick the clubs up. The next swing's clip becomes the reference scene.

`camera_aim.py show` prints the state; `clear` forgets it. `set-shots SESSION`
calls the session's median start line straight; it is a stopgap only, because
it assumes your average shot starts on line.

Until the line is set, sideways stays on the radar's own zero (as before).

### 3. Line it up by eye

Setup's "Square & level" card shows the live camera picture while it is open:

- **Dashed line**: where the ball belongs (with the ball line on), or where the
  straight line was when it was set.
- **Solid line**: where it is now. With the ball line on, slide the monitor until it
  lies on the dashed one and turns green. Keep it facing the target while you
  slide: turning it also brings the lines together, without being behind the
  ball. With the ball line off, turn the monitor instead.
- **Ring**: the spot the camera takes for the ball. If it is not on your ball,
  go by the ball in the picture, not by the inches.

The picture refreshes about three times a second and the lines about once. While
a swing is being captured the last picture is shown again.

![Setup with the ball off the line (simulated picture)](assets/images/setup-live-picture.png)
![Setup with the ball on the line (simulated picture)](assets/images/setup-live-picture-lined-up.png)

## While playing

Each swing prints one `CAMERA #n:` line in
`~/openflight_sessions/camera_motion/live-service.log`, for example
`launch 12.4 deg up, -1.3 deg from the target line, 11 frames, aim set`.

- **aim set**: the scene right of the ball matched; a bump of the monitor is
  corrected automatically (2026-11-19: both mid-session turns, 2.9 and 4.3 deg).
- **aim scene_lost**: the golfer hid that scene for this clip; the last bump stands.
- **aim unverified** after a restart: the scene the line was set with is not there, so
  the line set by hand is a guess. The first five full swings' balls stand in for it
  (the monitor is taken to stand behind the ball, within 3 deg), marked as carried
  over. Set the line again, or turn the ball line on, to end it.
- **monitor moved**: three clips in a row without a match, or a turn over 6 deg.
  No sideways is sent until the line is set again (step 2).
- **launch not read (reason)**: the radar's angles are kept. Reasons:
  `ball_not_seen` (fewer than 7 frames saw the ball), `ball_stayed` (the tee
  spot never went dark: the clip missed the strike), `frames_dropped`,
  `edge_of_search` (impact outside -6..+10 ms of the trigger, or a start line
  beyond +-25 deg / launch beyond -4..50 deg), `no_resting_ball`,
  `follows_the_shaft` (a bright straight line runs through the flight's own point in
  more than 2 frames: it is the club following through, not the ball). Only the wider
  second search is refused so: the standard one needs stronger evidence, and a ball it
  reads can fly in front of the shaft.

When the camera misses but the radar read a sideways, the radar's reading is
carried into the target frame by its offset from the camera, learned over the
last 40 shots both measured (8 needed; reset when the radar's zero changes).

## A clip from a faster camera

The clip check, the ball's size and the flight fit count frames, and were tuned at 230 a
second. A clip at twice that rate is read as two clips at the usual one, taken a half
step apart (`src/openflight/camera/clip_rate.py`). The clip check reads the one with the
trigger frame in it. The flight fit reads both: two answers within 3 deg are averaged,
two further apart are not used (`looks_disagree`). In simulation this halves the
direction's error (0.11 to 0.06 deg) and doubles the search's time.

One answer alone is used only when a third fit, through every frame at once, lands within
3 deg of it (else `one_look_only`). That fit must see the ball in 12 frames, not 7, and
must not run up the club's shaft. When neither reading gives an answer, the third fit's is
used, so a ball lit too briefly for the usual rate can still be read. It is not used when
both readings saw the ball stay, or when following the ball's spots (below) says otherwise. The third fit is made only when it is needed.

## When the searches lose a full shot

The flight search scores every possible flight over the whole clip, and on a drive
the clubhead is much brighter than the ball. When every search fails on a ball over
50 mph and the radar has no launch or direction either, `src/openflight/camera/spot_track.py` finds lone ball-sized spots frame by
frame (bright, or dark once the ball leaves the lamp's light) and joins them into
one flight at the radar's speed. `method` is then `spots`.

- It needs at least 5 frames, 4 of them clear, within 0.9 px of one flight, and no
  second flight that fits as well. Otherwise the shot stays unread.
- It only fills in an angle nothing else read, on a confirmed strike whose speed a
  radar measured (never an unsure or estimated shot). It never proves a strike, changes
  a speed or a radar angle, or teaches the aim or the radar's offset.
- It is refused when the radar read the other angle more than 6 deg from the spots',
  when the spots' own speed is not known to 40%, or when they are wider than a ball.
  A ball lit hard in a dark room blooms: up to 1.35 widths is let through over 7 or
  more frames, when the spots' own speed is within 12% of the radar's.
- It is refused when its path runs up the club's shaft, as above.
- `camera_spots` in the swing's record has its reading, how far the radar stood from
  it, and the time it took.
- Still unread: a ball hit down into the mat that bounces (its path does not start
  at the tee), and one hidden by the clubhead until it is out of the light.

## What starts a recording, and what counts

The camera starts one when the resting ball leaves, or on strong movement. With
`--ops243-self-trigger` the speed radar starts one too when a club comes through at
25 mph or more (`--ops243-self-trigger-mph`, `--ops243-self-trigger-magnitude`). The Pi
hears of that 26-73 ms after the hit, so the camera keeps 100 ms more in memory, and the
angle radar, which records after its trigger, is left out of such a swing. Both on one
swing make one recording.

A shot counts only when the camera saw the ball go **and** a radar read the ball or the
club. One alone is unsure: shown, never sent to a simulator. A recording only the speed
radar started shows nothing when the camera saw no ball go. Measured this way, the 77
real strikes saved on 2026-12-23 and 24 all showed (68 sure, 9 unsure) and none of 39
other triggers did; one of the sure ones had a wrong speed (73 mph for 95).

With the picture too dark to see a ball, such a recording shows (as unsure) only when the
radar read both a club and its ball. A lamp or anything else on mains power in the
radar's view pulses 120 times a second and can start recordings by itself. The recorder
knows that pulse, shows nothing for it, and after two of them (or six empty starts in a
minute) turns the radar's own start off for 10 minutes; the camera's start is untouched.
The log says "a lamp in view?".

Before turning the radar's start on, run `test_ops243_self_trigger.py` (in
`scripts/hardware-test/`): first alone, then with `--quiet` (30 minutes with nobody
there), then with `--wave 60`. Its top says what each part checks.

Now and then (4 of some 385 saved triggers) the speed radar answers the camera with a
line or two and no dump. The recorder asks once more after half a second. It uses the
second dump only when the radar had kept the same moment; otherwise the swing has no
speed-radar reading. `ops243_rearm.jsonl` keeps the text of such an answer.

`near_misses.jsonl` in the session folder has what the camera held back, and why:
`held_by` says which rule, `before_pct` how much moved just before and
`before_limit_pct` the most it could have been.

## Timing on the Pi

Fitting a clip in one go took ~0.8 s on the Pi 5 (0.14 s on a Mac), all of it
before the shot reached the kiosk. So the recorder splits it: as soon as a clip
is saved, a background thread loads it and does everything that needs no ball
speed (the background, the resting ball, the blob maps, the dropped-frame and
ball-gone checks; `flight_fit.prepare_launch`), while the TI radar is still
reading out (~2.5 s). Only the flight search waits for the speed
(`finish_launch`), and it scores its grid one HLA row at a time, which keeps
numpy's temporaries in the CPU caches (2x faster on the Pi than the whole grid
at once; threads were slower). The answers are identical to the one-go fit:
346 of 346 fits on the 2026-11-19 clips, field for field.

## Fast mode (off until proven)

`--fps 480 --camera-rows 36,240` reads rows 36 to 275 of the 640x400 picture, which the
sensor can do at about 460 frames a second, twice today's 230. **Not for play yet:** no
real swing has been recorded in it. The clip check and the flight fit count frames at 230
a second, so a clip at 460 is read as two at 230 (`clip_rate.py`, above).

- Frames keep their 640x400 shape, with the unread rows black. Pixel positions, the
  lens, the calibration and the aim line stay as they are.
- The shutter does not have to change: 1250 us fits in a 2.17 ms frame. So the
  picture is no darker, and the ball no less blurred.
- The ball trigger sees every second frame, the rate its rules were tuned at.
- No missed frame is acceptable: a clip missing two in a row early in the flight reads
  as `frames_dropped`. Two queues were too short for 460 on the rig on 2026-12-24. The
  camera's 8 frame buffers last 35 ms at 230 a second but 17 ms at 460: 90 of 139,066
  frames were missed. With 24, it was 14 of 139,275. libcamera also keeps only 2 jobs
  ready for the sensor, 4 ms at 460, so `libcamera-fast.yaml` asks for 16. That has not
  run on the rig yet.
- Clips hold twice the frames, so each takes twice the disk space (about 31 MB).
- Calibrate the camera (`camera_self_calibrate.py`) with the full picture.
- Rows 36 to 275 hold the patch that shows whether the camera moved since it was
  aimed (`SCENE_ROWS` in `aim.py`). With a black edge inside it, the aim is lost.
- Without the driver, or if it does not put the strip where it was asked, the
  recorder says so and runs the full picture at 240.

**Why not `--fps 300` with the full picture?** It needs no driver, but it gives only
about a quarter more frames, and 288 is not a whole multiple of the trigger's 230.

To check it on the rig, with nobody hitting:

1. `scripts/setup/install_ov9281_high_speed_driver.sh`, then reboot. A kernel update
   removes the driver again; `--restore` and a reboot undo it.
2. Stop the recorder and run `scripts/hardware-test/camera_fast_mode_check.py
   --rotate-180`. It prints PASS or FAIL for the usual picture, the fast rate, missed frames, the clips and
   where the picture sits. Start the recorder again.

## Deploy checklist (needs the go-ahead)

The Pi runs two copies: the kiosk from `~/openflight` (git) and the recorder
from `~/openflight-motion-test` (a plain copy with its own `.venv`).

1. Back up both: `tar czf ~/config-backups/pre-camera-launch-$(date +%Y%m%d-%H%M).tgz ~/openflight/src ~/openflight-motion-test/src ~/openflight-motion-test/scripts /etc/systemd/system/openflight*.service*`.
2. Kiosk: check out the branch in `~/openflight` (from a bundle or the fork), keeping its uncommitted changes committed first.
3. Recorder: copy `src/openflight/` and `scripts/hardware-test/camera_motion_capture.py`,
   `scripts/hardware-test/camera_aim.py` into `~/openflight-motion-test/` (same paths);
   `config/` files too.
4. `sudo systemctl restart openflight openflight-swing-recorder`; watch
   live-service.log for `Camera launch on; straight line ...` and `Swing away`.
5. Hit a few balls: `CAMERA #n` lines, and the kiosk shows the shots.
6. Rollback: untar the backup over the same paths and restart both services.

Kiosk start flags stay `--mock --sim --calculated-spin --spin-model club-anchored --max-single-channel-spread 3`
(the spread gate now applies to radar verticals only).

## Offline replay

`scripts/analysis/replay_recorder_session.py SESSION... --out DIR [--post-to URL]`
runs recorded swings (radar dumps, clips, the rig geometry the kiosk gave
each) through `RadarWorker.measure` with the current code. Post only to a test
kiosk (`openflight-server --mock --web-port 8090` with `HOME` pointed at a
scratch folder), never the live one.

On the 2026-11-19 swings (21:44 onwards): 78 shots posted; the camera read 73
(both angles), 6-iron median launch 10.5 deg at 116 mph, start lines 74% left
(median -1.1 deg against the 21:44 aim), carry 158 yd in OpenFlight and in
Open-Birdie's physics alike (within 1 yd per shot).
