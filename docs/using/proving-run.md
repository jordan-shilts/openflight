# The proving run

A proving run is a short, fixed list of real balls and checks. You do it outdoors
after a software change and say, step by step, whether the monitor got it right.

![A proving run asking if the shot was right](images/proving-run.png)

1. Press **Start**. The Shot screen opens with a row that says what to hit.
2. Hit the ball. The row then says what to check. Press **Right** or **Wrong**.
3. If nothing shows, press **It showed nothing**. That is saved as a missed
   strike, which is just as useful as a wrong number.
4. For a practice swing nothing may show. Press **Nothing showed**. A shot that
   does show is saved as a false hit, also when it shows up to ten seconds after
   you pressed. If it was the next ball, **Undo** gives it to that step.

5. A step without a swing, such as a reload, shows what to do and what to check
   together. Press **Right** or **Wrong**. A shot hit meanwhile shows as usual but
   is not part of the run, and the screen says so.

The buttons turn faint for a moment after each ball and ignore presses, so a
double tap cannot mark the next one.

You can stop at any time and press **Continue** later. Every mark is saved as you
make it, so a reload or a shutdown loses nothing. After a reload the row comes back
by itself; after a shutdown open **Practice**, **Proving run**, **Continue**. The page has **Undo last mark**
and **Skip this step**, and a reason to pick for each wrong ball if you want to.

If you hit again before marking a ball, both shots are kept. Mark the earlier one
on the page. A shot too many becomes an extra ball of the same step.

## What counts

- An unsure shot counts as shown, and is saved as unsure.
- Simulated shots and other players' shots never count. The run pauses while
  another player is up.
- A run where everything was right means it was right on that day. It
  does not promise that every shot will be.

## Changing the list

The list is one file, `ui/src/data/provingRun.json`. Each step has:

| Field | Meaning |
| --- | --- |
| `id` | A short name, different for each step |
| `count` | How many times. Usually 1 |
| `expect` | `shot`; `nothing` for a practice swing; `check` for a step without a swing |
| `club` | Optional. A club id from `ui/src/data/clubs.ts`, saved with the run to compare with the club on each shot |
| `do` | What to hit or do, up to 42 characters |
| `check` | What has to be right on screen, up to 42 characters |
| `note` | Optional. A warning shown with the step, such as a fix that is not installed yet |

Texts need `en`; `es`, `fr` and `pt` are optional. Change `version` with every
edit: the next run then uses the new list, and earlier runs stay as they were.
Keep balls with the same club together. `npx vitest run provingList` in `ui/`
says what is wrong with the file, if anything.
