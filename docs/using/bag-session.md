# Bag and Session

## Bag

![Bag: carry and gaps for each club, and where one club lands](images/bag.png)

**Bag** shows how far the player who is up hits each club, longest club first.

- The band is where eight of ten carries land. The line on it, and the number,
  are the middle shot.
- The orange line marks the **widest gap** between two neighbouring clubs.
  Clubs that carry about the same distance are named too.
- **Last 10 each** counts only the ten latest shots with each club.
- **Tap a club** to see where its shots landed from above, and how far left or
  right the middle shot finishes.

A club needs five shots before it gets a band or counts towards a gap. Unsure,
estimated and simulated shots never count. Half and three-quarter wedge chart balls are part swings,
so they stay out as well, and the page says how many. The putter is not shown.

If the stored shots cannot be read, the page says so and shows today's.

## Session

![Session: today's balls with one club](images/session.png)

**Session** lists every ball the player hit today, newest first, one club at a
time. A ball that was read unsure stays in the list but not in the pattern.

After a restart or a cleared session the monitor's list starts empty. Balls stored
earlier today still count here, in the pattern and in the recap, and the page says
how many there are, but they can no longer be opened.

- **Pick a club** with the button under the list. Each club shows its usual
  carry, by the same rules as the Bag and marked "estimated" when too few
  launches were read, and how many balls were hit with it.
- **Hollow dots** in the strip on the right are balls whose side was not read, at
  the distance they went. Fainter ones are estimates.
- **Tap a ball** for all its values and how each was obtained: measured,
  calculated or estimated.
- **Delete** asks once more, then takes the ball off today's list. The stored
  [shot history](cloud-sync.md) keeps it, marked as deleted, and it no longer
  counts in Bag or the usual ranges. Balls deleted before this was added were
  not remembered and still count.
- **Finish session** sums up the day from full swings only. A ball slower than
  two thirds of an amateur's average with that club is a chip or a pitch and is
  left out. The **steadiest club** has the tightest carries for its distance, as
  long as 8 of 10 fall within 15% of it. **Work on next** is the club whose
  middle shot finishes farthest off line for its distance, by at least 3 yards
  and about 2 degrees. When no club stands out, or too few balls count, it says
  so. It clears nothing.

![The recap after pressing Finish session](images/session-recap.png)

Export, upload and clearing a session are still on **Shots** and **Stats**.
