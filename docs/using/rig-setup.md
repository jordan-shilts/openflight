# Rig Setup

Launch angle depends on how far the ball sits from the TI radar. **Setup**,
under **More** on the touchscreen, keeps two saved locations so that number is entered
once, not every time you hit.

## Simulator

The simulator doesn't move, so measure it once with a tape:

- **Ball distance:** from the face of the red radar board to the ball, along
  the floor.
- **Net:** from the radar board to the net.
- **Radar height:** from the floor to the middle of the red board.

![Setup's picture of the room, with the radar's height, the ball and the net](../assets/images/setup-room.png)

Take hold of the radar, the ball or the net and drag it, or tap its number for
minus and plus; hold one to keep going. **Undo** puts back what you changed.
Changes apply on the next swing with no restart.

The height is drawn larger than it is, so you can see it move.

The next three swings in Simulator also teach the camera how big a ball looks
at that distance. If you correct the ball distance later, the camera relearns
from the following three swings. Going back to the earlier distance, as Undo
does, brings back what it had learned there. The height and the net don't
change what the camera learned.

## Course

On the course the distance changes each time you set the case down, so
**Auto** measures it. A golf ball is always the same size, so the camera reads
the distance from how big the ball looks before each swing. The net is off by
default.

The label under **Ball distance** says where the number came from:

| Label | Meaning |
| --- | --- |
| From camera | Measured from this swing's ball |
| Set by you | You adjusted it, or Auto has nothing better |
| Waiting for a swing | Auto is on and hasn't seen a ball yet |

To correct it, drag the ball or press minus or plus. That switches to your number until you
press **Auto** again. A hand adjustment never changes what the camera learned
in Simulator.

## What stays automatic

- **Tilt:** the case's tilt sensor compares each swing with the simulator, so
  sloped ground is corrected.
- **Club:** read from the club selected on the screen. The screen remembers
  that club, so the next start opens on it instead of Driver.
- **Radar height:** carries over as long as the case sits on the ground.

Ball height assumes the ball is on the ground or a mat, so a teed ball reads
slightly off.

## Straight line

Sideways launch needs to know which way is straight. Until that is set, the
H. launch tile stays empty.

1. Aim the case at your target.
2. Hit at least three shots at the target. Five is better.
3. Open **More**, then **Setup**, and press **Set** beside **Straight line**.

The average start line of your last five shots becomes zero, and it is saved.
Press **Set** again after moving the case in the simulator, or **Clear** to go
back to no sideways reading. The careful way to set it is with shots you can
see start on the line, such as putts rolled along a string.

The radar sits a hand's width above the floor, so it hears each ball twice:
directly, and off the floor. The recorder's default sideways method
(`--horizontal-method colocated`) compares only antenna positions that hear
both paths the same way, and reads the flight out to 3.4 m, before the net.

## Ready and Measuring

Reading the radar after a swing takes about two and a half seconds with the
recorder's default capture profile (seven with the full one). A swing made
during that read gets no reading from the TI radar: the camera and the speed
radar measure it if they can, and otherwise the row says **Swing missed**
(the session log keeps why, as `swing_missed`). Ready comes once the camera,
the TI radar and the speed radar can all take a swing, before the last swing's
numbers are worked out; they follow on screen a moment later. With the
camera-triggered recorder running,
the Live screen shows a colored row under the header, large enough to read from
the ball:

| Row | Meaning |
| --- | --- |
| Green, **Ready** | It can take a swing |
| Amber, **Measuring**, filling left to right | The last swing is being read. Wait for Ready |
| Green, **Ready** and **No ball seen** | The read finished and found no ball. A few words beside it say why, when the recorder knows. A warning about the radar comes first |
| Green, **Ready** and **Swing not read** | The radar read failed on that swing |
| Green, **Ready** and **Swing missed** | A swing came while the radar was still reading the last one, and nothing could measure it |
| Red, **Speed radar not ready** | The speed radar has not re-armed after the last swing: a swing now gets no club speed. Wait a moment for Ready |
| Green, **Ready** and **Hit measured, but it did not reach the screen** | The recorder measured a hit, but no shot arrived here |
| Red, **Radar not answering** | Press RESET on the red radar board |
| Red, **TI radar restarting** | The monitor is bringing the red radar board up by itself. Swings still record with the camera and the speed radar |
| Red, **Press RESET on the TI radar** | It could not start the board. Press its RESET and keep the case still. Swings still record meanwhile |
| Red, **Radar starting** | The board answered and is being set up. Don't press RESET again |
| Red, **Speed radar not answering** | Hits may be missed. Unplug the monitor for 10 seconds. A miss is still named here |
| Red, **Not measuring** | The recorder stopped, or the screen lost the monitor |

What the last swing gave stays up until the next swing or the next shot. The
number on screen stays too, marked as the
[last shot](shot-screen.md#the-last-shot). A setup that never had a recorder
shows no row. Radar-only swings show five tiles
(ball speed, carry, vertical launch, horizontal launch, spin). Club speed,
smash, spin axis, club path and attack angle return with the OPS243.

![The state row: Ready, Speed radar not ready, and Ready with Swing missed](images/state-row-readout.png)

The recorder reports its state with `--status-to
http://127.0.0.1:8080/api/shots/measuring`. Each time the speed radar re-arms
after a swing it notes how long that took in `ops243_rearm.jsonl`, beside
`ops243.jsonl`.

## Capture profiles

The wait is the radar's data crossing a serial cable, so it follows the size of
the capture. The recorder takes `--iwr6843-config`:

| Profile | Frames and samples | Wait |
| --- | --- | --- |
| `iwr6843_l3dump_ball_16f3ms_53bin_iq8.cfg` (default) | Flight frames only, 8-bit | about 2.4 s |
| `iwr6843_l3dump_ball_16f3ms_trim_iq8.cfg` | The default without the range the ball search never reads | about 2.1 s |
| `iwr6843_l3dump_ball_16f3ms_53bin_iq16.cfg` | Flight frames only, 16-bit | about 4.7 s |
| `iwr6843_l3dump_wide_24f3ms_53bin_iq16.cfg` | Everything, 16-bit | about 7.0 s |

The ball profiles drop the frames from before the camera trigger, which hold
no flight the ball estimators keep. Use the 16-bit ball profile to check
whether 8-bit samples cost any accuracy on your rig. The trimmed profile gave
the same balls, speeds and angles as the default when 367 recorded captures were
cut down to it, but it has not been used on a live radar yet. A profile is only a
start-up setting: leave the flag off and restart the recorder to go back.

To turn it on for the swing recorder's service, add this to its command line and
restart it (nobody hitting, and no RESET on the radar board):

```bash
--iwr6843-config config/iwr6843_l3dump_ball_16f3ms_trim_iq8.cfg
```

Use the file's full path if the service does not start in the recorder's folder.
