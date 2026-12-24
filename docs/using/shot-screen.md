# The Shot screen

**Live** opens on the Shot screen: one number big enough to read from the ball,
over the range the ball flew down.

![The Shot screen after a 7 iron: 145 yards of carry on top of one stack of numbers, and the ball's flight over a driving range beside it](images/shot-screen.png)

- **The top bar** says how the monitor is doing, then who is playing and with which club.
  Tap the name or the club to change it. A game is only mentioned when none is connected.
- **Tap a small number** to make it the big one. The two change places. The monitor remembers it.
- **Tap the big number** to fill the whole screen with it. It stays that way
  from shot to shot; tap again to go back.
  The full screen number also names the shot ("Shot 24") and says which side it
  finished.
- **The flight** crosses the range from the ball: how high it went, how far, and to
  which side it finished. The ball flies when the shot arrives, and the numbers
  never wait for it. In the air the line fades behind the ball; at rest it is solid. The camera stays put, so two shots compare honestly; only for
  a chip under 40 yards does it step in, and the yardage lines say so. Small dots
  are your earlier shots with that club.
- **The curve** lies on the grass: the dashed line is where the ball would have gone had it
  kept its first direction, the white line is where it went, and the yellow between them is the curve.
  It is worked out from the club path, so a shot whose path was not read has only its shadow there.
  So do drivers, woods and hybrids, unless the monitor is started with `--wood-spin-axis`.
- **Tap the flight** to see it from straight above, and again to go back. There the
  dashed line is the target line, the faint lines are your last 20 shots with that
  club, and the words at the ball say how far left or right it came down. Sideways is
  drawn up to three times wider than along the range, so small misses show; the marks along
  both say how far. A shot whose direction was not read has no view from above.

  ![The same 7 iron from above: a line a little left of the target line, among the faint lines of earlier shots](images/shot-screen-above.png)
- **The arrow in a circle**, beside the landing angle and hang time, flies it again.
  A device set to reduce motion shows the finished line at once.
- The switch at the top shows which view you are on: **Picture** (this one) or
  **Data** (every number at once, over the same range). An upright phone has one
  button, which opens the other.

## The last shot

From the moment a swing is being measured until a new shot arrives, the shot on
screen is dimmed and its caption starts with **Last shot**. It stays that way
after a swing with no ball seen or one that was not read, so a dimmed number is
never the swing you just made. A ball raked into place can set the camera off
too; that is why the number stays instead of being cleared. A new shot comes up
at full strength, even when it reads the same as the one before. Data does
the same, and names the shot above the numbers.

![After a swing with no ball seen: the row says Ready and No ball seen, and the dimmed 145 is marked Last shot](images/shot-screen-last.png)

## Hear the result

Open **More**, then **Settings**, and turn on **Speak shots**.
That screen then says:

- the shot, in as few words as will do: "152, 4 left". An estimate is "about
  152", and an unsure hit is "Not sure about that one", never a number.
- why a swing gave no number, and when the radar stops answering.

A short tone means the next shot can go.

The switch is for that screen only and starts off. **Test** plays the tone,
which tells you whether the screen has a speaker. A screen without a voice says
so and has no switch; use a phone or a computer there. Keep a phone awake and its
volume up, because a locked phone stops talking.

## One alert at a time

Above the state row there is never more than one line: a shot the game missed
comes first, then the aim, then a card that is filling, then a player the game
named who is not here.

## How far to trust a number

Picture and Data follow the same rules. On the monitor's own Picture a number to doubt is
faint instead of outlined, and a small **i** means a tap says why.

| It looks like | It means |
| --- | --- |
| Solid digits | A sensor read it, or it was worked out from numbers sensors read. Carry is always worked out; a phone and Data say **calculated**. |
| Outlined or faint digits | **Estimated**: no sensor read it, or carry rests on an estimated launch angle. |
| **Estimated** beside Spin | The monitor cannot read spin and works it out. On the monitor's Picture its digits are solid all the same. |
| A dash, or a few words such as **Club not seen** | Nothing measured it, and that is why. On Picture, tap the dash for the words. |
| Solid digits with a few words, such as **Aim line carried over** | It was measured, but the monitor has a doubt about it: read it with care. |
| **Unsure** beside the big number | Something was hit, but its speed is not certain. It is saved and was not sent to the game. No flight is drawn for it, and every number is faint. Tap the big number for the reason. A phone, and the full screen number, say **Unsure read** instead. |
| **Not aimed** on the start direction | The camera had no target line, so left or right is not known. It never joins your usual. |
| A dotted flight line | Nobody read the direction, so the line goes straight ahead; or the flight rests on an estimate, and its height, landing angle and hang time say so. |

## Your usual

On the monitor's own screen a small slider stands beside carry, ball speed, club speed
and launch. Its middle is your average with that club, the light part is where eight of
ten of your shots fall, and the orange dot is this shot. A number that was not read, or is
only an estimate, leaves the slider without a dot.

On a phone the same band is under each number, direction too, with an orange mark for this
shot, and the line under the big number compares the carry with the middle of your shots.

It needs five shots with the club, by the player who is up, from the stored
[shot history](cloud-sync.md) and today's session together. Unsure hits,
estimated numbers, simulated shots and putts never count. Spin has neither.
The stored shots are read when the screen connects; without them it
is built from today's shots alone.
