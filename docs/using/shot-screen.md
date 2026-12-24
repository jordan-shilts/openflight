# The Shot screen

**Live** opens on the Shot screen: one number big enough to read from the ball,
over the range the ball flew down.

![The Shot screen after a 7 iron: 145 yards of carry over a driving range, with the other numbers beneath](images/shot-screen.png)

- **Tap a small number** to make it the big one. The two change places. The monitor remembers it.
- **Tap the big number** to fill the whole screen with it. It stays that way
  from shot to shot; tap again to go back.
  The full screen number also names the shot ("Shot 24") and says which side it
  finished.
- **Replay flight** plays the ball flight again.
- The button at the top steps through **Data** (every number at once),
  **Flight** (the side and top views) and back to **Shot**.

## The last shot

From the moment a swing is being measured until a new shot arrives, the shot on
screen is dimmed and its caption starts with **Last shot**. It stays that way
after a swing with no ball seen or one that was not read, so a dimmed number is
never the swing you just made. A ball raked into place can set the camera off
too; that is why the number stays instead of being cleared. A new shot comes up
at full strength, even when it reads the same as the one before. Data and
Flight do the same, and name the shot above the numbers.

![After a swing with no ball seen: the row says Ready and No ball seen, and the dimmed 146 is marked Last shot](images/shot-screen-last.png)

## Hear the result

Open **More**, then **Units and language**, and turn on **Speak shots here**.
That screen then says:

- the shot, in as few words as will do: "152, 4 left". An estimate is "about
  152", and an unsure hit is "Not sure about that one", never a number.
- why a swing gave no number, and when the radar stops answering.

A short tone means the next shot can go.

![The menu with Speak shots here, Test sound and the note under it](images/speak-shots.png)

The switch is for that screen only and starts off. **Test sound** plays the tone,
which tells you whether the screen has a speaker. A screen without a voice says
so and has no switch; use a phone or a computer there. Keep a phone awake and its
volume up, because a locked phone stops talking.

## One alert at a time

Above the state row there is never more than one line: a shot the game missed
comes first, then the aim. When more waits behind it, the line says how many.

## How far to trust a number

The Shot, Data and Flight views follow the same rules.

| It looks like | It means |
| --- | --- |
| Solid digits | A sensor read it, or it was worked out from numbers sensors read. Carry says **calculated**, never measured. |
| Outlined digits | **Estimated**: no sensor read it, or carry rests on an estimated launch angle. |
| **Not read** | The monitor has nothing to show, so it shows nothing. On the Shot screen these share one small box at the end, which leaves the measured numbers more room. |
| **Unsure read** | Something was hit, but its speed is not certain. It is saved and was not sent to the game. Flight draws no line for it. |
| **Not aimed** on the start direction | The camera had no target line, so left or right is not known. It never joins your usual. |
| A dotted flight line | Nobody read the direction, so the line goes straight ahead. |
| A dashed line in the Flight view | The flight rests on an estimate, and so do its apex, landing angle and hang time. |

## Your usual

The light band under a number is where eight of ten of your shots with that club
fall, and the orange mark is this shot. The line under the big number compares
the carry with the middle of your shots.

It needs five shots with the club, by the player who is up, from the stored
[shot history](cloud-sync.md) and today's session together. Unsure hits,
estimated numbers, simulated shots and putts never count. Spin has no band.
The stored shots are read when the screen connects; without them the
band is built from today's shots alone.
