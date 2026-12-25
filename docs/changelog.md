# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **The speed radar is asked again when its answer breaks off.** On 4 of some 385 saved
  triggers it sent a line or two and no dump, and the recorder waited four seconds for
  the rest. It now asks once more after half a second, uses that dump only when it holds
  the same moment, and saves the broken text (`ops243_rearm.jsonl`).
- **The speed radar counts as started only once it says so.** With its own start on, a
  request sent within a quarter second of starting it again was lost.
- **The speed radar's own start needs a stronger echo** (100, was 25; still off). At 25 it
  started on noise three times in 20 seconds with nobody there; from 50 up, never.
- **A direction is no longer read off the club's shaft.** In the round of 2026-12-24
  three of 38 measured directions were 14 to 24 degrees off: the lamp shone off the
  shaft following through, and the flight ran up it. When the standard search fails, a
  flight with a straight line through its own point is now refused
  (`camera/shaft_line.py`), and the ball is looked for as a lone spot instead. Two of the
  three now read the ball, and the third stays blank. Three of that round's shots that had
  no direction are read as well: a ball lit hard against a dark room looks up to a third
  wider than it is.
- **Clean hits no longer go missing because the picture is grainy.** The camera starts
  a recording only when the hitting area was still just before. On 2026-12-24 the
  picture's own grain came to 0.12-0.24% of that area, and 0.24% was the limit, so some
  clean hits started nothing and left no trace. The limit now follows the grain. A hit
  5 seconds or more after the last ball starts a recording too (it was 10).
- **A shot counts only when the camera and a radar both saw it.** Seen by one alone it
  is shown as unsure and not sent to a simulator. Of 192 checked real strikes one
  changes: a soft chip that only the camera had seen.
- **A shot no longer goes missing when the club moves the mat.** On a round of
  2026-12-24 an iron dug in under the soft mat on 6 of 50 strikes. The clip check took
  the lifted mat for a foot over the ball: three shots were hidden and three shown as
  unsure. A ball seen flying off its spot now makes it a strike like any other. One
  thrown up by the folded mat with a ball on the speed radar, or covered while that
  radar heard a club of 40 mph or more, is shown as unsure and not sent to a simulator.
  A foot, hand or leg over the ball still shows nothing.
- **The camera trigger sees a ball on a mat lit as white as the ball.** It knew the
  ball on 3 of those 50 strikes and now does on all 50, so more shots start on the ball
  leaving. The lamp's foot no longer passes for a second ball, which had left only
  three times the usual movement to start a recording.
- **An old aim line is no longer trusted after a restart.** A line set by hand was
  carried on at a turn from before the restart, though the camera no longer knew the
  scene: that round's directions all read about 3 degrees too far left. Until the line
  is set again, the first full swings' balls now give it, and the direction stays
  marked as carried over.
- **Live no longer says "Ready" before it knows.** A page that had not reached the
  monitor yet said "Ready", even while the angle radar needed its RESET. It says
  "Connecting" until it is through. After a restart, it shows where the first swing
  will come until the swing recorder has said that it is ready.
- **Carrying the monitor no longer shows as a shot, nor as a missed swing.** On
  2026-12-24 the monitor was being moved past a plain wall and an unsure 84.5 mph
  shot came up: the wall has as little contrast as a dark room, where the camera's
  word doesn't count. A view that is moving as a whole is no dark room now. In a
  dark room, a ball only the angle radar read shows only if the speed radar gave
  no answer: when it listened and heard no ball, there was none (0 of 192 real
  strikes, 22 false readings). And movement while the angle radar is still sending
  is called a missed swing only when the camera could not tell it was no strike.
- **Somebody moving by the monitor no longer shows as a shot.** On 2026-12-24 a
  person walking past came up as an "unsure" 33.7 mph shot, and a hand over the
  mat as 99.0 mph. One radar had read each, and any single reading was shown when
  the camera could not tell whether a ball left. Now a reading needs backing: the
  ball seen leaving, both radars on the same ball, or the camera following the
  ball off its spot. Without it no shot is shown, saved or counted, and what the
  radar read stays in the recorder's `radar.jsonl` (`unconfirmed_reading`). A clip
  the camera could not watch, or too dark to show a ball, still shows the reading
  as unsure.

### Changed
- **Any saved shot can be deleted**, from Session or More > Shots, whichever day it
  was hit and whoever hit it. It asks once more first. The stored copy is kept and
  marked, as before. A deletion that could not be saved, or that got no second tap
  in time, says "Not deleted".
- **The Bag page is simpler.** Each club is one number, with a "~" when it is
  estimated. The gaps, and what was counted, moved behind the "i". The bands are
  on the phone only. See [Bag and Session](using/bag-session.md#bag).
- **Session is one scrolling list, with a way back to all clubs.** On the
  touchscreen, drag the shots up and down instead of turning pages. **Clubs** and
  **Shots** are always in sight, a tapped club opens its shots, and
  **‹ All clubs** goes back. Notes on what was measured moved behind the "i".
- **Live asks for a club when the selected one is not in the player's bag**, unless
  the simulator named it.
- **The Picture is simpler, and shows how the ball curved.** On the monitor the
  numbers stand in one even stack without the lines of text, a small slider beside
  each shows your average and usual range with a dot for this shot, and the flight
  rests as one solid line. On the grass a dashed line shows where the ball started
  out, with the curve away from it in yellow, for shots whose club path was read. See
  [The Shot screen](using/shot-screen.md).
- **The top bar is one line and names the player and the club.** Both stand on their
  own buttons, whatever the monitor is doing, and a warning stays inside the bar. The
  game is mentioned only when none is connected.
- **An unsure hit looks like any other, only faint, with one Unsure tag.** On the
  monitor's Picture the reasons open with a tap.
- **Troubleshooting says when the angle radar waits for RESET**, not that all is well.
- **Every phone screen is redrawn, upright and sideways.** Live fills the phone
  with the flight, the carry and five numbers, and the row that says when the
  monitor is ready is always in sight. Shots and balls are one long list to
  scroll, buttons are the size of a thumb, small windows come up from the bottom,
  and a page inside More has an arrow back. Sideways the tabs stand along the
  left edge. The touchscreen looks as it did. See
  [Use It on Your Phone](using/phone.md#hold-it-upright-or-sideways).
- **The camera reads the ball's flight faster, with the same answers.** On the
  monitor a usual shot gains a few hundredths of a second and the slowest about
  half a second. The search now rules out most of the grid with a rough float32 pass
  and scores exactly only the cells that could still win (`camera/flight_search.py`);
  each blob map is made once per clip, most of them while the radar is still
  sending. On 27 recorded swings every fit is identical to the last bit.

### Added
- **A faster camera mode, off by default.** `--fps 480 --camera-rows 36,240` reads
  240 of the picture's 400 rows, so the OV9281 can run at about 460 frames a second
  instead of 230 with the same shutter time. Frames keep their full size with the
  unread rows black, so the calibration and the aim still hold, and the ball trigger
  keeps the rate it was tuned at. It needs the OpenFlight camera driver; without it
  the recorder runs as before. `scripts/hardware-test/camera_fast_mode_check.py`
  says whether a rig runs it steadily. Not yet proven on real swings.
- **Clips at 460 frames a second are read with the rules tuned at 230.** Such a clip is
  read as two at the usual rate, and the flight's direction is the mean of both when they
  agree (`camera/clip_rate.py`). Nothing changes at the usual rate.
- **The speed radar can start a recording too** (`--ops243-self-trigger`, off until
  its bench test passes, firmware 1.3.2 or later): a second way in for swings the camera
  misses. A practice swing starts one as well, and shows nothing: the camera must see
  the ball go. See `docs/camera-launch.md`.
- **A lamp no longer passes for a swing.** Anything on mains power in the speed radar's
  view pulses 120 times a second; with the radar's own start on it set off recordings,
  some read as a slow ball, because the recorder still used the level (25) that the
  bench test had found too low. It uses 100 now. That pulse is now known for what it is, and the radar's own
  start pauses for 10 minutes instead of staying off until a restart.
- **What the camera nearly recorded is logged.** `near_misses.jsonl` in the session
  folder has the time, size and reason of every movement held back, with a small
  picture, and the picture's grain once a minute.
- **Each player has their own bag of clubs.** Tap **Edit** on the Bag page to
  choose them. The Bag shows those clubs, hit or not, and the club picker offers
  only them, plus the club in play. When the bag's only fairway wood is not a
  3-wood, a "W3" from the simulator is taken as that one; stored shots do not
  change. A player without a bag sees every club they hit and picks from all
  clubs. The bag is saved with the player (`set_profile_bag`), and only the
  touchscreen and your own phone can change it. See [Each player's own clubs](using/bag-session.md#each-players-own-clubs).
- **Your past shots anywhere, on a private website.** The monitor can send its
  shot history to a site of your own that shows Session, Bag, Shots, Stats and
  Club with the monitor off, and opens with no signal. It is read-only, and off
  until you set it up. Scanning **Your phone** on the monitor signs the phone in
  there too, with a code that works once; there is no key to type. See
  [Your shots away from the monitor](using/shots-website.md).
- **Drives and woods keep their direction when the clubhead hides them.** On
  2026-12-23, 23 of 54 shots at 60 mph or more had no measured direction. The
  ball is plain to see in those clips, but the search followed the far brighter
  clubhead. When neither the search nor the radar gives a full shot its launch or
  direction, the ball is now found frame by frame as a lone ball-sized spot,
  bright or dark, and joined into one flight at the radar's speed
  (`camera/spot_track.py`). It only fills in what is missing: it never proves a
  strike, and never changes a speed or an angle already read.
- **Friends can follow on their own phones.** Several people scan the code at
  once, see every shot, and pick the club and who is hitting. Clearing and
  deleting shots, settings and shutting down stay with the touchscreen and your
  own phone, paired by scanning **Your phone** once; the monitor refuses them
  from anyone else. A computer or phone that did those things before has to be
  paired once. Two people picking at the same moment always leaves every screen
  on the same club and player, and a phone that wakes no longer misses a shot hit
  while it catches up. See [Friends' phones](using/phone.md#friends-phones).
- **A ball covered or pushed by a foot is never taken for a ball struck.** On
  2026-12-19 people walked at the mat and a shoe slid over the resting ball; its
  spot went dark in two frames, the clip check said the ball left, and the TI's
  101.7 mph would have gone to the simulator as a lob wedge. The clip check now
  calls a spot that emptied "unknown" (never "left") when something far bigger
  than a clubhead lay over it, much of its surroundings changed as it emptied,
  a ball came to rest beside it, or no ball-shaped change left it even with the
  light held steady. A radar reading on such a swing is kept as unsure, with the
  new reason "Ball covered, not hit" (`unsure_ball_covered`), and never sent. On
  the nine saved sessions all 192 real strikes keep their verdict and none of
  the 191 non-strikes is "left" any more (18 were).
- **The phone page loads faster and reconnects at once.** Files go over Wi-Fi
  compressed (0.3 MB instead of 0.9 MB) and are kept by the phone, so opening it
  again sends about 1 KB. A phone that wakes catches up right away, says so when
  the monitor is out of reach, and never saves up a tap for later. On the Pi's
  own Wi-Fi, "Open on your phone" shows a code that joins it, on the monitor's
  own screen only. See [Use it on your phone](using/phone.md).
- **Every screen redrawn for the monitor.** Five large tabs, tiles, even gaps and
  far fewer words, in one look. Nothing scrolls: long lists turn pages. More
  holds Setup, Settings, Players, Shots, Stats, Club, Phone and Troubleshooting.
- **Shots can be sorted and filtered.** Tap a heading to sort, tap again to turn
  it round; pick a player, club or day. A tap on a row shows the whole shot.
- **Setup is five steps:** Place, Level, Aim, Distances, Straight line. It opens
  on the first one that needs something.
- **Setup's picture is the control.** One picture of the room holds three large
  numbers: the radar's height, the ball and the net. Take hold of the radar, the
  ball or the net and drag it, or tap a number for a big minus and plus; Undo
  puts it back. The height is drawn large and moves with its number. The other
  steps' buttons are thumb-sized too. A net too close to the ball to be hit into
  is no longer ticked: it asks to be measured from the monitor.
- **Undo keeps what the camera learned.** Moving the ball in Setup's simulator
  makes the camera learn its size again, and the picture now says so before you
  let go. Undo, or going back to the same distance, brings the learned swings
  back; before, only the distance came back.
- **Club leads with what the monitor reads.** Club speed, ball speed and smash are
  large, each with a picture and the difference from the player's usual, over the
  last ten club speeds. Club path and the other angles are one tap away once a
  shot has them; until then the "i" says why they are missing.
- **Session shows each club's usual carry**, by the Bag's rules, with clubs from
  driver to putter. A ball whose side was not read is a hollow dot in a strip at
  its distance, so far more balls are in the picture.
- **Live shows which view you are on.** One switch, Picture and Data, sits in
  the same spot on both with the current one filled in.
- **The flight is part of the Picture**, in place of a Flight view of its own. The
  carry and the other numbers stand in one stack on the left. The range is seen
  from a little to the ball's left, so one line shows height, distance and side.
  The ball flies the shot's own path at twice its real speed, with the line fading
  out behind it, and the line then rests more quietly. Heights are drawn to one
  scale from shot to shot, except that the camera steps in for a chip and a shot over
  130 ft is drawn to fit. Data shows its tiles over the same range.
- **A tap on the flight turns it to the view from above**, with your last 20 shots with
  that club as faint lines, and another tap turns it back.
- **Data groups what no shot has had**, such as spin axis and club path, in one
  tile, which leaves more room for the numbers that were read.
- **Every missing or doubtful number says why** in a few words.
- **A swing that gave no shot says why** beside Ready, such as "Radar reading too weak".
- **A direction measured on a carried-over aim line is marked** wherever it is shown.
- **The Club page lights only this shot's bar** in the last speeds, and none when the
  shot had no club speed.
- **Usual carries come from full swings.** Chips are still listed and counted.
- **Every saved shot on every screen.** Bag, Session, Shots, Stats, Club and
  Profiles all read one shared list of the shots stored on the monitor. The Bag
  shows how many were hit, how many count toward the carries, and why the rest
  do not; a shot whose launch was not read still counts for ball speed. Session
  has a Today / All shots switch. Deleted and simulated shots stay out.
- **The shot history comes from this device first.** Supabase is the backup:
  shots stored only there are added, and none is counted twice.
- **A shot saved under the wrong player or club can be corrected** without
  changing its stored copy or anything measured (`shot_corrections.py`).
- **Shots go to GSPro's real player.** A stand-in name such as "Practice" or
  "Guest", or a name nobody here has, keeps the last real player, and a
  simulator never adds a profile. Live says who shots are saved as, and offers
  to add a real player it does not know.
- **A swing made while the radar reads out the last one is measured, or named.** The camera and the speed radar measure it; when nothing can, the row says "Swing missed" and the session log keeps why. Ready now comes as soon as the camera, the TI radar and the speed radar can all take a swing (about 2.7 s after a hit, down from 4.3 s typical and up to 7.8 s), with "Speed radar not ready" when the speed radar is late. The speed radar's re-arm time is logged in `ops243_rearm.jsonl`.
- **Hear the result.** Turn on "Speak shots here" under More, on the phone, the
  Mac or any screen with a voice, and it says each shot ("152, 4 left"), why a
  swing gave none, and sounds a tone when the next one can go. "Test sound"
  tells whether a screen has a speaker. See [Shot screen](using/shot-screen.md).
- **Calmer Live and More screens.** One alert at a time over the state row, with
  a count of what waits behind it; numbers that were not read share one small
  box, so the others are larger; More starts with Setup and Profiles, and keeps
  Camera and Debug under Troubleshooting.
- **A warning before the card fills.** With under 20 GB free, a line on Live says
  about how many more swings fit. "Dismiss" hides it until half of that space is
  gone; it goes away by itself when space is freed.
- **A missed swing no longer passes for the last number.** While a swing is measured, and after one that gave no shot, the shown shot is dimmed and marked "Last shot"; the state row is large and colored, keeps the result until the next swing, and says when the recorder stopped. Data and Flight now outline estimated and unsure numbers like the Shot screen.
- **Easier to use with a glove and from the mat.** Larger buttons and tabs that
  touch each other; stopping a game, deleting a ball and starting a new run
  ignore a double tap; the target distance and the miss are large numbers, with
  the last shot dimmed; and a ball that does not count says to hit it again.
- **Live says which shots the simulator didn't get**, and which it never
  confirmed. The session log keeps the simulator's reply to each shot and how
  long it took (`sim_reply`), and every shot that did not get through
  (`sim_problem`). See docs/using/simulator/index.md.
- **A deleted shot stays out of the usual numbers.** Its stored copy is kept
  unchanged and marked as deleted, where it used to count again after a reload.
- **Five tabs instead of ten: Live, Practice, Bag, Session and More.** Shots,
  Stats, Club, Camera, Setup, Profiles, Debug and the menu are cards on More, so
  each is one tap further away and nothing was removed. The words are larger, and
  in English all five fit a phone.
- **Proving run:** a short list of real balls to check the monitor outdoors, each marked right or wrong, with a saved result ([how it works](using/proving-run.md)).
- **A Practice tab with a wedge chart and random targets.** Three balls fill a
  square of the chart; ten balls at new distances make a scored game. See
  [Practice](using/practice.md).
- **Bag and Session tabs.** Carry band and gaps per club, landing patterns, today's balls with where each value came from, and a recap that clears nothing.
- **Live opens on a Shot screen.** One big number (carry until another is
  tapped) over a drawn driving range with the flight, a plain line about the
  shot, and a band under each number showing the player's usual with that club.
  Tap the big number to fill the screen. Estimated numbers are outlined and
  carry says "calculated". The Data and Flight views are one and two taps away.
  `/api/history` now says where each ball speed and direction came from, so
  unsure and unmeasured ones stay out of the usual ranges.
- **Setup's "Square & level" shows the live camera picture**, with a dashed line
  where the ball (or the set straight line) belongs, a solid line where it is now,
  and a ring on the spot taken for the ball. The picture refreshes about three
  times a second while Setup is open; while a swing is being captured the
  recorder serves the last picture again, so watching never delays a swing.
- **Offline measured spin for wedges and irons** (`rolling_buffer/spin_harmonics.py`,
  `scripts/analysis/replay_spin_harmonics.py`). Reads spin from recorded raw
  OPS243 dumps, including the swing recorder's `ops243.jsonl`, and says "not
  measured" when the evidence is thin. No live shot or simulator uses it yet.
- **The screen says when the radar side stops, and the recorder starts it
  again.** On 2026-12-19 the thread that reads the TI's swings ended after one
  error while the camera kept arming, and nine triggers were saved with no
  radar result and no word on the screen. The recorder now checks that thread
  on every loop: if it ended, or one swing has been measured for over a
  minute, the kiosk shows a radar notice, the log says why, and a fresh worker
  reads every swing still waiting. The notice clears once a swing is read.
- **Every real hit is kept, and what was not measured is said so** (round of
  2026-12-19: 134 triggers, 41 shots posted, 12 real hits lost). A wider camera
  search runs when the standard one fails (60 deg either side, 15 ms before
  the trigger) and shanks show up to 45 deg; a last one leaves out downward
  paths, where a glint hid fast shots once the ball had moved on the mat. A ball
  the camera followed counts as proof of a strike, and a soft chip it followed is
  posted at the OPS243's ball speed, so it reaches the simulator; so is any ball at
  a 5-60 yard shot's speed, even with no club read or a club as fast as the ball; a real hit no second sensor backs is posted with
  `ball_speed_source: "unsure"`, kept in the history and never sent to a
  simulator. The recorder retries a silent OPS243 every 10 s and the kiosk
  warns while it is off. A direction nobody measured reads "Not measured"
  instead of 0.0. Session logs, clips and radar files are synced to the card
  as they are written (openflight/durable.py).
  A radar ball the camera never saw leave no longer raises while looking up the
  club speed, and a swing that does fail cannot stop the ones after it.
- **OPS243 club speed on the camera trigger (`--ops243-club-speed`, off by
  default until tested on the Pi).** Every trigger the recorder's TI radar
  takes also sends the OPS243 a software trigger (`S!`) in rolling-buffer mode
  (`S#16`: 68 ms kept before the trigger, 68 ms after; the camera's trigger
  lands ~4-10 ms after impact, where the sound trigger used to). The dump goes
  through the production processor, and its club speed reaches the kiosk as
  `club_speed_mph` with `club_speed_source: "ops243"` only when the OPS ball
  speed is within max(4 mph, 5%) of the TI's and the smash factor is 1.0-1.6.
  A missing or silent OPS243 prints one warning and the recorder runs on.
  Every dump is saved to the session's `ops243.jsonl` for replay
  (openflight/ops243_club_speed.py).
- **`--trigger ball` for the camera recorder (temporary, until the OPS243).**
  The motion trigger also fires on a waggle over the ball, and each trigger
  costs the TI radar a ~2.5 s readout, so a swing a second later went
  unmeasured (2026-11-13: ball on the tee after a waggle clip, gone 3 s later,
  nothing on screen). The new trigger (camera/ball_leaves_trigger.py) finds the
  resting ball while the zone is quiet and fires only when it vanishes within
  two frames with club motion in the zone; with no ball in view for 3 s it
  falls back to motion. On that evening's 26 labeled clips it fired on all 11
  swings, 1-3 frames earlier than the motion trigger, and on none of the 15
  waggles, rakes or camera bumps. 0.7 ms a frame on the Pi.
- **Club sync with Open-Birdie.** The club picked on the kiosk or phone now shows
  in Open-Birdie too, and a club picked there still comes here. To a simulator
  that names itself (Open-Birdie does; GSPro never does), heartbeats and shots
  carry the club in play as `ClubName`, a GSPro code such as `I5`. GSPro keeps
  receiving the spec payload byte for byte.
- **Status light.** `--status-led-gpio <BCM>` drives one LED on the case so the
  golfer at the ball knows when to swing: solid when a swing now is measured,
  blinking (2 Hz) while the last swing is still being measured, off while
  starting or stopped, after a radar error, or when the radar did not re-arm.
  It follows the OPS243 capture loop, also waits out the IWR6843 dump when
  `--iwr6843` is on, and in `--mock` stays solid unless a swing recorder
  reports its own state. Pins the build already uses are refused at startup;
  without gpiozero the server warns once and runs without it. Suggested wiring
  is BCM 23 (physical pin 16) through 330 Ω to the LED, LED to GND on physical
  pin 25; see [Status light](build/status-light.md).
- **Draw and fade from the D-plane.** A new `openflight.d_plane` module derives
  face angle, face-to-path, dynamic loft, spin loft and the spin axis from
  measured launch and trusted club delivery. The camera-fused club path (tier
  high or medium) now counts, so an IWR6843 + camera rig gets a spin axis and a
  curving flight without a K-LD7. The spin axis replaces the earlier
  `launch direction - club path` rule, which read about 40% of the true tilt on
  an iron; against the committed TrackMan session the new one is within 0.6° on
  the 7-iron and 0.1° on the pitching wedge. Drivers, woods and hybrids get no
  spin axis unless `--wood-spin-axis` is passed, because their curve depends as
  much on strike location, which nothing measures. See
  [Curve: spin axis from the D-plane](how-it-works/ballistics.md#curve-spin-axis-from-the-d-plane).
- **Club delivery to the simulator.** GSPro Open Connect shots now carry the
  camera-fused club path (`ClubData.Path`) at tier high or medium, and the
  derived `ClubData.FaceToTarget` and `ClubData.Loft`. The sim badges label
  them Face and Loft.
- **Top view on Flight.** When the ball's direction was measured, Live's Flight
  view adds a strip under the side view showing the flight from above, the
  target line, and how far left or right it landed.
- **The touchscreen UI on your phone.** The menu behind the footer logo has an
  **Open on your phone** screen with a QR code for the Pi's address
  (`GET /api/phone-link`). The page now has a web app manifest and icons, so
  Safari's **Add to Home Screen** opens it full screen, and every tab fits a
  phone held upright. Same Wi-Fi only, plain HTTP, no login and no offline
  mode; see [Use it on your phone](using/phone.md). On 800-wide kiosks the menu
  is now two columns so the new button and Shut down fit without scrolling.
- **Attack angle to the simulator.** A shot sent over GSPro Open Connect now
  carries the camera's experimental attack angle (`ClubData.AngleOfAttack`)
  when its confidence tier is high or medium; low and withheld estimates stay
  home. A simulator that shows club delivery (Open-Birdie's club card) can then
  show attack angle, dynamic loft and spin loft. The sim badges label it AoA.
- **Accuracy and reliability report.** `openflight-accuracy report` reads
  session logs and reports, per session, how often each stage produced a
  measurement, whether the IWR6843 and OPS243 agree, and which corrections were
  active. It compares each session with the ones before it (Fisher's exact and
  Mann-Whitney tests, p < 0.001 plus a minimum change) to flag drift. It needs
  no reference launch monitor and changes no live numbers; see
  [Accuracy & reliability report](using/accuracy.md).
- **Optional low-battery shutdown for UPS builds.**
  `scripts/battery/install_battery_guard.sh` installs a systemd service that,
  when external power is offline and the battery is at or below 10% or 3.40 V
  for three readings 20 seconds apart, stops OpenFlight and powers the Pi off.
  It never acts on external power or when the battery or charger state is
  unreadable. Limits live in `/etc/default/openflight-battery-guard`; see
  [Low-Battery Shutdown](build/battery.md#low-battery-shutdown).
- **Phone-assisted IWR6843 tilt calibration.** A phone can send a stable
  accelerometer measurement with the BLE command
  `iwr6843_orientation_calibration` or `POST /api/calibration/iwr6843/orientation`
  (`GET` reads the current tilt). The Pi recomputes tilt and roll from the
  gravity vector, rejects unstable or inconsistent measurements, subtracts the
  enclosure LIS3DH pitch when it is enabled, applies the tilt immediately and
  saves it to `~/.config/openflight/iwr6843_phone_orientation.json`. At startup
  `--iwr6843-tilt-deg` wins over the saved phone calibration, which wins over
  the calibration JSON. This is the first BLE command that writes persisted
  configuration; see
  [Security and scope](ios-ble.md#security-and-scope).

### Changed
- **A simulator gets the spin the kiosk's carry ran on.** When spin is not
  measured, the simulator connectors sent their own per-club table (a 7-iron at
  7000 rpm) while the kiosk computed carry from the club-typical one (6500 rpm),
  so the flight a simulator drew ran on a different spin than the Carry tile.
  Both now call `ballistics.resolve_spin`. The largest moves are the hybrids
  (800-900 rpm up) and 7-iron to lob wedge (500 rpm down). On the 22
  TrackMan-measured shots in the repo the shared table's median error is 14%,
  against 20% for the one it replaces.
- **OPS243 shots are handed over sooner.** The sound trigger returns an accepted
  capture at once and runs the post-dump clock sync and re-arm on a helper thread,
  about 1.35 s of serial work that no longer delays the shot.
  The status light waits for that re-arm before showing ready, and a manual
  radar reset is refused while it still runs.
- **The OPS sound-trigger hardware test defaults to the Pi GPIO UART.**
  `scripts/hardware-test/test_sound_trigger.py` now uses `/dev/ttyAMA0`
  when `--port` is omitted. For USB, pass the device explicitly, for example
  `--port /dev/ttyACM0`.
- **Chromium fallback is reachable during Electron upgrades.** If `ui/dist`
  already exists, a missing Electron install no longer requires Node 22.12 and
  a successful `npm install` before the kiosk can start. Old Node or a failed
  install warns and continues to system Chromium. A missing UI still requires
  Node 22.12+ and a successful build.
- **First switch from Chromium to Electron resets browser-local UI state.**
  Electron persists its own session under `~/.config/openflight-ui` (Linux),
  not the system Chromium profile. Units, language, theme, pinned Live metric,
  and validation annotations in `localStorage` do not carry over. Export the
  Shots CSV on Chromium before switching. Profiles and shot logs are
  server-owned and unaffected. See
  [Electron Kiosk Shell](electron-kiosk-shell.md#browser-local-state-breaking-on-first-electron-launch).

### Fixed
- Setup drew the net's distance from the ball, but it is measured from the
  monitor. Both lengths now start at the monitor.
- **The session recap no longer gives advice from chips.** It uses full swings
  only, calls a club steady or worth work only when it stands out, and otherwise
  says so.
- **Stopping the kiosk with systemd ends the session log properly.** It used to
  end on the spot, with no line for a shot still waiting for the simulator.
- **A slow simulator no longer gets the same shot again.** A reply that took
  over 2 s made OpenFlight reconnect and resend, up to 4 times in 7.5 s. A shot is
  now resent only when it never left the Pi or the other computer refused it.
- **A shot keeps the club and player from the moment of the swing.** They were
  read when the result arrived, about 7 s later, so a club picked in between gave
  the wrong club, carry and spin. The recorder sends `swing_age_s`; **update its
  own copy too** (all of `src/openflight/` first, then the script), or shots are
  filed under the current club as before.
- **A recorder's shot is on the card before the kiosk confirms it**, instead of a
  few milliseconds after.
- A shot held at the instant a simulator connected no longer waits for the next
  reconnect.
- **The camera recorder only sends a shot when the camera saw the ball leave.**
  The radar finds ball-like tracks in captures with no strike: on 2026-11-13 it
  read 90 mph while a new ball was raked into place and 104 mph while the
  camera was being handled. Each clip is already searched for the ball that
  left (camera/ball_size.py); when the swing's clip found none, the radar read
  is logged but not posted. With no clip, it still posts;
  `--no-camera-confirm` turns the check off. On that evening's 14 labeled
  clips every swing saw its ball leave and both false reads were stopped.
- **A clean ball read on fewer points is no longer thrown out.** The IWR6843
  rejected every ball track under 28 points. A ball the radar sees across
  most of the capture can hold fewer, because the clubhead takes some of each
  gate's peaks: on 2026-11-13 eight 5-iron swings read 90-107 mph on 14-27
  clean points and none reached the screen. A track of 14 or more points that
  spans at least 30 ms with rms under 0.50 bins now passes; short thin tracks,
  where half-speed clubhead reads live, are still rejected. Replayed on 157
  saved swings: 21 more shown (19 at 90-112 mph), none lost.
- **A club picked on the Pi stays picked.** Open-Birdie sends the distance to the
  target alone after every shot, and the server re-applied the simulator's last
  club with it, so an 8-iron picked on the kiosk went back to the 3-hybrid after
  the next shot. A player update without a club now leaves the club alone.
- **The IWR6843 no longer reads the clubhead as the ball.** After impact the
  clubhead follows the ball into the radar's gate a few milliseconds later,
  at about half its speed, and as the bigger reflector it takes most of the
  gate's peaks. When the ball's own track held under 55% of the clubhead's
  points, the swing read half speed (a 3-hybrid struck at about 104 mph read
  47-62 mph on 14 of 21 swings). The ball search now also takes the fast
  track when it starts before the slow one and has at least 12 points over
  9 ms, since the ball always leaves first. Replayed on 173 saved swings, 20
  change, all from half speed to 95-129 mph, and none get worse. The club
  estimator's searches are unchanged.
- **The UI gets the current state when it connects, with python-socketio
  5.19.1 too.** The server broadcast that state from its connect handler, and
  that release no longer delivers a broadcast to a client whose connect handler
  is still running. On a fresh install the UI then got no simulator or battery
  status until the next update of each, and was not told that the server runs
  in mock or debug mode. The state is now addressed to the connecting client.
- **GSPro no longer shows unmeasured club fields as zero.** Shots send club speed
  when it was measured, club path only when it was measured, and attack angle,
  face and loft only when they were resolved, instead of the full club schema
  with zero defaults. A shot with a path or attack angle but no club speed leaves
  the speed out rather than sending 0 mph.
- **Simulator output tags estimated launch angles as estimated.** When the
  server fills in a launch angle before the sim fan-out, the resolver tagged
  it, and the carry built on it, as measured. It now reads the angle's source,
  so the simulator badges, `sim_shot` event and `sim_send` log entries match
  the data.
- **Doc paths named from the Python package resolve again.** The K-LD7
  OPS-bin penalty warning, the cloud client and session-logger comments,
  and the two-ray module docstring pointed at flat `docs/*.md` files that
  moved in the docs restructure. A new test scans `src/openflight`,
  `scripts/`, `.github/`, and the top-level guides for `docs/…​.md`
  references and fails on any that do not exist.
- **`openflight-cloud` honors `--config`/`--log-dir` before the subcommand.**
  The subcommand's defaults overwrote options given before it, so
  `openflight-cloud --log-dir X push` scanned the default session directory.
  The server's session-end push uses that form, so with a custom `--log-dir`
  it looked in the wrong place.
- **Stale doc paths from the docs restructure.** The hardware-help issue
  template and the user-facing messages in `scripts/setup/setup.sh`,
  `setup_kld7_devices.sh`, `capture_kld7_radc.py`, `replay_spin_dechirp.py`,
  and `test_yolo_detection.py` still pointed at flat `docs/*.md` files
  (`raspberry-pi-setup`, `sound-trigger-wiring`, `kld7-troubleshooting`,
  `cloud-sync`, `spin-dechirp-replay`, `yolo-performance-tuning`) that
  moved into `docs/setup/`, `docs/build/`, `docs/legacy/`, `docs/using/`,
  and `docs/development/`.
- **Repository links point at the `open-flight` GitHub org.** The clone
  commands in README and CONTRIBUTING, the package metadata in
  `pyproject.toml`, the docs site config, the issue templates, and
  cross-links throughout `docs/` still used the pre-move
  `jewbetcha/openflight` URL and relied on GitHub's redirect.
- **The "no OPS243 radar found" error no longer suggests a flag the
  hardware-test scripts do not accept.** The hint named `--radar-port`,
  which only `start-kiosk.sh` understands; `test_rolling_buffer_persist.py`
  and friends take `--port`. The message is now tool-neutral. (#270)
- **A crash-looping boot service no longer kills the desktop kiosk.** Every
  launcher exit ran a `pkill` that matched the Electron binary path, so an
  `openflight.service` that failed at startup (for example because systemd's
  PATH hides `~/.local/bin/uv`) restarted every 5 s and killed whichever
  kiosk was on screen; Chromium then died with "GPU process isn't usable.
  Goodbye." `start-kiosk.sh` now launches the browser in its own process
  group and stops only that group (`scripts/kiosk-browser.sh`), refuses to
  start while another instance holds `/tmp/openflight-kiosk-<port>.lock`
  (exit 3, `OPENFLIGHT_KIOSK_LOCK_FILE` overrides the path), finds `uv` in
  `~/.local/bin` / `~/.cargo/bin` when PATH omits them, and prints the
  recovery hint to the terminal and journal. The unit file stops retrying
  after five failures in five minutes and never retries exit 3. Re-copy
  `scripts/setup/openflight.service` (or rerun `scripts/setup/setup.sh`) on
  existing Pis to pick up the unit changes.
- **Kiosk startup no longer rebuilds the UI after Electron has already launched.**
  `ensure_kiosk_ui` now runs before the splash browser. The helper is also
  stored with Unix line endings so a Windows checkout cannot make `ui/dist`
  look missing (a CR in the path) and run `npm install` over a live Electron
  GPU process.
- **On-screen keyboard for profile names.** Adding or renaming a profile on the
  Pi kiosk now shows a full-screen keyboard. Chromium in `--kiosk` mode does not
  surface a system keyboard, so the native text field was unusable on the
  touchscreen.
- **Clear-session confirmation is a modal again.** The overlay, scrim, and
  centered dialog styles were missing after the class-name rename, so at the
  800×480 kiosk size the prompt rendered as inline page content.
- **Attack angle no longer inflated by 1/cos(club path).** The camera club
  delivery divided vertical speed by the forward component alone instead of the
  full horizontal speed, overstating attack angle on any shot with club path.

### Added
- **Mock mode simulates the optional hardware phones react to.** So a Pi
  with no radar, UPS or camera can exercise every phone event: mock shots
  now report `shot_processing` `capturing` then `calculating` like the radar,
  `simulate_shot` with `{"fail": true}` reports `failed` without a shot,
  `--mock-enrichment-ms MS` sends mock shots provisional then final through the
  real enrichment pipeline (above the 20 s deadline they finalize as skipped),
  and `--battery mock` cycles `power_status` through every state. See
  [simulating hardware](ios-ble.md#simulating-hardware-on-a-pi-without-it).
- **Network shot stream and club API for phone apps, and catch-up after a
  reconnect.** `GET /api/shots/stream` sends the same schema 2 messages as BLE
  as Server-Sent Events: a stream opens with the current club, profiles and
  (with `--battery`) power status, then the session's shots, then live shots
  and events, with a heartbeat every 15 s. It needs no flag and accepts up to
  eight clients (`503` beyond that). `GET`/`POST /api/club` reads and sets the
  club through the same server operation as the kiosk and BLE, and club
  changes are broadcast on the stream too. A reconnecting phone names the
  newest shot it has (`last_event_id` in BLE `hello`, or `Last-Event-ID` on the
  stream) and is sent that shot again plus every later current-session shot,
  oldest first, up to 100; replays are the exact bytes sent live, and cleared
  or deleted shots are never replayed. Shots deleted on the kiosk while the
  phone was away are sent first, as `shot_deleted` events, and a shot taken
  during a BLE catch-up no longer pushes a missed shot out of the delivery
  queue. `hello` advertises the `shot_catch_up` and `deletion_catch_up`
  features, and the stream names the same list in an `OpenFlight-Features`
  header, so phone apps can tell an older Pi apart. See
  [phone app connection](ios-ble.md#catch-up-after-a-reconnect).
- **Bluetooth LE connection for phone apps.** `--ble` (with the optional `ble`
  extra, `bless==0.3.0` on Linux) advertises one GATT service with a shot and a
  control characteristic, speaking schema version 2; without BlueZ or the
  extra, `--ble` logs that Bluetooth is unavailable and the server carries on.
  Shots carry `event_id`, `shot_number`, profile, `carry_range`,
  `spin_source`, `launch_angle_confidence`, `final` and `enrichment`;
  hardware-enriched shots arrive twice, provisional then final, with one
  `event_id`. Phones also get `club_changed`, `profiles`, `power_status`,
  `shot_processing`, `session_cleared` and `shot_deleted` events, and can
  `get_club`, `set_club`, `get_profiles`, `set_active_profile` and
  `get_power_status` through the same server functions Socket.IO uses. BLE is
  unauthenticated, so it is read-and-select only: clearing sessions, deleting
  shots and editing profiles stay on the kiosk. Every club change (kiosk,
  phone, simulator) is broadcast over Socket.IO and BLE. `hello` reports the
  schema, features and characteristics. New
  `scripts/setup/configure_bluetooth.sh` (offered by `setup.sh`) sets
  `Client = false` under `[GATT]` in `/etc/bluetooth/main.conf`, which stops
  iPhones being asked to pair every 30 s. `start-kiosk.sh --ble` syncs the
  `ble` extra and `setup.sh` installs it. Tests run the real publisher against
  a loopback fake of Bless/BlueZ, and `tests/fixtures/ble_goldens/` holds
  framed hex goldens for client test suites
  (`scripts/ble/generate_goldens.py`). See
  [phone app connection](ios-ble.md). Behaviour changes: Socket.IO `set_club`
  now ignores `unknown` and a missing club (it used to fall back to driver),
  and a failed Socket.IO shot emit no longer stops BLE and simulator delivery.
- **Electron kiosk shell.** `scripts/start-kiosk.sh` now opens the UI in a pinned
  Electron window (`electron@44`) instead of whichever system browser happens to
  be installed. Chromium remains a fallback if Electron is not installed (including
  when Node is older than 22.12 or `npm install` fails and `ui/dist` already
  exists). Installing Electron needs **Node.js 22.12 or newer**. See
  [Electron Kiosk Shell](electron-kiosk-shell.md).
- **PAR-TEE connector.** `"type": "partee"` in `config/sim.json` streams shots
  to the [PAR-TEE](https://playpartee.com) iPhone app over OpenConnect V1 on the
  phone's Wi-Fi address (port 921 by default). Same shared codec as GSPro and
  OpenGolfSim; the header pill and "Sent to" panel read PAR-TEE.
- **Profiles replace players.** Shots are now attributed to a server-owned profile
  (a person *or* a place) with a stable id, persisted to
  `~/.config/openflight/profiles.json` (override with `OPENFLIGHT_PROFILES_PATH`
  or `--profiles-path`). Profiles can be renamed without orphaning their shots.
  Removing a profile is refused while it still has session rows. The socket
  exposes a single authoritative `profiles` snapshot plus
  `set_active_profile` / `add_profile` / `rename_profile` / `remove_profile`.
  Breaking: `set_player` / `player_changed` are gone, `Shot.player_name` is replaced
  by `profile_id` + `profile_name`, and existing browser-local player rosters are
  discarded.
- **Automatic OV9281 exposure control.** High-speed camera capture now measures
  the impact area every five seconds, restores the last known-good setting at
  startup, and selects a shutter/gain combination that preserves club contrast
  without excessive clipping or motion blur. Large lighting changes re-enter
  fast convergence while smaller changes require confirmation. Camera-derived
  shot analysis is withheld when lighting is unsuitable, but radar processing
  and shot display continue normally with an operator-facing lighting warning.
- **Instrument-panel kiosk UI.** The dashboard is a tabbed shell (Live, Stats,
  Shots, Camera, Profiles, Debug) instead of the previous stacked shot and stats
  views. Tap a Live metric to pin it top-left while keeping all ten metrics
  visible. The footer logo opens units, dark/light theme, language, simulator,
  and ball-detection status; a persistent footer power button opens the shutdown
  confirmation. Club (or training implement) selection is a Live header action.
  See the [UI README](https://github.com/open-flight/openflight/blob/main/ui/README.md).
- **Kiosk languages.** English, Spanish, French, and Portuguese. Choice is
  stored in `localStorage` (`openflight.locale:v1`).
- **Dark and light themes.** Toggle in the footer menu; stored as
  `openflight.theme` (default dark).
- **Synchronized OV9281 high-speed camera capture.** OpenFlight can now retain
  pre- and post-impact camera frames from the shared sound trigger, align them
  with OPS243 and IWR6843 captures, and use camera-assisted or camera-only
  fallbacks for horizontal launch, club path, and angle of attack. The Camera
  tab adds live alignment, crop, orientation, and lighting controls while the
  rolling buffer remains armed. See [OV9281 Camera](camera/README.md).
- **On-demand camera shot replay.** Camera-backed shots can open a 60 FPS
  slow-motion impact player from Live or Shots, with touch controls, scrubbing,
  and a trigger-frame impact marker. MP4 conversion starts only after a manual
  Replay selection, caches the result beside the raw capture, and reports
  retryable preparation or playback failures without affecting shot results.
- **Opt-in OPS243 internal hardware trigger.** `--trigger hardware` configures
  the radar's internal speed trigger with 25 mph, magnitude 25, and the tested
  `S#6` split at 30 ksps. Captures are parsed and the radar is re-armed with
  `PA` after each dump. The existing sound-trigger default and
  `--sound-pre-trigger` behavior are unchanged. Hardware mode requires and
  validates OPS243-A firmware v1.3.2 or newer in the 1.3 release train;
  firmware v1.3.1 is rejected because of a vendor data-sequence bug. See
  [OPS243 Internal Hardware Trigger](hardware-trigger.md).
- **Battery and external-power status for Raspberry Pi UPS boards.** OpenFlight
  can now display charging state and battery percentage, issue dismissible 20%
  and 10% warnings while discharging, and record throttled power telemetry in
  session logs. Enable the initial Geekworm X1202/X1206 provider with
  `--battery geekworm`; monitoring remains disabled when no provider is
  selected. The accompanying Pi setup installs native Linux power-supply
  telemetry and optional taskbar capacity support without enabling automatic
  shutdown or charging control. See [Battery Monitoring](using/battery.md).
- **System Prerequisites:** Documented missing binary dependencies (`swig`, `liblgpio-dev`, `python3-dev`) required prior to executing `./scripts/setup/setup.sh`.
- **Environment Reload Guidance:** Added instructions for reloading terminal environment variables (`source ~/.bashrc`) when installed dependencies or scripts (`setup.sh`, `start-kiosk.sh`) are not recognized in the current terminal session.
- **Configurable IWR6843 capture compression.** One firmware image can now
  switch at runtime between the recommended 24-frame, 3 ms, 53-bin IQ16
  profile and an advanced 36-frame, 2 ms, 32-bin IQ8 profile. Both retain the
  same 72 ms shot movie and all 3 TX x 4 RX channels. Per-frame range windows,
  timing, and IQ8 scales are carried in the dump so offline and live processing
  use the actual capture geometry. The dense profile uses a sparse scale
  preview to sustain the 2 ms HWA rearm budget and exposes missed frames,
  overruns, and clipped components through firmware `stats`.
- **OPS243 over the Raspberry Pi GPIO UART.** The radar can now run on the J3
  header instead of USB, which frees the Pi's USB power budget for the TI angle
  radar. Baud is the real wire rate on that transport and the factory default of
  19,200 would stretch a 40.6KB dump to 21 seconds, so the driver probes for the
  rate the board is actually using and raises it to 230,400 (`I5`), bringing a
  dump down to ~1.8 seconds. Every dump timeout now scales with the negotiated
  rate, so a link that settles low runs slowly instead of truncating captures.
  Pass `--radar-port /dev/ttyAMA0` (and optionally `--ops-baud`); USB behaviour
  is unchanged. `diagnose.py --ops-port` adds a preflight for the three
  UART-only failures that all look like an unresponsive radar — missing device
  node, a login console holding the port, and the OPS USB cable still plugged in
  (which silences the UART). See
  [Moving the OPS243 from USB to the Pi GPIO UART](build/ops243-uart.md).
- **Flash IWR6843 firmware directly from a Raspberry Pi.** Contributors no
  longer need an Intel Mac, UniFlash, or TI Cloud Agent for routine firmware
  updates. The guided terminal workflow verifies the image hash, offers a
  non-destructive bootloader probe, erases the existing image, transfers the
  replacement in acknowledged chunks, and requires the radar's ROM bootloader
  to verify the completed image. The current IWR6843LEVM still requires its
  physical flash-mode switch and reset button.
- **Experimental three-transmitter capture for horizontal launch direction.**
  The TX2 firmware variant captures all three transmitters while retaining the
  TX1/TX3 vertical array, giving the offline and live pipelines the antenna
  diversity needed to begin measuring left/right start direction.
- **On-chip range snapshots for smaller IWR6843 shot captures.** The radar uses
  its hardware accelerator and EDMA to retain 53 selected complex range-FFT
  bins in moving early, middle, and late windows instead of every raw ADC
  sample. The production ring keeps 18 frames at 4 ms spacing in a 549,542-byte
  dump while preserving vertical and horizontal processing inputs.
- **`--kld7` now delivers the full launch-angle pipeline by default.** Enabling
  the K-LD7 radars turns on the **two-ray multipath vertical launch-angle
  estimator** (per-frame demodulation that separates the ball from its floor
  reflection to recover true elevation instead of averaging across the
  multipath) plus the **ball-speed cosine correction** (OPS radial → true
  speed). Each shot is graded into a tour-derived Tier-1/Tier-2 confidence with
  a tour-average boost for suppressed reads; measurements that clear the
  physics guard but trip a soft consistency guard are shown as **marginal
  (one-dot) confidence** rather than silently replaced by the club estimate.
  Far-net flights are de-aliased past the FSK range wrap (`--net-distance`).
- `--kld7-mount-tilt` is **required** with `--kld7` (measure with a phone
  inclinometer — no safe default). `--kld7-angle-offset` defaults to the
  calibrated `1.5`.
- `--calculated-spin` (opt-in, off by default): replaces radar spin with the
  kinematic estimate `170·v·sin(LA)^1.2`; the measured value is retained in
  `spin_rpm_measured` for scoring.
- `--kld7-vertical-raw` test mode surfaces the raw radar angle for every shot
  (all display guards bypassed).
- **Club path from the IWR6843's pre-impact frames.** `Shot.club_path_deg` has
  been wired end to end since the K-LD7 era but unpopulated since that radar
  was deprecated. It now comes from the six pre-impact frames the L3-dump
  firmware already retains. The estimator fits `x(t)` and `y(t)` in Cartesian
  coordinates and reports `path = atan2(v_y, v_x)`; absolute azimuth enters
  additively rather than cancelling out, so a constant per-element phase error
  from the shipped array calibration (measured on a different board) shifts
  the reported path by a constant rather than the estimator itself — which is
  what `--iwr6843-azimuth-offset-deg` is for. Measured on a first-principles
  fixture across ±12°, absolute error grows with angle (0.034° at 4° to
  0.303° at −12°, roughly symmetric), so it separates deliberate in-to-out
  from out-to-in swings but does not support degree-level claims. Ships
  experimental; validate with `scripts/iwr6843/club_path_report.py` before
  trusting it.

### Changed
- Club physics and simulation defaults now lives in one immutable registry
- Core server, session logging, kiosk startup, and UI code now share canonical
  shot/session helpers and omit redundant compatibility paths.
- Session JSONL format version is now 2 after consolidating trigger and shot
  entries and removing obsolete entry types.
- Display mode (`/display`) now uses the same metric cards and theme tokens as
  the kiosk Live view.
- The vertical estimator is now a fixed cascade (two_ray → geometry →
  single-frame geometry → naive); it is no longer user-selectable. Launch-angle
  source and confidence semantics changed accordingly.

### Removed
- Deprecated integrated-camera detection, obsolete K-LD7 experiment/replay
  tooling, unused session-log writers, and their redundant tests and controls.
- `--kld7-vertical-estimator` (estimator is a fixed cascade), `--kld7-geometry`
  (kiosk preset), and `--ball-speed-cosine-correction` (folded into `--kld7`).
  `--kld7-bypass-vertical-gate` renamed to `--kld7-vertical-raw`.

### Fixed
- Kiosk startup no longer exits when the optional Alloy service is unavailable,
  and it rebuilds the UI bundle before launching the server.
- **Graceful IWR6843 shutdown.** Kiosk shutdown now asks the server to finish
  hardware cleanup before escalating to process signals. An active TI dump is
  allowed to complete, capture firmware is stopped and verified inactive, and
  the serial port is then closed. This prevents an interrupted L3 transfer or
  failed GPIO setup from leaving the radar unresponsive on the next startup.
- **Raspberry Pi 5 & OS Compatibility:** Updated UART configuration documentation to support Debian Bookworm and Raspberry Pi 5 hardware using `dtparam=uart0=on` alongside legacy `enable_uart=1`.
- **UART Diagnostic Commands:** Simplified UART verification instructions in `docs/iwr6843/README.md` and `docs/ops243-uart-migration.md` using `grep -E` to check for both legacy and modern device-tree parameters simultaneously across config paths.
- Session logging: serialize all access to the session JSONL file with a
  lock. The `log_*` methods are called concurrently from the OPS243
  capture thread, the K-LD7 stream thread, and Flask-SocketIO handlers;
  without synchronization, large entries (e.g. `rolling_buffer_capture`
  with 2×4096 samples) could interleave and corrupt JSONL lines, and a
  write could race `end_session()` closing the file (`AttributeError` /
  `ValueError: I/O operation on closed file`). Corrupt lines break the
  offline replay tooling that depends on these logs.
- IWR6843 runtime: the ball-estimate call passed a hardcoded
  `tdm_sign_policy="positive"` instead of the runtime's configurable field
  (the club-path fallback already honored the field, and offline replay
  plumbs a caller-supplied policy end to end). Any non-default policy
  silently produced different live-vs-replay answers for the same capture.
  Live behavior with the default is unchanged.
- **GPIO startup on a Raspberry Pi 5.** Anything using the sound-trigger GPIO —
  the IWR6843 capture monitor and the GPIO sound trigger — died with
  `BadPinFactory: Unable to load any default pin factory!`. The cause is
  upstream: gpiozero 2.0.1.post2 (the latest release) calls `os.path.exists`
  in its lgpio chip auto-detection without importing `os`, and that code path
  only runs on a Pi 5, so gpiozero swallows the `NameError` and every remaining
  backend then fails for its own reason. OpenFlight now selects the lgpio
  factory itself with an explicit gpiochip, which skips the broken branch.
  `OPENFLIGHT_GPIO_CHIP` overrides the chip if a kernel update renumbers the
  header. Note that `GPIOZERO_PIN_FACTORY=lgpio` was never a workaround — it
  forces the same failing call.
- IWR6843 range-snapshot capture now freezes only at a completed ring boundary
  and correctly rearms the HWA/EDMA chain, preventing partial or one-shot-only
  captures during repeated shots.
- K-LD7 tracker: shots could silently lose their launch angle when the
  stream thread appended a frame while the shot path iterated the ring
  buffer (`snapshot_buffer` / `_radc_frames_for_extraction`). CPython
  raises `RuntimeError: deque mutated during iteration` for this, and
  the server's broad K-LD7 exception handler swallowed it, so the shot
  was reported without an angle and no error was visible. Buffer reads
  now copy under a lock; appends and resets take the same lock.
- **One collapsed channel no longer drags the launch angle down.** The vertical
  estimator averaged its two channel estimates unweighted. On a 0.229 m, 5.5°
  mount the `two8` channel collapsed to about 0° on five of six shots while
  `four4_path_tdm` read 15.3–22.0°, so five 7-irons that actually launched near
  17° were reported at 7–9°, each stamped with 0.95 confidence while
  `component_std_deg` sat at 8–10° in the log. Across a seven-shot session the
  plain mean read 10.9° with one channel collapsed; channel selection recovers
  18.3°. Channels that disagree beyond 8° now resolve to the better-supported
  one with reduced confidence; channels that agree are still averaged.
- **Launch-angle confidence is derived instead of hardcoded.** Both the vertical
  and horizontal angles reported a constant 0.95. The horizontal case computed
  HLCMF-v0 coherence, logged it, and then discarded it in favour of the
  constant, so five estimates whose own channels disagreed by 8–10° were
  presented as high confidence. Vertical confidence now follows channel
  agreement and corroboration, horizontal follows coherence, and `spin_axis_deg`
  gates on the horizontal leg rather than appearing the moment club path exists.
- **Track-span floor relaxed from 18 ms to 15 ms, and the span is now logged.**
  Recovers usable captures — one range session went from 6/7 accepted at a
  10.9° mean to 7/7 at 18.3°, and the 18 ms → 15 ms change is what recovered
  the seventh shot. The span is now recorded, since it was the gate rejecting
  most shots and was invisible without an offline replay.
- **A channel that measured nothing can no longer win the channel selection.**
  Objective curvature scored 0 both when a channel's minimum was genuinely
  flat and when its minimum sat on the edge of the −5° to 45° search grid —
  two different things, since an edge minimum means the true angle lies
  outside the searched range and a real launch above 45° pins a perfectly
  healthy channel there. Curvature now returns "no measurement" for an edge
  minimum, and such a channel takes no part in selection, in the spread
  comparison, or in the reported `component_std_deg`. When the channels
  disagree and none has positive curvature — all flat, all off-grid, or
  unscored — the shot is rejected as `rejected_no_conditioned_channel`
  instead of returning whichever channel came first in the dictionary, which
  was `two8`, the one that collapses.
- **The `fast_*` estimates no longer veto corroboration they cannot win.** All
  five components fed the agreement comparison while only the two channel
  models could be selected, so one `fast_*` outlier pushed the spread past
  the 8° gate and cut two channels agreeing to 0.4° down to a single channel
  flagged as uncorroborated and derated. They are diagnostic-only: still
  logged in `components_deg`, now excluded from the selection decision and
  from `component_std_deg`. Affects raw-ADC captures only — range-snapshot
  captures never computed the fast-time models.

### Known Limitations

Deferred pending a session paired with a reference instrument. See
[the IWR6843 operator guide](iwr6843/calibration.md#launch-angle-estimator-limitations).

- **The calibration tilt sweep cannot recommend a tilt.** It minimises
  `component_std_deg`, which is monotonic in tilt across the swept window, so
  its minimum lands on a window edge instead of the mount angle: on the
  2026-07-25 session, with the mount measured at 5.5°, a ±3° sweep returned
  2.5° on two shots and 8.5° on two others. Set tilt by physical measurement.
- **The curvature criterion is not scale-normalised.** `four4_path_tdm`'s
  objective range is 2–4× larger than `two8`'s, so most of the "3.7–10.7×
  sharper" margin is model scale — on one shot the true margin is 1.14×. It is
  validated as a degeneracy detector, not an accuracy ranker, and it is
  one-sided: a collapsed `four4_path_tdm` would likely still win.
- **Selecting is worse than averaging when both channels are healthy but
  disagree.** Monte Carlo at 6° of noise: 4.26° RMS averaging against 5.79°
  selecting, 7.93° on the disagreeing subset. The 8° gate's justification is a
  gap between one shot at 4.59° and six at 15.9–20.2°, from a single session,
  club, geometry and tilt.

### Changed
- Spin detection: drop the autocorrelation override branch. The autocorr
  peak inside the envelope search region often lands at minimum lag
  (~12000 RPM / upper rail) by spectral coincidence, which previously
  flipped legitimate mid-range FFT seam picks to the upper rail and got
  them rejected as bandpass-shoulder noise. The autocorr fallback still
  *confirms* the FFT pick when the two agree within 10%; disagreements
  are now logged for diagnostics but never replace the FFT result.
- Spin detection: lower `SPIN_SNR_MIN` from 3.0 → 2.5 so marginal but
  real seam tones are reported at low confidence instead of dropped.

### Added
- `scripts/analysis/replay_club_speed.py`: offline replay of a proposed
  MEDIAN club-speed picker against any session log. Builds the same
  candidate set the production picker uses, applies a 30 % magnitude
  floor, and reports the median speed for each `rolling_buffer_capture`
  alongside the originally logged (magnitude-pick) value, with smash
  factors as a physical sanity check. The script is exploratory and
  does not change production behaviour — it lets us inspect what a
  median-based picker would have produced before committing to a code
  change.
- `scripts/analysis/plot_spin_debug.py`: 4-panel diagnostic for a single
  `rolling_buffer_capture` (speed timeline, raw I/Q, bandpass envelope,
  envelope FFT spectrum) to inspect what the spin algorithm saw and why
  it accepted or rejected a shot.
- K-LD7 shot-correlation analysis workflow and theory writeup
  - `scripts/analyze_kld7.py --pair-shots` for offline club-to-ball pairing on `.pkl` captures
  - `docs/kld7-ball-detection-theory.md` with capture findings and detection rationale
- Persistent rolling buffer mode workaround for OPS243-A HOST_INT pin bug (per OmniPreSense)
  - `persist_rolling_buffer_mode()` method saves settings to flash memory
  - `test_rolling_buffer_persist.py` script for one-time radar setup and verification
  - Rolling buffer + sound trigger is now the default operating mode
- Grafana Alloy integration for shipping session logs to Grafana Cloud Loki
  - Setup script (`scripts/setup_alloy.sh`) and config (`config/alloy.alloy`)
  - Auto-starts with `start-kiosk.sh` when credentials are configured
  - Observability documentation with LogQL query examples
- Launch angle estimation from club type and ball speed (fallback when camera unavailable)
- Tunable Hough circle detection with all 5 parameters as CLI args (`--hough-param1`, `--hough-param2`, `--hough-min-radius`, `--hough-max-radius`, `--hough-min-dist`)
- Interactive `--tune` mode in `test_launch_angle.py` with live OpenCV trackbar sliders
- Mock mode now simulates realistic spin and launch angle data (TrackMan-based per-club averages)
- Sound trigger wiring guide with MOSFET circuit design (`docs/sound-trigger-wiring.md`)
- Camera integration with real-time ball detection in UI
- Ball detection indicator in header (shows detection status)
- Camera tab with live MJPEG stream and detection overlay
- Hough circle transform as default ball detector (replaces YOLO dependency)
- ByteTrack object tracking for persistent ball identification
- Club speed detection and smash factor calculation
- Rolling buffer mode for experimental spin rate detection
- Session logging to JSONL files (`~/openflight_sessions/`)
- I/Q streaming mode with FFT and 2D CFAR noise rejection
- `--mode rolling-buffer` flag for spin detection
- `--session-location` and `--log-dir` flags for session logging
- Roboflow API integration as optional detection backend
- YOLO performance tuning documentation for Raspberry Pi
- ONNX model export support for faster inference
- Threaded camera capture for improved FPS
- Rolling buffer spin detection documentation

### Changed
- K-LD7 launch-angle processing now uses OPS243 impact timestamps for live correlation
- K-LD7 ball-burst selection now prefers coherent far-target paths instead of averaging all far PDAT detections
- Live K-LD7 vertical launch angles now fall back to the existing club-and-speed estimate when the radar result is an obvious false positive
- Spin detection improved: Hann windowing, zero-padding to 256 points, band-limited search
- All shot metrics (spin, launch angle, club speed, carry) always shown in UI
- Shot logging unified — all metrics in single `shot_detected` entry
- Shot `mode` and `readings_data` are now proper dataclass fields (no more monkey-patching)
- Session logging enabled in mock mode for testing Alloy integration
- Default ball detection uses Hough circles instead of YOLO (no ML model required)
- Camera enabled by default in kiosk mode (use `--no-camera` to disable)
- Dropped Python 3.9 support (requires >=3.10)
- Updated Raspberry Pi setup guide with camera UI and observability instructions

## [0.2.0] - 2024-12-01

### Added
- Web UI with React frontend and Flask-SocketIO backend
- Real-time shot display with ball speed, carry distance, smash factor
- Session statistics view with per-club filtering
- Shot history with pagination
- Debug panel for radar tuning and raw readings
- Mock mode for development without hardware
- Kiosk mode script for Raspberry Pi deployment
- Systemd service for auto-start on boot
- Camera module for launch angle detection (experimental)
- Camera-based ball tracking for launch angle
- Club type selection (Driver through PW)

### Changed
- Migrated from CDM324/HB100 radar to OPS243-A
- Improved carry distance estimation model

## [0.1.0] - 2024-10-01

### Added
- Initial OPS243-A radar driver
- Basic launch monitor with shot detection
- CLI interface for monitoring shots
- Python API for integration
- Carry distance estimation based on ball speed

[Unreleased]: https://github.com/open-flight/openflight/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/open-flight/openflight/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/open-flight/openflight/releases/tag/v0.1.0
