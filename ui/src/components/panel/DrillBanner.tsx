import type { Drill, DrillChoice } from '../../stores/useDrillStore';
import { AnswerSign } from './AnswerSign';

/** Where a running drill stands, with the button that stops or finishes it. */
export function DrillBanner({ drill }: { drill: Drill }) {
  const status = drill.describe();
  const className = [
    'drill-banner',
    status.choices && 'drill-banner--choices',
    status.large && 'drill-banner--large',
    status.settling && 'drill-banner--settling',
  ]
    .filter(Boolean)
    .join(' ');
  // Not `disabled`: that would drop the keyboard focus. The drill ignores the press.
  const button = ({ label, sign, onPress }: DrillChoice, buttonClass?: string) => (
    <button
      key={label}
      type="button"
      className={buttonClass}
      aria-disabled={status.settling || undefined}
      onClick={onPress}
    >
      {sign ? <AnswerSign sign={sign} /> : null}
      {label}
    </button>
  );
  return (
    <div className={className}>
      <span className="drill-banner__text">
        <small>{status.caption}</small>
        <strong>
          {status.number ? <span className="drill-banner__number">{status.number}</span> : null}
          {status.number ? ' ' : null}
          <span>{status.headline}</span>
        </strong>
      </span>
      {status.choices?.map((choice) => button(choice, choice.quiet ? undefined : 'drill-banner__choice'))}
      {status.confirm ? button(status.confirm) : null}
      {button({ label: status.action, onPress: drill.onAction }, 'drill-banner__action')}
    </div>
  );
}
