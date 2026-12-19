/**
 * Display unit presets. `mphMeters` is the teaching-pro mix: speeds stay in
 * mph (the industry standard even in metric countries) while carry is shown
 * in meters.
 */
export type UnitSystem = 'imperial' | 'metric' | 'mphMeters';

type SpeedUnit = 'mph' | 'km/h';
type DistanceUnit = 'yds' | 'm';

const UNIT_SYSTEMS: Record<UnitSystem, { speed: SpeedUnit; distance: DistanceUnit }> = {
  imperial: { speed: 'mph', distance: 'yds' },
  metric: { speed: 'km/h', distance: 'm' },
  mphMeters: { speed: 'mph', distance: 'm' },
};

export const UNIT_SYSTEM_IDS = Object.keys(UNIT_SYSTEMS) as UnitSystem[];

const MPH_TO_KMH = 1.60934;
const YARDS_TO_METERS = 0.9144;
const FEET_TO_METERS = 0.3048;
const METERS_PER_INCH = 0.0254;

export function isUnitSystem(value: unknown): value is UnitSystem {
  return typeof value === 'string' && Object.hasOwn(UNIT_SYSTEMS, value);
}

/**
 * Lengths other than carry (apex height, putt roll, rig setup) follow the
 * preset's distance unit, so `mphMeters` shows them in metres like its carry.
 */
function usesMeters(unitSystem: UnitSystem): boolean {
  return getDistanceUnit(unitSystem) === 'm';
}

/** A rig setup measurement: feet and inches, or metres to the centimetre. */
export function formatRigDistance(meters: number, unitSystem: UnitSystem): string {
  if (usesMeters(unitSystem)) {
    return `${meters.toFixed(2)} m`;
  }
  const totalInches = Math.round(meters / METERS_PER_INCH);
  const feet = Math.floor(totalInches / 12);
  const inches = totalInches - feet * 12;
  return feet > 0 ? `${feet} ft ${inches} in` : `${inches} in`;
}

/** One press of a setup stepper: an inch, or a centimetre. */
export function rigDistanceStepMeters(unitSystem: UnitSystem): number {
  return usesMeters(unitSystem) ? 0.01 : METERS_PER_INCH;
}

export function convertSpeedFromMph(speedMph: number, unitSystem: UnitSystem): number {
  if (getSpeedUnit(unitSystem) === 'km/h') {
    return speedMph * MPH_TO_KMH;
  }

  return speedMph;
}

export function convertDistanceFromYards(distanceYards: number, unitSystem: UnitSystem): number {
  if (getDistanceUnit(unitSystem) === 'm') {
    return distanceYards * YARDS_TO_METERS;
  }

  return distanceYards;
}

export function convertHeightFromFeet(heightFeet: number, unitSystem: UnitSystem): number {
  if (usesMeters(unitSystem)) {
    return heightFeet * FEET_TO_METERS;
  }

  return heightFeet;
}

export function formatSpeed(speedMph: number, unitSystem: UnitSystem, digits = 1): string {
  return convertSpeedFromMph(speedMph, unitSystem).toFixed(digits);
}

export function formatDistance(distanceYards: number, unitSystem: UnitSystem, digits = 0): string {
  return convertDistanceFromYards(distanceYards, unitSystem).toFixed(digits);
}

/** Putt roll: whole feet, or meters to a tenth since a meter is over three feet. */
export function formatRollDistance(distanceFeet: number, unitSystem: UnitSystem): string {
  return usesMeters(unitSystem) ? (distanceFeet * FEET_TO_METERS).toFixed(1) : distanceFeet.toFixed(0);
}

export function getRollDistanceUnit(unitSystem: UnitSystem): 'ft' | 'm' {
  return usesMeters(unitSystem) ? 'm' : 'ft';
}

export function getSpeedUnit(unitSystem: UnitSystem): SpeedUnit {
  return UNIT_SYSTEMS[unitSystem].speed;
}

export function getDistanceUnit(unitSystem: UnitSystem): DistanceUnit {
  return UNIT_SYSTEMS[unitSystem].distance;
}

export function getHeightUnit(unitSystem: UnitSystem): 'ft' | 'm' {
  return usesMeters(unitSystem) ? 'm' : 'ft';
}

export function getUnitsLabel(unitSystem: UnitSystem): string {
  return `${getSpeedUnit(unitSystem)} / ${getDistanceUnit(unitSystem)}`;
}

export function formatCarryRange(carryRange: [number, number], unitSystem: UnitSystem): string {
  const min = formatDistance(carryRange[0], unitSystem, 0);
  const max = formatDistance(carryRange[1], unitSystem, 0);
  return `${min}-${max} ${getDistanceUnit(unitSystem)}`;
}
