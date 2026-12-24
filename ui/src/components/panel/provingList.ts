import { ALL_CLUBS } from '../../data/clubs';
import rawList from '../../data/provingRun.json';
import { LOCALES, type LocaleId } from '../../i18n';

const EXPECTATIONS = ['shot', 'nothing', 'check'] as const;

/** Only English is required; a language without a text shows the English one. */
export type LocalText = { en: string } & Partial<Record<LocaleId, string>>;

export interface ProvingStep {
  id: string;
  count: number;
  /**
   * `nothing`: a practice swing, which the monitor must ignore.
   * `check`: no swing at all, such as a reload; answered without waiting for a shot.
   */
  expect: (typeof EXPECTATIONS)[number];
  /** A club id from data/clubs.ts. Leave it out where more than one club will do. */
  club?: string;
  /** What to hit or do, e.g. "Driver off a low tee". */
  do: LocalText;
  /** What has to be right on screen afterwards. */
  check: LocalText;
  /** A warning shown with the step, e.g. that a fix it relies on is not installed yet. */
  note?: LocalText;
}

export interface ProvingList {
  /** Change it with every edit of the list: a new version starts a new run. */
  version: string;
  title: LocalText;
  steps: ProvingStep[];
}

/** Edit data/provingRun.json to change the list; provingList.test.ts says what is wrong with it. */
export const provingList = rawList as ProvingList;

export function localText(text: LocalText, locale: LocaleId): string {
  return text[locale]?.trim() || text.en;
}

/** Longer lines do not fit the row over the range on the small kiosk. */
export const MAX_LINE_CHARS = 42;
const MAX_STEP_BALLS = 50;

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

function textProblems(name: string, value: unknown): string[] {
  if (!isObject(value) || typeof value.en !== 'string' || !value.en.trim()) {
    return [`${name} needs an English text, like { "en": "Full 7-iron" }.`];
  }
  const locales: string[] = LOCALES.map((locale) => locale.id);
  return Object.entries(value).flatMap(([locale, text]) => {
    if (!locales.includes(locale)) {
      return [`${name} has a text for "${locale}"; the languages are ${locales.join(', ')}.`];
    }
    if (typeof text !== 'string') {
      return [`${name}.${locale} must be text.`];
    }
    return text.length > MAX_LINE_CHARS
      ? [`${name}.${locale} is ${text.length} characters; ${MAX_LINE_CHARS} fit on the screen.`]
      : [];
  });
}

function stepProblems(step: unknown, index: number): string[] {
  if (!isObject(step)) {
    return [`Step ${index + 1} must be an object.`];
  }
  const hasId = typeof step.id === 'string' && step.id.trim() !== '';
  const name = hasId ? `Step "${step.id}"` : `Step ${index + 1}`;
  const problems: string[] = [];
  if (!hasId) {
    problems.push(`${name} needs an id, like "soft-chip".`);
  }
  if (!Number.isInteger(step.count) || Number(step.count) < 1 || Number(step.count) > MAX_STEP_BALLS) {
    problems.push(`${name} needs a count from 1 to ${MAX_STEP_BALLS}, not ${JSON.stringify(step.count)}.`);
  }
  if (!EXPECTATIONS.some((expectation) => expectation === step.expect)) {
    problems.push(`${name} must expect "shot", "nothing" or "check", not ${JSON.stringify(step.expect)}.`);
  }
  if (step.club !== undefined && !ALL_CLUBS.some((club) => club.id === step.club)) {
    problems.push(
      `${name} has the unknown club ${JSON.stringify(step.club)}. Use one of: ${ALL_CLUBS.map((club) => club.id).join(', ')}.`
    );
  }
  return [
    ...problems,
    ...textProblems(`${name}: do`, step.do),
    ...textProblems(`${name}: check`, step.check),
    ...(step.note === undefined ? [] : textProblems(`${name}: note`, step.note)),
  ];
}

/** Everything wrong with a shot list, in words that say how to fix it. */
export function listProblems(list: unknown): string[] {
  if (!isObject(list)) {
    return ['The list must be an object with version, title and steps.'];
  }
  const problems = textProblems('title', list.title);
  if (typeof list.version !== 'string' || !list.version.trim()) {
    problems.push('The list needs a version, like "2026-12-23".');
  }
  if (!Array.isArray(list.steps) || list.steps.length === 0) {
    return [...problems, 'The list needs at least one step.'];
  }
  const ids = list.steps.map((step) => (isObject(step) ? step.id : undefined));
  const repeated = new Set(ids.filter((id, index) => id !== undefined && ids.indexOf(id) !== index));
  return [
    ...problems,
    ...list.steps.flatMap(stepProblems),
    ...[...repeated].map((id) => `Two steps have the id "${id}"; each needs its own.`),
  ];
}
