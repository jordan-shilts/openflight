import { ALL_CLUBS, BAG_CLUB_IDS, getClubLabel, getClubName } from '../../data/clubs';
import { getHtmlLang, t } from '../../i18n';
import type { Shot } from '../../types/shot';
import { getDisplayCarryYards, getSwingSpeedMph, isPuttShot, isSwingSpeedShot } from '../../types/shot';
import type { UnitSystem } from '../../utils/units';
import {
  formatDistance,
  formatRollDistance,
  formatSpeed,
  getDistanceUnit,
  getRollDistanceUnit,
  getSpeedUnit,
} from '../../utils/units';
import { isLoose, metricProvenance } from './provenance';
import { shotTime } from './sessionShots';
import { isSimulatedShot } from './usualRange';
import { whyCareful, whyMissing } from './whyMissing';

/** The Shots screen's table: which rows it shows, in which order, and what stands in each cell. */

export const NUMBER_COLUMNS = ['ball_speed', 'club_speed', 'launch_v', 'launch_h', 'spin', 'carry'] as const;
export type NumberColumn = (typeof NUMBER_COLUMNS)[number];
export type ShotColumn = 'number' | 'player' | 'club' | NumberColumn | 'when';

export interface ShotRow {
  shot: Shot;
  /** The player's first shot is 1. It stays the same whatever is shown. */
  number: number;
  /** Place among everybody's shots, oldest first; the one order that needs no clock. */
  order: number;
}

/** Null shows everything. */
export interface ShotFilter {
  player: string | null;
  club: string | null;
  day: string | null;
}

export type FilterKey = keyof ShotFilter;

export interface ShotSort {
  column: ShotColumn;
  descending: boolean;
}

export const NEWEST_FIRST: ShotSort = { column: 'when', descending: true };

/** `shots` oldest first, from `allShots`. */
export function shotRows(shots: Shot[]): ShotRow[] {
  const counts = new Map<string, number>();
  return shots.map((shot, order) => {
    const player = playerKey(shot);
    const number = (counts.get(player) ?? 0) + 1;
    counts.set(player, number);
    return { shot, number, order };
  });
}

/* ---- filters ---- */

function playerKey(shot: Shot): string {
  return shot.profile_id || shot.profile_name || '';
}

/** A shot whose time was not kept is on no day. */
const NO_DAY = '';

export function dayKey(shot: Shot): string {
  return shotTime(shot)?.toDateString() ?? NO_DAY;
}

const FILTER_KEYS: Record<FilterKey, (shot: Shot) => string> = {
  player: playerKey,
  club: (shot) => shot.club,
  day: dayKey,
};

export function filterRows(rows: ShotRow[], filter: ShotFilter): ShotRow[] {
  const wanted = (Object.keys(FILTER_KEYS) as FilterKey[]).filter((key) => filter[key] !== null);
  return rows.filter(({ shot }) => wanted.every((key) => FILTER_KEYS[key](shot) === filter[key]));
}

function clubPlace(club: string): number {
  const place = BAG_CLUB_IDS.indexOf(club);
  if (place >= 0) return place;
  // The putter, then training sticks and anything unknown.
  return BAG_CLUB_IDS.length + (ALL_CLUBS.some(({ id }) => id === club) ? 0 : 1);
}

export interface FilterChoice {
  id: string;
  count: number;
}

/**
 * What one filter can be set to, counted among the shots the other two let
 * through: players by shots, clubs in bag order, the newest day first.
 */
export function filterChoices(rows: ShotRow[], filter: ShotFilter, key: FilterKey): FilterChoice[] {
  const counts = new Map<string, number>();
  for (const { shot } of filterRows(rows, { ...filter, [key]: null }).reverse()) {
    const id = FILTER_KEYS[key](shot);
    counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  const choices = [...counts].map(([id, count]) => ({ id, count }));
  if (key === 'player') return choices.sort((a, b) => b.count - a.count);
  if (key === 'club') return choices.sort((a, b) => clubPlace(a.id) - clubPlace(b.id));
  return choices.sort((a, b) => (Date.parse(b.id) || 0) - (Date.parse(a.id) || 0));
}

export function dayText(day: string, now = new Date()): string {
  if (day === NO_DAY) return t('shots.noDay');
  if (day === now.toDateString()) return t('session.today');
  return new Intl.DateTimeFormat(getHtmlLang(), { weekday: 'short', day: 'numeric', month: 'short' }).format(
    new Date(day)
  );
}

/* ---- order ---- */

export function playerName(shot: Shot): string {
  return shot.profile_name || t('shots.noPlayer');
}

/** A stored shot can lack its club; see `storedShot`. */
export function clubLabel(id: string): string {
  return id === 'unknown' ? t('shots.noClub') : getClubLabel(id);
}

export function clubName(id: string): string {
  return id === 'unknown' ? t('shots.noClub') : getClubName(id);
}

/** What was swung: a club, or a training stick by its own name. */
export function clubText(shot: Shot): string {
  return shot.training_implement_label ?? clubLabel(shot.club);
}

export function clubFullText(shot: Shot): string {
  return shot.training_implement_label ?? clubName(shot.club);
}

/** In the units they are measured in; null where the shot has no such number. */
function numberValue(column: NumberColumn, shot: Shot): number | null {
  const swing = isSwingSpeedShot(shot);
  if (column === 'club_speed') return swing ? getSwingSpeedMph(shot) : shot.club_speed_mph;
  if (swing) return null;
  switch (column) {
    case 'ball_speed':
      return Number.isFinite(shot.ball_speed_mph) ? shot.ball_speed_mph : null;
    case 'launch_v':
      return shot.launch_angle_vertical;
    case 'launch_h':
      return shot.launch_angle_horizontal;
    case 'spin':
      return shot.spin_rpm;
    case 'carry': {
      // A putt rolls; its feet do not compare with yards through the air.
      const carry = getDisplayCarryYards(shot);
      return isPuttShot(shot) || !Number.isFinite(carry) ? null : carry;
    }
  }
}

function sortValue(column: ShotColumn, { shot, number, order }: ShotRow): number | string | null {
  switch (column) {
    case 'number':
      return number;
    case 'when':
      return order;
    case 'player':
      return shot.profile_name || null;
    case 'club':
      return clubPlace(shot.club);
    default:
      return numberValue(column, shot);
  }
}

/** Missing values come last both ways; equal ones newest first. */
export function sortRows(rows: ShotRow[], { column, descending }: ShotSort): ShotRow[] {
  const turn = descending ? -1 : 1;
  return rows
    .map((row) => ({ row, value: sortValue(column, row) }))
    .sort((a, b) => {
      const newest = b.row.order - a.row.order;
      if (a.value === null || b.value === null) {
        return Number(a.value === null) - Number(b.value === null) || newest;
      }
      const difference =
        typeof a.value === 'string' || typeof b.value === 'string'
          ? String(a.value).localeCompare(String(b.value))
          : a.value - b.value;
      return difference * turn || newest;
    })
    .map(({ row }) => row);
}

/** Names and clubs start from the top of the list, numbers from the biggest; a second press turns it round. */
export function nextSort(sort: ShotSort, column: ShotColumn): ShotSort {
  return sort.column === column
    ? { column, descending: !sort.descending }
    : { column, descending: column !== 'player' && column !== 'club' };
}

/* ---- cells ---- */

export interface ShotCell {
  /** Null when there is no number to show; `note` then says why. */
  text: string | null;
  /** What is wrong with the number, in a word or two; null when nothing is. */
  note: string | null;
}

function numberText(column: NumberColumn, value: number, unitSystem: UnitSystem): string {
  switch (column) {
    case 'ball_speed':
    case 'club_speed':
      return formatSpeed(value, unitSystem, 1);
    case 'launch_v':
      return value.toFixed(1);
    case 'launch_h': {
      const angle = Math.abs(value).toFixed(1);
      return Number(angle) === 0 ? angle : `${angle} ${t(value > 0 ? 'flight.rightShort' : 'flight.leftShort')}`;
    }
    case 'spin':
      return value.toLocaleString(getHtmlLang(), { maximumFractionDigits: 0 });
    case 'carry':
      return formatDistance(value, unitSystem, 0);
  }
}

/** Beside a number that is there but cannot be trusted. The heading names what was not seen or timed. */
function doubtNote(column: NumberColumn, shot: Shot): string | null {
  const provenance = metricProvenance(column, shot);
  if (!isLoose(provenance)) return whyCareful(column, shot);
  if (column === 'ball_speed') return t(provenance === 'unsure' ? 'shots.notConfirmed' : 'shots.notTimed');
  if (provenance === 'estimated' && (column === 'launch_v' || column === 'launch_h')) return t('shots.notSeen');
  return t(`shot.${provenance}`);
}

/** One number of a shot, or the reason it is missing. */
export function shotCell(column: NumberColumn, shot: Shot, unitSystem: UnitSystem): ShotCell {
  if (column === 'carry' && isPuttShot(shot)) {
    return {
      text: `${formatRollDistance(shot.roll_distance_ft, unitSystem)} ${getRollDistanceUnit(unitSystem)}`,
      note: doubtNote(column, shot),
    };
  }
  const value = numberValue(column, shot);
  return value === null
    ? { text: null, note: whyMissing(column, shot) ?? t('shot.notRead') }
    : { text: numberText(column, value, unitSystem), note: doubtNote(column, shot) };
}

export interface SpannedCell extends ShotCell {
  column: NumberColumn;
  /** How many columns it takes: one remark can stand for several numbers a putt or a swing never has. */
  span: number;
}

function swingRemark(shot: Shot, unitSystem: UnitSystem): string {
  return [
    shot.swing_speed_reading_count === undefined
      ? null
      : t('metric.readingsCount', { count: shot.swing_speed_reading_count }),
    shot.swing_speed_trigger_mph === undefined
      ? null
      : t('metric.trigger', {
          speed: formatSpeed(shot.swing_speed_trigger_mph, unitSystem, 1),
          unit: getSpeedUnit(unitSystem),
        }),
    shot.swing_speed_duration_ms === undefined ? null : `${shot.swing_speed_duration_ms.toFixed(0)} ms`,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** The six number columns of a row. */
export function rowCells(shot: Shot, unitSystem: UnitSystem): SpannedCell[] {
  const cell = (column: NumberColumn): SpannedCell => ({ column, span: 1, ...shotCell(column, shot, unitSystem) });
  if (isSwingSpeedShot(shot)) {
    return [
      { column: 'ball_speed', span: 1, text: null, note: t('shots.swingOnly') },
      cell('club_speed'),
      { column: 'launch_v', span: 4, text: null, note: swingRemark(shot, unitSystem) || null },
    ];
  }
  if (isPuttShot(shot)) {
    return [
      cell('ball_speed'),
      cell('club_speed'),
      { column: 'launch_v', span: 3, text: null, note: t('shots.putt') },
      cell('carry'),
    ];
  }
  const cells = NUMBER_COLUMNS.map(cell);
  // One word on the row will do for a shot from the test button.
  return isSimulatedShot(shot)
    ? cells.map((one, at) => (at === 0 ? { ...one, note: t('shot.simulated') } : one))
    : cells;
}

/** The small line under a heading. */
export function columnUnit(column: ShotColumn, unitSystem: UnitSystem): string {
  switch (column) {
    case 'ball_speed':
    case 'club_speed':
      return getSpeedUnit(unitSystem);
    case 'launch_v':
    case 'launch_h':
      return '°';
    case 'spin':
      return 'rpm';
    case 'carry':
      return getDistanceUnit(unitSystem);
    default:
      return '';
  }
}
