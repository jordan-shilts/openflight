import { describe, expect, it } from 'vitest';
import { draggedTo, netTooClose, roomLayout, type Room } from './roomLayout';

const KIOSK = { width: 976, height: 330, rem: 24 };
const SIZES = [
  KIOSK,
  { width: 778, height: 254, rem: 18 },
  { width: 778, height: 200, rem: 18 },
  { width: 354, height: 360, rem: 18 },
];
const garage: Room = { ball: 1.5748, net: 4.4958, height: 0.1524 };
const INCH = 0.0254;

describe('roomLayout', () => {
  it('measures the net from the monitor, not from the ball', () => {
    const { front, ballX, endX, scale } = roomLayout(garage, KIOSK);
    expect((endX - front) / scale).toBeCloseTo(4.4958);
    expect((ballX - front) / scale).toBeCloseTo(1.5748);
  });

  it('keeps every part and every button inside the picture, whatever the distances', () => {
    for (const size of SIZES) {
      for (const ball of [null, 0.6, 1.5748, 6]) {
        for (const net of [null, 1, 4.4958, 15]) {
          for (const height of [0.02, 0.1524, 1.5]) {
            const layout = roomLayout({ ball, net, height }, size);
            const at = JSON.stringify({ size, ball, net, height });
            for (const x of [layout.ballX, layout.endX]) {
              expect(x, at).toBeGreaterThan(layout.front);
              expect(x, at).toBeLessThan(size.width);
            }
            expect(layout.netTop, at).toBeGreaterThanOrEqual(0);
            expect(layout.monitor.top, at).toBeGreaterThanOrEqual(0);
            expect(layout.monitor.bottom, at).toBeLessThanOrEqual(layout.ground);
            for (const tag of Object.values(layout.tags)) {
              expect(tag.height, at).toBeGreaterThanOrEqual(44);
              expect(tag.x, at).toBeGreaterThanOrEqual(0);
              expect(tag.y, at).toBeGreaterThanOrEqual(0);
              expect(tag.x + tag.width, at).toBeLessThanOrEqual(size.width);
              expect(tag.y + tag.height, at).toBeLessThanOrEqual(size.height);
            }
          }
        }
      }
    }
  });

  it('holds the floor still while a part is dragged', () => {
    const before = roomLayout(garage, KIOSK);
    const during = roomLayout({ ...garage, net: 4 }, KIOSK, before.scale);
    expect(during.ballX).toBe(before.ballX);
    expect(during.endX).toBeLessThan(before.endX);
  });

  it('writes the length from ball to net only when both are known and there is room', () => {
    expect(roomLayout(garage, KIOSK).gapX).not.toBeNull();
    expect(roomLayout({ ...garage, ball: null }, KIOSK).gapX).toBeNull();
    expect(roomLayout({ ...garage, net: null }, KIOSK).gapX).toBeNull();
    expect(roomLayout({ ...garage, net: 1.6 }, KIOSK).gapX).toBeNull();
  });
});

describe('draggedTo', () => {
  const drag = { from: 1.5748, scale: 200, step: INCH, min: 0.6, max: 6 };

  it('lands on whole inches', () => {
    expect(draggedTo({ ...drag, movedPx: 21 })).toBeCloseTo(66 * INCH, 4);
    expect(draggedTo({ ...drag, movedPx: 0 })).toBeCloseTo(1.5748, 4);
  });

  it('stays inside what the monitor accepts', () => {
    const nearest = draggedTo({ ...drag, movedPx: -5000 });
    const farthest = draggedTo({ ...drag, movedPx: 5000 });
    expect(nearest).toBeGreaterThanOrEqual(0.6);
    expect(nearest).toBeLessThan(0.6 + INCH);
    expect(farthest).toBeLessThanOrEqual(6);
    expect(farthest).toBeGreaterThan(6 - INCH);
  });
});

describe('netTooClose', () => {
  it('catches a net measured from the ball', () => {
    expect(netTooClose({ ball: 1.55, net: 2.06 })).toBe(true);
    expect(netTooClose({ ball: 1.55, net: 4.5 })).toBe(false);
  });

  it('says nothing without a net or a ball distance', () => {
    expect(netTooClose({ ball: 1.55, net: null })).toBe(false);
    expect(netTooClose({ ball: null, net: 1 })).toBe(false);
  });
});
