# The Shot screen

**Live** opens on the Shot screen: one number big enough to read from the ball,
over the range the ball flew down.

![The Shot screen after a 7 iron: 145 yards of carry over a driving range, with the other numbers beneath](images/shot-screen.png)

- **Tap a small number** to make it the big one. The two change places. The monitor remembers it.
- **Tap the big number** to fill the whole screen with it. It stays that way
  from shot to shot; tap again to go back.
- **Replay flight** plays the ball flight again.
- The button at the top steps through **Data** (every number at once),
  **Flight** (the side and top views) and back to **Shot**.

## How far to trust a number

| It looks like | It means |
| --- | --- |
| Solid digits | A sensor read it, or it was worked out from numbers sensors read. Carry says **calculated**, never measured. |
| Outlined digits | **Estimated**: no sensor read it, or carry rests on an estimated launch angle. |
| **Not read** | The monitor has nothing to show, so it shows nothing. |
| **Unsure read** | Something was hit, but its speed is not certain. It is saved and was not sent to the game. |
| **Not aimed** on the start direction | The camera had no target line, so left or right is not known. It never joins your usual. |
| A dotted flight line | Nobody read the direction, so the line goes straight ahead. |

## Your usual

The light band under a number is where eight of ten of your shots with that club
fall, and the orange mark is this shot. The line under the big number compares
the carry with the middle of your shots.

It needs five shots with the club, by the player who is up, from the stored
[shot history](cloud-sync.md) and today's session together. Unsure hits,
estimated numbers, simulated shots and putts never count. Spin has no band.
The stored shots are read when the screen connects; without them the
band is built from today's shots alone.
