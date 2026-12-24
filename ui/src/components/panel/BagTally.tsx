import { useI18n } from '../../i18n/useI18n';
import { leftOutText, type Tally } from './bagTally';
import './BagTally.css';

/** Every shot this player hit, how many count, and a tap for why the rest do not. */
export function BagTally({ tally, others }: { tally: Tally; others: Array<{ name: string; count: number }> }) {
  const { t } = useI18n();
  const out = tally.hit - tally.counted;
  const line =
    out === 0 ? t('bag.tallyAll', { hit: tally.hit }) : t('bag.tally', { hit: tally.hit, counted: tally.counted, out });
  if (out === 0 && others.length === 0) {
    return <p className="page__note">{line}</p>;
  }
  return (
    <details className="bag-tally page__note">
      <summary>{line}</summary>
      {out > 0 ? <p>{t('bag.leftOut', { reasons: leftOutText(tally, t) })}</p> : null}
      {others.length > 0 ? (
        <p>
          {t('bag.otherPlayers', {
            players: others.map(({ name, count }) => `${name || t('bag.nobody')} ${count}`).join(', '),
          })}
        </p>
      ) : null}
    </details>
  );
}
