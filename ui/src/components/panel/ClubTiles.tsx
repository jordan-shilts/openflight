import type { CSSProperties, ReactNode } from 'react';
import { Pager } from './Pager';
import { usePages } from './usePages';

export interface ClubTile {
  /** Null for the tile that stands for every club. */
  id: string | null;
  name: string;
  /** The whole tile in words. */
  label: string;
  value: ReactNode;
  note?: string;
  /** How many balls, on a line of its own under the name and value. */
  count?: string;
  /** Drawn along the bottom edge. */
  bar?: ReactNode;
}

interface ClubTilesProps {
  tiles: ClubTile[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  ariaLabel: string;
  columns: number;
  /** Rows of a full page; fewer clubs get taller tiles, down to three rows. */
  maxRows: number;
}

const MIN_ROWS = 3;

/** Every club as a tile of the same size, in pages when a bag has more than fit. */
export function ClubTiles({ tiles, selected, onSelect, ariaLabel, columns, maxRows }: ClubTilesProps) {
  const paged = tiles.length > columns * maxRows;
  const rows = paged ? maxRows - 1 : Math.max(MIN_ROWS, Math.ceil(tiles.length / columns));
  const pages = usePages(tiles, columns * rows);
  return (
    <div
      className="club-tiles"
      style={{ '--club-columns': columns, '--club-rows': paged ? maxRows : rows } as CSSProperties}
      role="group"
      aria-label={ariaLabel}
    >
      {pages.shown.map(({ id, name, label, value, note, count, bar }) => (
        <button
          key={id ?? 'all'}
          type="button"
          className={`club-tile${count ? ' club-tile--counted' : ''}`}
          aria-pressed={id === selected}
          aria-label={label}
          onClick={() => onSelect(id)}
        >
          <span className="club-tile__name">{name}</span>
          <span className="club-tile__value">
            <span className="page__number">{value}</span>
            {note && !count ? <small>{note}</small> : null}
          </span>
          {count ? (
            <span className="club-tile__count">
              <small>{count}</small>
              {note ? <small>{note}</small> : null}
            </span>
          ) : null}
          {bar}
        </button>
      ))}
      {paged ? <Pager pages={pages} /> : null}
    </div>
  );
}
