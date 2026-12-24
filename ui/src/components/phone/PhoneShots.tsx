import type { ReactNode } from 'react';
import type { MessageKey } from '../../i18n/en';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import type { PhoneShape } from '../../utils/phone';
import type { Shot } from '../../types/shot';
import { PanelHeader } from '../panel/PanelHeader';
import {
  columnUnit,
  NUMBER_COLUMNS,
  shotCell,
  type FilterKey,
  type NumberColumn,
  type ShotColumn,
  type ShotFilter,
  type ShotRow,
  type ShotSort,
} from '../panel/shotTable';
import { PhoneSelect } from './PhoneSelect';
import { PhoneShotList, type PhoneColumn } from './PhoneShotList';

interface PhoneShotsProps {
  shape: Exclude<PhoneShape, null>;
  /** Filtered and sorted. */
  rows: ShotRow[];
  /** "388", or "12 of 388". */
  count: ReactNode;
  filter: ShotFilter;
  /** What each filter can be set to, everything first. */
  choices: Record<FilterKey, Array<{ id: string | null; name: string }>>;
  filterNames: Record<FilterKey, string>;
  columnNames: Record<ShotColumn, MessageKey>;
  onFilter: (filter: ShotFilter) => void;
  sort: ShotSort;
  spinEstimated: boolean;
  onSort: (column: ShotColumn) => void;
  onOpen: (shot: Shot) => void;
  onClear: () => void;
  isDefault: boolean;
  uploading: boolean;
  uploadMessage: string | null;
  onUpload: () => void;
  onExport: () => void;
}

/** What fits beside the club on an upright phone. */
const UPRIGHT_COLUMNS: readonly NumberColumn[] = ['ball_speed', 'launch_v', 'spin', 'carry'];
/** Gives its place to a number that is sorted by but has no column. */
const LEAST_COLUMN = 'spin';

const SORT_COLUMNS: readonly ShotColumn[] = ['when', 'number', 'player', 'club', ...NUMBER_COLUMNS];

/** `filter` uses null for everything; a list on the phone only holds words. */
const EVERY = '*';

export function upColumns(sort: ShotColumn): NumberColumn[] {
  const wanted = NUMBER_COLUMNS.find((column) => column === sort);
  return UPRIGHT_COLUMNS.map((column) =>
    wanted && column === LEAST_COLUMN && !UPRIGHT_COLUMNS.includes(wanted) ? wanted : column
  );
}

/** The Shots screen on a phone: the same shots, filters and order as the table, as a list that scrolls. */
export function PhoneShots({
  shape,
  rows,
  count,
  filter,
  choices,
  filterNames,
  columnNames,
  onFilter,
  sort,
  spinEstimated,
  onSort,
  onOpen,
  onClear,
  isDefault,
  uploading,
  uploadMessage,
  onUpload,
  onExport,
}: PhoneShotsProps) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  const shown = shape === 'upright' ? upColumns(sort.column) : NUMBER_COLUMNS;
  const columns = shown.map((column): PhoneColumn => {
    const guessed = column === 'spin' && spinEstimated;
    return {
      id: column,
      label: t(columnNames[column]),
      unit: guessed ? t('shot.estimated') : columnUnit(column, unitSystem),
      lead: column === 'carry',
      onSort: () => onSort(column),
      sorted: sort.column !== column ? undefined : sort.descending ? 'descending' : 'ascending',
      cell: (shot) => {
        const cell = shotCell(column, shot, unitSystem);
        // The heading already says so for the whole column.
        return guessed && cell.text !== null ? { ...cell, note: null } : cell;
      },
    };
  });
  return (
    <div className="panel phone-page">
      <PanelHeader
        title={t('nav.shots')}
        subtitle={<span role="status">{count}</span>}
        actions={
          <>
            <button
              type="button"
              className="phone-icon-button"
              disabled={uploading}
              aria-label={t(uploading ? 'shots.uploading' : 'shots.uploadCloud')}
              onClick={onUpload}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M7 18a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 10.5a3.8 3.8 0 0 1-.5 7.5M12 20v-8M9 14.5l3-3 3 3" />
              </svg>
            </button>
            <button
              type="button"
              className="phone-icon-button"
              disabled={rows.length === 0}
              aria-label={t('shots.exportCsv')}
              onClick={onExport}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 3v11M8 10.5l4 4 4-4M5 16v4h14v-4" />
              </svg>
            </button>
          </>
        }
      />
      <div className="phone-pills">
        {isDefault ? null : (
          <button type="button" className="phone-pill phone-pill--clear" onClick={onClear}>
            {t('shots.clear')}
          </button>
        )}
        {(Object.keys(choices) as FilterKey[]).map((key) => (
          <PhoneSelect
            key={key}
            ariaLabel={filterNames[key]}
            value={filter[key] ?? EVERY}
            options={choices[key].map(({ id, name }) => ({ id: id ?? EVERY, name }))}
            active={filter[key] !== null}
            onChange={(id) => onFilter({ ...filter, [key]: id === EVERY ? null : id })}
          />
        ))}
        <PhoneSelect
          ariaLabel={t('shots.sortBy')}
          value={sort.column}
          options={SORT_COLUMNS.map((id) => ({ id, name: id === 'when' ? t('shots.newest') : t(columnNames[id]) }))}
          active={sort.column !== 'when'}
          onChange={onSort}
        />
      </div>
      <div className="phone-page__scroll">
        {uploadMessage ? (
          <p className="page__note" role="status">
            {uploadMessage}
          </p>
        ) : null}
        {rows.length === 0 ? (
          <div className="panel__body panel__body--empty">
            <span className="panel__empty-title">{t('shots.noMatch')}</span>
            <button
              type="button"
              className="page__button"
              onClick={() => onFilter({ player: null, club: null, day: null })}
            >
              {t('shots.showAll')}
            </button>
          </div>
        ) : (
          <PhoneShotList
            key={JSON.stringify([filter, sort])}
            rows={rows}
            columns={columns}
            ariaLabel={t('shots.recordedAria')}
            byDay={sort.column === 'when'}
            showPlayer={filter.player === null}
            onOpen={onOpen}
          />
        )}
      </div>
    </div>
  );
}
