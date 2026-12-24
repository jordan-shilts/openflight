import { useCallback } from 'react';
import type { ClubTile } from '../panel/ClubTiles';

interface PhoneClubPillsProps {
  tiles: ClubTile[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  ariaLabel: string;
}

/** The clubs in one row that slides sideways, in place of the monitor's tiles. */
export function PhoneClubPills({ tiles, selected, onSelect, ariaLabel }: PhoneClubPillsProps) {
  // A page can open on a club that is out of sight at the end of the row.
  const bringIn = useCallback((row: HTMLDivElement | null) => {
    const picked = row?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (row && picked) row.scrollLeft = picked.offsetLeft - (row.clientWidth - picked.offsetWidth) / 2;
  }, []);
  return (
    <div ref={bringIn} className="phone-pills" role="group" aria-label={ariaLabel}>
      {tiles.map(({ id, name, label, value }) => (
        <button
          key={id ?? 'all'}
          type="button"
          className="phone-pill"
          aria-pressed={id === selected}
          aria-label={label}
          onClick={() => onSelect(id)}
        >
          {name} {value === null ? null : <small>{value}</small>}
        </button>
      ))}
    </div>
  );
}
