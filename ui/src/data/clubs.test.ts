import { describe, expect, it } from 'vitest';
import { ALL_CLUBS, BAG_CLUB_IDS, CLUBS_BY_TYPE, getClubLabel, getClubName } from './clubs';

describe('clubs data', () => {
  it('flattens every grouped club into ALL_CLUBS', () => {
    const grouped = Object.values(CLUBS_BY_TYPE).flat();
    expect(ALL_CLUBS).toHaveLength(grouped.length);
    expect(ALL_CLUBS).toEqual(grouped);
  });

  it('includes the driver default with a DR tile and Driver name', () => {
    const driver = ALL_CLUBS.find((c) => c.id === 'driver');
    expect(driver).toBeDefined();
    expect(driver?.label).toBe('DR');
    expect(driver?.name).toBe('Driver');
  });

  it('offers the putter in its own group as PT', () => {
    expect(CLUBS_BY_TYPE.Putter).toEqual([{ id: 'putter', label: 'PT', name: 'Putter' }]);
  });

  it('has unique club ids', () => {
    const ids = ALL_CLUBS.map((c) => c.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});

describe('bag order', () => {
  it('holds every club but the putter once', () => {
    const swung = ALL_CLUBS.map((club) => club.id).filter((id) => id !== 'putter');
    expect([...BAG_CLUB_IDS].sort()).toEqual(swung.sort());
  });

  it('has a short label for a club and the id for anything else', () => {
    expect([getClubLabel('gw'), getClubLabel('Swing Speed')]).toEqual(['52°', 'Swing Speed']);
  });
});

describe('getClubName', () => {
  it('returns the prose name used in the header', () => {
    expect(getClubName('driver')).toBe('Driver');
    expect(getClubName('7-iron')).toBe('7 Iron');
    expect(getClubName('putter')).toBe('Putter');
  });

  it('falls back to the id when the club is unknown', () => {
    expect(getClubName('not-a-club')).toBe('not-a-club');
  });
});
