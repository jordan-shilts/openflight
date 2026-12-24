export interface Club {
  id: string;
  /** Compact picker tile, e.g. "7i". */
  label: string;
  /** Prose name for the header, e.g. "7 Iron". */
  name: string;
}

// Clubs grouped by type. Object insertion order is preserved and drives the
// display order in both the ClubPicker dropdown and the ClubSelectScreen.
export const CLUBS_BY_TYPE: Record<string, Club[]> = {
  Irons: [
    { id: '2-iron', label: '2i', name: '2 Iron' },
    { id: '3-iron', label: '3i', name: '3 Iron' },
    { id: '4-iron', label: '4i', name: '4 Iron' },
    { id: '5-iron', label: '5i', name: '5 Iron' },
    { id: '6-iron', label: '6i', name: '6 Iron' },
    { id: '7-iron', label: '7i', name: '7 Iron' },
    { id: '8-iron', label: '8i', name: '8 Iron' },
    { id: '9-iron', label: '9i', name: '9 Iron' },
    { id: 'pw', label: 'PW', name: 'Pitching Wedge' },
    { id: 'gw', label: '52°', name: 'Gap Wedge 52°' },
    { id: 'sw', label: '56°', name: 'Sand Wedge 56°' },
    { id: 'lw', label: '60°', name: 'Lob Wedge 60°' },
  ],
  Hybrids: [
    { id: '3-hybrid', label: '3H', name: '3 Hybrid' },
    { id: '5-hybrid', label: '5H', name: '5 Hybrid' },
    { id: '7-hybrid', label: '7H', name: '7 Hybrid' },
    { id: '9-hybrid', label: '9H', name: '9 Hybrid' },
  ],
  Woods: [
    { id: 'driver', label: 'DR', name: 'Driver' },
    { id: '3-wood', label: '3W', name: '3 Wood' },
    { id: '5-wood', label: '5W', name: '5 Wood' },
    { id: '7-wood', label: '7W', name: '7 Wood' },
  ],
  Putter: [{ id: 'putter', label: 'PT', name: 'Putter' }],
};

export const ALL_CLUBS: Club[] = Object.values(CLUBS_BY_TYPE).flat();

/** The full swing clubs, longest first, with hybrids beside the irons they replace. */
export const BAG_CLUB_IDS: readonly string[] = [
  'driver',
  '3-wood',
  '5-wood',
  '7-wood',
  '2-iron',
  '3-hybrid',
  '3-iron',
  '4-iron',
  '5-hybrid',
  '5-iron',
  '6-iron',
  '7-hybrid',
  '7-iron',
  '8-iron',
  '9-hybrid',
  '9-iron',
  'pw',
  'gw',
  'sw',
  'lw',
];

/** An amateur's average ball speed in mph, the same as in src/openflight/clubs/physics.py. */
export const AVERAGE_BALL_SPEEDS: Readonly<Record<string, number>> = {
  driver: 143,
  '3-wood': 135,
  '5-wood': 128,
  '7-wood': 122,
  '2-iron': 120,
  '3-hybrid': 123,
  '3-iron': 118,
  '4-iron': 114,
  '5-hybrid': 118,
  '5-iron': 110,
  '6-iron': 105,
  '7-hybrid': 112,
  '7-iron': 100,
  '8-iron': 94,
  '9-hybrid': 106,
  '9-iron': 88,
  pw: 82,
  gw: 76,
  sw: 73,
  lw: 70,
};

/** Ball speed over club speed for a clean strike, the same as in src/openflight/clubs/physics.py. */
export const CLEAN_SMASH: Readonly<Record<string, number>> = {
  driver: 1.48,
  '3-wood': 1.44,
  '5-wood': 1.42,
  '7-wood': 1.42,
  '2-iron': 1.37,
  '3-hybrid': 1.39,
  '3-iron': 1.36,
  '4-iron': 1.35,
  '5-hybrid': 1.38,
  '5-iron': 1.35,
  '6-iron': 1.34,
  '7-hybrid': 1.37,
  '7-iron': 1.34,
  '8-iron': 1.33,
  '9-hybrid': 1.36,
  '9-iron': 1.33,
  pw: 1.25,
  gw: 1.23,
  sw: 1.22,
  lw: 1.2,
};

/** Longest club first, then the putter, then anything that is not a club. */
export function inBagOrder(clubIds: Iterable<string>): string[] {
  const order = [...BAG_CLUB_IDS, 'putter'];
  const place = (id: string) => (order.includes(id) ? order.indexOf(id) : order.length);
  return [...clubIds].sort((a, b) => place(a) - place(b));
}

/** Short name for tight spots, e.g. "7i"; the id for anything that is not a club. */
export function getClubLabel(clubId: string): string {
  return ALL_CLUBS.find((club) => club.id === clubId)?.label ?? clubId;
}

export function getClubName(clubId: string): string {
  return ALL_CLUBS.find((club) => club.id === clubId)?.name ?? clubId;
}
