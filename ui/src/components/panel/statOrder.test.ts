import { describe, expect, it } from 'vitest';
import { withHero } from './statOrder';

describe('swapping a tile with the big number', () => {
  const ORDER = ['carry', 'ball', 'club', 'launch'];

  it('gives the tapped tile the old big number and moves nothing else', () => {
    const first = withHero(ORDER, 'ball');
    expect(first).toEqual(['ball', 'carry', 'club', 'launch']);
    expect(withHero(first, 'launch')).toEqual(['launch', 'carry', 'club', 'ball']);
  });

  it('leaves the row alone for the number already up, or one it does not hold', () => {
    expect(withHero(ORDER, 'carry')).toEqual(ORDER);
    expect(withHero(ORDER, 'smash')).toEqual(ORDER);
  });
});
