import type { ShotCell } from './shotTable';
import './ShotCellText.css';

/** A number with what is wrong with it below, or the reason it is missing in its place. */
export function ShotCellText({ text, note }: ShotCell) {
  if (text === null) return <span className="shot-cell__why">{note}</span>;
  return (
    <span className={note ? 'shot-cell shot-cell--doubt' : 'shot-cell'}>
      <span className="page__number">{text}</span>
      {note ? <small>{note}</small> : null}
    </span>
  );
}
