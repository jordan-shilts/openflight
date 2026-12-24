import { useMemo, useRef, useState, type CSSProperties } from 'react';
import { useShallow } from 'zustand/react/shallow';
import type { MessageKey } from '../../i18n/en';
import { useI18n } from '../../i18n/useI18n';
import type { PracticeRecord } from '../../services/practiceRecords';
import { socketService } from '../../services/socketService';
import { useUnitPreference } from '../../state/useUnitPreference';
import { useSystemStore } from '../../stores/useSystemStore';
import { useValidationStore } from '../../stores/useValidationStore';
import type { CameraReplay, Shot } from '../../types/shot';
import { buildValidationCsv, downloadCsv } from '../../utils/validationCsv';
import { useOwner } from '../../stores/useAccessStore';
import { usePhone } from '../../utils/phone';
import { PhoneShots } from '../phone/PhoneShots';
import { ClubTiles } from './ClubTiles';
import { Pager } from './Pager';
import { PanelHeader } from './PanelHeader';
import { whenText } from './shotWords';
import { ShotCellText } from './ShotCellText';
import { ShotSheet } from './ShotSheet';
import {
  clubFullText,
  clubLabel,
  clubName,
  clubText,
  columnUnit,
  dayText,
  filterChoices,
  filterRows,
  NEWEST_FIRST,
  nextSort,
  NUMBER_COLUMNS,
  playerName,
  rowCells,
  shotRows,
  sortRows,
  type FilterKey,
  type ShotColumn,
  type ShotFilter,
  type ShotRow,
  type ShotSort,
} from './shotTable';
import { partSwings } from './shotPool';
import { usePages, useRowsThatFit } from './usePages';
import './ShotsPanel.css';

interface ShotsPanelProps {
  /** Every shot, from `allShots`. */
  shots: Shot[];
  profileId: string;
  profileName: string;
  practiceRecords: PracticeRecord[];
  /** Left out where nothing can be deleted: the private website. */
  onDeleteShot?: (shot: Shot) => void;
  onReplay: (replay: CameraReplay) => void;
  /** For tests, which cannot tap. */
  initialFilter?: Partial<ShotFilter>;
  initialPicking?: FilterKey;
  initialOpen?: string;
}

/** Room for a number with a word under it, and the rows on a screen nobody measured. */
const SHOT_ROW_REM = 1.9;
const SHOT_ROWS = 6;

const COLUMN_NAMES: Record<ShotColumn, MessageKey> = {
  number: 'shots.colNumber',
  player: 'shots.colPlayer',
  club: 'shots.colClub',
  ball_speed: 'shots.colBallSpeed',
  club_speed: 'shots.colClubSpeed',
  launch_v: 'shots.colLaunch',
  launch_h: 'shots.colDirection',
  spin: 'shots.colSpin',
  carry: 'shots.colCarry',
  when: 'shots.colWhen',
};

const FILTERS: Record<FilterKey, { every: MessageKey; label: MessageKey; columns: number }> = {
  player: { every: 'shots.everyone', label: 'shots.filterPlayer', columns: 3 },
  club: { every: 'session.allClubs', label: 'stats.filterByClub', columns: 5 },
  day: { every: 'shots.allDays', label: 'shots.filterDay', columns: 4 },
};
const FILTER_KEYS = Object.keys(FILTERS) as FilterKey[];

const EVERYTHING: ShotFilter = { player: null, club: null, day: null };

function Headings({
  columns,
  sort,
  spinEstimated,
  onSort,
}: {
  columns: ShotColumn[];
  sort: ShotSort;
  spinEstimated: boolean;
  onSort: (column: ShotColumn) => void;
}) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  return (
    <div className="shots-panel__columns" role="row">
      {columns.map((column) => {
        const active = sort.column === column;
        const unit = columnUnit(column, unitSystem);
        return (
          <div
            key={column}
            className={`shots-panel__heading shots-panel__cell--${column}`}
            role="columnheader"
            aria-sort={active ? (sort.descending ? 'descending' : 'ascending') : 'none'}
          >
            <button type="button" onClick={() => onSort(column)}>
              <span>
                {t(COLUMN_NAMES[column])}
                {active ? (
                  <span className="shots-panel__arrow" aria-hidden="true">
                    {sort.descending ? '▼' : '▲'}
                  </span>
                ) : null}
              </span>
              {unit ? <small>{column === 'spin' && spinEstimated ? t('shot.estimated') : unit}</small> : null}
            </button>
          </div>
        );
      })}
    </div>
  );
}

function ShotTableRow({
  row: { shot, number },
  showPlayer,
  spinEstimated,
  onOpen,
}: {
  row: ShotRow;
  showPlayer: boolean;
  /** The heading already says so for the whole column. */
  spinEstimated: boolean;
  onOpen: () => void;
}) {
  const { t } = useI18n();
  const { unitSystem } = useUnitPreference();
  return (
    <div className="shots-panel__row" role="row">
      <div className="shots-panel__cell--number" role="cell">
        {/* Its area covers the whole row. */}
        <button
          type="button"
          className="shots-panel__row-main"
          aria-haspopup="dialog"
          aria-label={[t('shots.open', { n: number }), playerName(shot), clubFullText(shot)].join(', ')}
          onClick={onOpen}
        >
          <span className="shots-panel__index">{number}</span>
        </button>
      </div>
      {showPlayer ? (
        <div className="shots-panel__cell--player" role="cell">
          {playerName(shot)}
        </div>
      ) : null}
      <div className="shots-panel__cell--club" role="cell">
        {clubText(shot)}
      </div>
      {rowCells(shot, unitSystem).map(({ column, span, text, note }) => (
        <div
          key={column}
          className={`shots-panel__value shots-panel__cell--${column}`}
          role="cell"
          style={span > 1 ? { gridColumnEnd: `span ${span}` } : undefined}
          aria-colspan={span > 1 ? span : undefined}
        >
          <ShotCellText text={text} note={column === 'spin' && spinEstimated && text !== null ? null : note} />
        </div>
      ))}
      <div className="shots-panel__cell--when" role="cell">
        {whenText(shot)}
      </div>
    </div>
  );
}

/** Every shot as a table: sorted by a tap on a heading, filtered by player, club and day, one tap from its details. */
export function ShotsPanel({
  shots,
  profileId,
  profileName,
  practiceRecords,
  onDeleteShot,
  onReplay,
  initialFilter = {},
  initialPicking,
  initialOpen,
}: ShotsPanelProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const owner = useOwner();
  const ownShots: ShotFilter = { ...EVERYTHING, player: profileId || null };
  const [filter, setFilter] = useState<ShotFilter>({ ...ownShots, ...initialFilter });
  const [picking, setPicking] = useState<FilterKey | null>(initialPicking ?? null);
  const [sort, setSort] = useState<ShotSort>(NEWEST_FIRST);
  const [open, setOpen] = useState<string | null>(initialOpen ?? null);
  const listRef = useRef<HTMLDivElement>(null);
  const { cloudUploadState, cloudUploadMessage } = useSystemStore(
    useShallow((state) => ({
      cloudUploadState: state.cloudUploadState,
      cloudUploadMessage: state.cloudUploadMessage,
    }))
  );

  const rows = useMemo(() => shotRows(shots), [shots]);
  const filtered = useMemo(() => filterRows(rows, filter), [rows, filter]);
  const sorted = useMemo(() => sortRows(filtered, sort), [filtered, sort]);
  const rowsThatFit = useRowsThatFit(listRef, SHOT_ROW_REM, SHOT_ROWS);
  const pages = usePages(sorted, rowsThatFit);
  const opened = rows.find(({ shot }) => shot.timestamp === open);
  const total = filterRows(rows, { ...EVERYTHING, player: filter.player }).length;
  const isDefault = FILTER_KEYS.every((key) => filter[key] === ownShots[key]);
  const spinEstimated = !filtered.some(({ shot }) => shot.spin_source === 'measured');
  const showPlayer = filter.player === null;
  const columns: ShotColumn[] = [
    'number',
    ...(showPlayer ? (['player'] as const) : []),
    'club',
    ...NUMBER_COLUMNS,
    'when',
  ];

  const show = (next: ShotFilter) => {
    setFilter(next);
    setPicking(null);
    pages.go(0);
  };
  const choiceName = (key: FilterKey, id: string): string => {
    if (key === 'club') return clubLabel(id);
    if (key === 'day') return dayText(id);
    if (id === profileId) return profileName;
    const known = rows.find(({ shot }) => shot.profile_id === id || shot.profile_name === id);
    return known ? playerName(known.shot) : t('shots.noPlayer');
  };

  const shownCount = filtered.length === total ? total : t('shots.shown', { count: filtered.length, total });
  const header = (
    <PanelHeader
      title={t('nav.shots')}
      subtitle={<span role="status">{shownCount}</span>}
      actions={
        rows.length === 0 ? null : (
          <>
            {isDefault ? null : (
              <button
                type="button"
                className="page__button shots-panel__clear"
                aria-label={t('shots.clear')}
                onClick={() => show(ownShots)}
              >
                <span aria-hidden="true">✕</span> <span>{t('shots.clear')}</span>
              </button>
            )}
            {FILTER_KEYS.map((key) => (
              <button
                key={key}
                type="button"
                className="page__button shots-panel__filter"
                data-filtering={filter[key] !== null || undefined}
                aria-expanded={picking === key}
                aria-label={`${t(FILTERS[key].label)}: ${filter[key] === null ? t(FILTERS[key].every) : choiceName(key, filter[key])}`}
                onClick={() => setPicking(picking === key ? null : key)}
              >
                <span>
                  {filter[key] === null
                    ? t(FILTERS[key].every)
                    : key === 'club'
                      ? clubName(filter[key])
                      : choiceName(key, filter[key])}
                </span>
                <span aria-hidden="true">▾</span>
              </button>
            ))}
          </>
        )
      }
    />
  );

  if (rows.length === 0) {
    return (
      <div className="panel shots-panel">
        {header}
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t('shots.noShots')}</span>
          <span className="panel__empty-detail">{t('shots.noShotsDetail')}</span>
        </div>
      </div>
    );
  }

  const handleExport = () => {
    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    downloadCsv(
      `openflight-validation-${stamp}.csv`,
      buildValidationCsv(filtered, useValidationStore.getState().entries)
    );
  };
  const handleSort = (column: ShotColumn) => {
    setSort(nextSort(sort, column));
    pages.go(0);
  };
  const sheet = opened ? (
    <ShotSheet
      key={open}
      shot={opened.shot}
      number={opened.number}
      partSwing={partSwings(practiceRecords).hasShot(opened.shot)}
      onReplay={onReplay}
      onClose={() => setOpen(null)}
      onDelete={
        onDeleteShot &&
        (() => {
          onDeleteShot(opened.shot);
          setOpen(null);
        })
      }
    />
  ) : null;

  if (phone) {
    const choicesOf = (key: FilterKey) => {
      const found = filterChoices(rows, filter, key).map(({ id }) => id);
      const now = filter[key];
      // A player without shots yet is still the one the list is set to.
      const ids = now === null || found.includes(now) ? found : [now, ...found];
      return [{ id: null, name: t(FILTERS[key].every) }, ...ids.map((id) => ({ id, name: choiceName(key, id) }))];
    };
    return (
      <>
        <PhoneShots
          shape={phone}
          rows={sorted}
          count={shownCount}
          filter={filter}
          choices={{ player: choicesOf('player'), club: choicesOf('club'), day: choicesOf('day') }}
          filterNames={{
            player: t(FILTERS.player.label),
            club: t(FILTERS.club.label),
            day: t(FILTERS.day.label),
          }}
          columnNames={COLUMN_NAMES}
          onFilter={show}
          sort={sort}
          spinEstimated={spinEstimated}
          onSort={handleSort}
          onOpen={(shot) => setOpen(shot.timestamp)}
          onClear={() => show(ownShots)}
          isDefault={isDefault}
          uploading={cloudUploadState === 'running'}
          uploadMessage={cloudUploadMessage}
          onUpload={owner ? () => socketService.uploadCloud() : undefined}
          onExport={handleExport}
        />
        {sheet}
      </>
    );
  }

  if (picking !== null) {
    const choices = filterChoices(rows, filter, picking);
    const all = choices.reduce((sum, { count }) => sum + count, 0);
    const every = t(FILTERS[picking].every);
    return (
      <div className="panel shots-panel">
        {header}
        <div className="shots-panel__picker">
          <ClubTiles
            key={picking}
            tiles={[
              { id: null, name: every, label: `${every}, ${all}`, value: all },
              ...choices.map(({ id, count }) => ({
                id,
                name: choiceName(picking, id),
                label: `${picking === 'club' ? clubName(id) : choiceName(picking, id)}, ${count}`,
                value: count,
              })),
            ]}
            selected={filter[picking]}
            onSelect={(id) => show({ ...filter, [picking]: id })}
            ariaLabel={t(FILTERS[picking].label)}
            columns={FILTERS[picking].columns}
            maxRows={4}
          />
        </div>
      </div>
    );
  }

  return (
    <div className={`panel shots-panel${showPlayer ? ' shots-panel--players' : ''}`}>
      {header}
      {sorted.length === 0 ? (
        <div className="panel__body panel__body--empty">
          <span className="panel__empty-title">{t('shots.noMatch')}</span>
          <button type="button" className="page__button" onClick={() => show(EVERYTHING)}>
            {t('shots.showAll')}
          </button>
        </div>
      ) : (
        <div
          className="shots-panel__table"
          role="table"
          aria-label={t('shots.recordedAria')}
          aria-rowcount={sorted.length}
        >
          <Headings columns={columns} sort={sort} spinEstimated={spinEstimated} onSort={handleSort} />
          <div
            className="shots-panel__rows"
            style={{ '--rows': rowsThatFit } as CSSProperties}
            role="rowgroup"
            ref={listRef}
          >
            {pages.shown.map((row) => (
              <ShotTableRow
                key={row.shot.timestamp}
                row={row}
                showPlayer={showPlayer}
                spinEstimated={spinEstimated}
                onOpen={() => setOpen(row.shot.timestamp)}
              />
            ))}
          </div>
        </div>
      )}
      <div className="shots-panel__foot">
        <Pager pages={pages} />
        <p className="page__note" role="status">
          {cloudUploadMessage}
        </p>
        {owner ? (
          <button
            type="button"
            className="page__button"
            disabled={cloudUploadState === 'running'}
            onClick={() => socketService.uploadCloud()}
          >
            {cloudUploadState === 'running' ? t('shots.uploading') : t('shots.uploadCloud')}
          </button>
        ) : null}
        <button type="button" className="page__button" disabled={filtered.length === 0} onClick={handleExport}>
          {t('shots.exportCsv')}
        </button>
      </div>
      {sheet}
    </div>
  );
}
