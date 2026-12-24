import { Fragment, type CSSProperties } from 'react';
import type { Shot } from '../../types/shot';
import { useI18n } from '../../i18n/useI18n';
import { ShotCellText } from '../panel/ShotCellText';
import { clockText, whenText } from '../panel/sessionShots';
import { clubFullText, clubText, dayKey, dayText, playerName, type ShotCell } from '../panel/shotTable';
import { useGrowingList } from './useGrowingList';

export interface PhoneColumn {
  id: string;
  label: string;
  unit: string;
  /** The number the row is about: larger, at the right end. */
  lead?: boolean;
  cell: (shot: Shot) => ShotCell;
  /** Sorts by this column; the heading is plain text without it. */
  onSort?: () => void;
  sorted?: 'ascending' | 'descending';
}

export interface PhoneRow {
  shot: Shot;
  number: number;
}

interface PhoneShotListProps {
  rows: PhoneRow[];
  columns: PhoneColumn[];
  ariaLabel: string;
  /** Under a heading for each day; only for a list in time order. */
  byDay: boolean;
  showPlayer?: boolean;
  selected?: string | null;
  onOpen: (shot: Shot) => void;
}

/** Shots on a phone: one tall row each, club at the left, its numbers beside it. Scrolls with its page. */
export function PhoneShotList({
  rows,
  columns,
  ariaLabel,
  byDay,
  showPlayer = false,
  selected = null,
  onOpen,
}: PhoneShotListProps) {
  const { t } = useI18n();
  const { shown, endRef } = useGrowingList(rows);
  return (
    <div
      className="phone-shots"
      role="table"
      aria-label={ariaLabel}
      aria-rowcount={rows.length}
      style={{ '--columns': columns.length } as CSSProperties}
    >
      <div className="phone-shots__headings" role="row">
        <span role="columnheader">{t('shots.colClub')}</span>
        {columns.map(({ id, label, unit, onSort, sorted }) => (
          <span key={id} role="columnheader" aria-sort={onSort ? (sorted ?? 'none') : undefined}>
            {onSort ? (
              <button type="button" onClick={onSort}>
                {label}
                <small>
                  {unit}
                  {sorted ? <i aria-hidden="true">{sorted === 'descending' ? ' ▼' : ' ▲'}</i> : null}
                </small>
              </button>
            ) : (
              <>
                {label}
                <small>{unit}</small>
              </>
            )}
          </span>
        ))}
      </div>
      {shown.map(({ shot, number }, at) => {
        const day = dayKey(shot);
        const newDay = byDay && (at === 0 || dayKey(shown[at - 1].shot) !== day);
        const when = byDay ? clockText(shot) : whenText(shot);
        return (
          <Fragment key={shot.timestamp}>
            {newDay ? (
              <div className="phone-shots__day" role="row">
                <span role="cell">{dayText(day)}</span>
              </div>
            ) : null}
            <div className="phone-shot" role="row" data-selected={shot.timestamp === selected || undefined}>
              <span className="phone-shot__club" role="cell">
                {/* Its area covers the whole row. */}
                <button
                  type="button"
                  aria-haspopup="dialog"
                  aria-label={[t('shots.open', { n: number }), playerName(shot), clubFullText(shot)].join(', ')}
                  onClick={() => onOpen(shot)}
                >
                  {clubText(shot)}
                </button>
                <small>{showPlayer ? playerName(shot) : when}</small>
              </span>
              {columns.map(({ id, lead, cell }) => (
                <span key={id} role="cell" className={lead ? 'phone-shot__lead' : undefined}>
                  <ShotCellText {...cell(shot)} />
                </span>
              ))}
            </div>
          </Fragment>
        );
      })}
      <span ref={endRef} className="phone-shots__end" />
    </div>
  );
}
