import { describe, expect, it } from 'vitest';
import {
  heightToShare,
  netTooClose,
  RANGES,
  roomLayout,
  shareToHeight,
  snapped,
  type Room,
  type RoomSize,
} from './roomLayout';

const KIOSK: RoomSize = { width: 1024, height: 528, rem: 24, underSteps: true };
const SIZES: RoomSize[] = [
  KIOSK,
  { width: 800, height: 424, rem: 18, underSteps: true },
  { width: 800, height: 344, rem: 18, underSteps: true },
  { width: 354, height: 486, rem: 18, underSteps: false },
];
const garage: Room = { ball: 1.5748, net: 4.4958, height: 0.1524 };
const INCH = 0.0254;

describe('roomLayout', () => {
  it('measures the net from the monitor, not from the ball', () => {
    const { front, ballX, endX, scale } = roomLayout(garage, KIOSK);
    expect((endX - front) / scale).toBeCloseTo(4.4958);
    expect((ballX - front) / scale).toBeCloseTo(1.5748);
  });

  it('keeps every part and every number inside the picture, whatever the distances', () => {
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
            expect(layout.monitor.top, at).toBeGreaterThanOrEqual(layout.top - 1e-6);
            expect(layout.monitor.bottom, at).toBeLessThanOrEqual(layout.floor);
            for (const number of Object.values(layout.numbers)) {
              expect(number.x, at).toBeGreaterThanOrEqual(0);
              expect(number.x, at).toBeLessThan(size.width);
              expect(number.y, at).toBeGreaterThanOrEqual(0);
              // Three rem of digits and one of words fit under it.
              expect(number.y + 4 * size.rem, at).toBeLessThanOrEqual(size.height);
            }
          }
        }
      }
    }
  });

  it('draws the radar higher the higher it is, and large enough to see at 6 inches', () => {
    for (const size of SIZES) {
      const up = (height: number) => {
        const { floor, radar } = roomLayout({ ...garage, height }, size);
        return floor - radar.y;
      };
      expect(up(6 * INCH)).toBeGreaterThan(2 * size.rem);
      expect(up(7 * INCH)).toBeGreaterThan(up(6 * INCH));
      expect(up(1.5)).toBeGreaterThan(up(1) + 1);
    }
  });

  it('holds the floor still while a part is dragged', () => {
    const before = roomLayout(garage, KIOSK);
    const during = roomLayout({ ...garage, net: 4 }, KIOSK, before.scale);
    expect(during.ballX).toBe(before.ballX);
    expect(during.endX).toBeLessThan(before.endX);
  });
});

describe('heightToShare', () => {
  it('is undone by shareToHeight, so a drag starts from the height it has', () => {
    for (const metres of [RANGES.height.min, 0.1524, 0.9, RANGES.height.max]) {
      expect(shareToHeight(heightToShare(metres))).toBeCloseTo(metres, 6);
    }
  });
});

describe('snapped', () => {
  it('lands on whole inches', () => {
    expect(snapped(1.68, INCH, 0.6, 6)).toBeCloseTo(66 * INCH, 4);
    expect(snapped(1.5748, INCH, 0.6, 6)).toBeCloseTo(1.5748, 4);
  });

  it('stays inside what the monitor accepts', () => {
    const nearest = snapped(-20, INCH, 0.6, 6);
    const farthest = snapped(20, INCH, 0.6, 6);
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
