import { promisify } from 'node:util';
import { gunzip, gzip } from 'node:zlib';

const unzip = promisify(gunzip);
const zip = promisify(gzip);

/** Vercel refuses a body over 4.5 MB before it gets here; this says so in our own words. */
export const MAX_UPLOAD_BYTES = 4_000_000;
/** What it may unpack to, so a small file cannot fill the memory. */
export const MAX_UNPACKED_BYTES = 40_000_000;
const MAX_PLAYERS = 50;

export class BadUpload extends Error {
  constructor(message, status = 400) {
    super(message);
    this.status = status;
  }
}

const isObject = (value) => typeof value === 'object' && value !== null && !Array.isArray(value);
const isText = (value, longest) => typeof value === 'string' && value.length > 0 && value.length <= longest;
const isNumberOrNothing = (value) => value === undefined || value === null || typeof value === 'number';
const isTextOrNothing = (value) => value === undefined || value === null || typeof value === 'string';

const SHOT_NUMBERS = [
  'shot_number',
  'ball_speed_mph',
  'club_speed_mph',
  'launch_v_deg',
  'launch_h_deg',
  'smash_factor',
  'spin_rpm',
  'spin_axis_deg',
  'club_path_deg',
  'attack_angle_deg',
  'carry_yards',
];
const SHOT_TEXTS = ['shot_at', 'club', 'profile_id', 'profile_name', 'source', 'launch_source'];

function checkShot(shot) {
  return (
    isObject(shot) &&
    isText(shot.id, 200) &&
    SHOT_NUMBERS.every((key) => isNumberOrNothing(shot[key])) &&
    SHOT_TEXTS.every((key) => isTextOrNothing(shot[key]))
  );
}

const checkPlayer = (player) => isObject(player) && isText(player.id, 200) && isText(player.name, 200);

const checkRecord = (record) =>
  isObject(record) && isText(record.id, 200) && isText(record.kind, 50) && isObject(record.data);

function refuseUnless(right, message) {
  if (!right) throw new BadUpload(message);
}

/** The upload as the app reads it: known parts only, each of the right shape. Never changes a number. */
export function checkUpload(body) {
  refuseUnless(isObject(body) && body.version === 1, 'expected a version 1 object');
  const { shots, profiles, practice = {}, active_profile_id: active = '' } = body;
  refuseUnless(Array.isArray(shots) && shots.every(checkShot), 'a shot has the wrong shape');
  refuseUnless(
    Array.isArray(profiles) && profiles.length <= MAX_PLAYERS && profiles.every(checkPlayer),
    'a player has the wrong shape'
  );
  refuseUnless(typeof active === 'string', 'active_profile_id has the wrong shape');
  refuseUnless(
    isObject(practice) &&
      Object.values(practice).every((records) => Array.isArray(records) && records.every(checkRecord)),
    'a practice record has the wrong shape'
  );
  return { version: 1, shots, profiles, active_profile_id: active, practice };
}

/** The gzipped upload, checked and stamped with when it came, gzipped again to keep. */
export async function packUpload(bytes, now = new Date()) {
  if (bytes.length > MAX_UPLOAD_BYTES) throw new BadUpload('too large', 413);
  let body;
  try {
    body = JSON.parse((await unzip(bytes, { maxOutputLength: MAX_UNPACKED_BYTES })).toString('utf8'));
  } catch (error) {
    if (error.code === 'ERR_BUFFER_TOO_LARGE') throw new BadUpload('too large', 413);
    throw new BadUpload('expected gzipped JSON');
  }
  const checked = checkUpload(body);
  const packed = await zip(JSON.stringify({ ...checked, updated_at: now.toISOString() }));
  return { packed, shots: checked.shots.length };
}
