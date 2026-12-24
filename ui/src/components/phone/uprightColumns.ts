import { NUMBER_COLUMNS, type NumberColumn, type ShotColumn } from '../panel/shotTable';

/** What fits beside the club on an upright phone. */
const UPRIGHT_COLUMNS: readonly NumberColumn[] = ['ball_speed', 'launch_v', 'spin', 'carry'];
/** Gives its place to a number that is sorted by but has no column. */
const LEAST_COLUMN = 'spin';

/** The columns of the Shots list on an upright phone, always with the one it is sorted by. */
export function uprightColumns(sort: ShotColumn): NumberColumn[] {
  const wanted = NUMBER_COLUMNS.find((column) => column === sort);
  return UPRIGHT_COLUMNS.map((column) =>
    wanted && column === LEAST_COLUMN && !UPRIGHT_COLUMNS.includes(wanted) ? wanted : column
  );
}
