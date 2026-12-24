import { getHtmlLang } from '../i18n';

const STEPS: ReadonlyArray<[Intl.RelativeTimeFormatUnit, number]> = [
  ['day', 86_400_000],
  ['hour', 3_600_000],
  ['minute', 60_000],
];

/** When, and how long ago: "Dec 24, 2026, 2:05 PM (3 hours ago)". */
export function updatedText(updatedAt: string, now: Date = new Date(), lang = getHtmlLang()): string {
  const at = new Date(updatedAt);
  const when = new Intl.DateTimeFormat(lang, { dateStyle: 'medium', timeStyle: 'short' }).format(at);
  // A phone's clock can be behind the website's; nothing was sent in the future.
  const age = Math.max(0, now.getTime() - at.getTime());
  const [unit, length] = STEPS.find(([, step]) => age >= step) ?? STEPS[2];
  const ago = new Intl.RelativeTimeFormat(lang, { numeric: 'auto' }).format(-Math.floor(age / length), unit);
  return `${when} (${ago})`;
}
