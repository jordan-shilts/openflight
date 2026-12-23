---
icon: lucide/scale
---

# Compare with a commercial monitor

Hit the same balls in front of OpenFlight and a commercial launch monitor, then
score one against the other. The script reports missed shots, shots with no
direction, and the error of each measurement for each club.

It is offline: it reads logs, and changes no live number.

## Score a session

```bash
uv run python scripts/analysis/score_monitor_comparison.py \
    --openflight ~/openflight_sessions/session_YYYYMMDD_*.jsonl \
    --reference export.csv --reference-name TrackMan \
    --hit driver=10 --hit 7-iron=10 \
    --output-dir ~/comparison
```

| File | What it is |
| --- | --- |
| `report.md` | The result: shots caught, then a table per measurement |
| `comparison.csv` | Every pair, in `compare_trackman.py`'s layout for the other analysis scripts |
| `spin_truth.csv` | Only with `--recorder`: reference spin for each raw radar dump |

`--hit` is the number of balls you counted. Without it, a ball that both
monitors missed cannot show up. Results are never written over an input file, and
over an earlier result only with `--overwrite`.

## How shots are paired

The two lists are lined up in order, skipping shots only one monitor has. When
the export has a time for each shot, the script works out the difference between
the two clocks from the shots themselves, so the clocks don't have to agree.

**Get an export with times if you can.** On the TrackMan session in this repo,
with each of the 24 shots removed in turn, times named the right missing shot
all 24 times. Order and ball speed alone managed 7: similar shots with one club
can't be told apart. The report says which way was used.

Times need seconds. If they only go to the minute, or can't be read, the report
says so and pairs by order. Then no pair is certain, because a ball missed by each
monitor leaves two lists that still line up: every pair is marked `unsure_pair`,
and some misses may be hidden. Leave 20 seconds or more between balls: closer than
that, a shot can look like its neighbour.

A pair that could be two different swings is still scored, but the report lists
it and `comparison.csv` marks it `unsure_pair`, so other scripts don't take it as
truth.

A pair whose ball speeds are more than 5 mph apart is listed to check by hand.
It still counts, because the error may be OpenFlight's.

## Other brands' exports

Columns are found by name, and mph, km/h, m/s, yards, metres and feet are
converted. A hand-typed CSV works too: it needs `Ball Speed (mph)` and at least
one other column. Rows such as "Average" or "St Dev" are left out, and the report
says how many.

| If | Use |
| --- | --- |
| A column has an unusual name | `--column spin="Spin XYZ"` |
| A club has an unusual name | `--club "52 Wedge=gw"` |
| Left is positive in the export | `--flip-direction` (the report warns when it looks reversed) |
| The export has no times and lists the last shot first | `--newest-first` |
| The monitor only calculates something | `--not-measured club_path`, so OpenFlight is not judged by it |
| You want a different pass mark | `--target ball_speed=1` |

Spin that a TrackMan export marks as `Estimated` is never used to judge spin.
OpenFlight's own estimates (spin from the club, launch from the club table) are
scored in separate tables from what it measured, and so are its low-confidence
club path and attack angle.

## Check spin measured from the radar

Point `--recorder` at the swing recorder's session folder, the one holding
`radar.jsonl` and `ops243.jsonl`. `spin_truth.csv` then lists the reference spin
under each radar dump's own number, in the layout the spin replay scripts take as
`--comparison`. Doubtful pairs keep their mark, and only rows marked `good` are
truth. Each dump is used once. The report also says whether each missed shot was recorded but never shown.
