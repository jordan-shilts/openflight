# OpenFlight UI — agent notes

The production UI is a **1024×600 Raspberry Pi kiosk**. Also ship **800×400**
and **800×480**. Assume a finger, not a mouse. `*` is
`touch-action: manipulation`, so native overflow scrolling often does not
work; Pi displays also report finger motion as mouse drags.

## Type (rem, scales with the screen)

Shot numbers, labels, and UI chrome must use **`rem`**, not `px`, so type
follows `html` font-size.

- `html` font-size is a **fluid clamp** (`index.css`): about **112.5%** on
  800-wide kiosks and **150%** at 1024-wide. Do not pin `html` to a fixed
  `150%`.
- Live metric values: size the **row** with `clamp(min-rem, min(vw, vh, cqi, cqb), max-rem)`.
  The unit is `em` so it tracks the number. `useSharedFitFontSize` then applies
  **one** size to every Live tile so 181 and 2,328 match; it shrinks the whole
  grid until the widest value + unit fits (`10,000`). Do not shrink tiles
  independently. No `px` font-size in CSS for those numbers, and no `min-width`
  breakpoint that jumps the size in one step.
- Keep `10,000` + unit inside the tile on 800×400, 800×480, and 1024×600
  (see `tests/e2e/live-metrics-layout.spec.ts`).

## Nothing scrolls

No kiosk screen may scroll, in either direction. A phone held upright may
scroll down as a normal page, never sideways.

- **Long lists turn pages.** `useRowsThatFit` measures how many rows fit,
  `usePages` cuts the list, and `Pager` draws the buttons. `PagedList` does all
  three for plain rows. Show fewer rows on a small screen, not smaller text.
- **One list scrolls:** the balls on Session (`SessionShots`), as its owner
  asked. `useDragScroll` moves it by finger, also where a Pi display reports
  the finger as a mouse. Don't add others.
- **Many clubs or players** are tiles (`ClubTiles`, `PickerOverlay`).
- **Something on top** of a screen is a `Sheet`. It has to fit too.
- **Few words.** A label, number or picture first; longer notes go behind
  `InfoButton`. The reason for a missing number (`whyMissing`) stays in sight.
- Targets are at least 44px. Gaps come from `--gap` and `--gap-in`.

`tests/e2e/no-scroll.spec.ts` opens every screen at every kiosk size and fails
on anything that scrolls, is cut off or is covered. Add new screens to it, and
test that the page buttons reach the last item.
