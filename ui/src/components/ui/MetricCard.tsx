import type { SpinQuality } from '../../types/shot';
import { t } from '../../i18n';
import './MetricCard.css';

export interface MetricCardProps {
  value: string | number;
  unit?: string;
  label: string;
  subtext?: string;
  variant?: 'default' | 'emphasis';
  size?: 'standard' | 'hero';
  /**
   * Instrument-panel layouts (design doc 6a / 7a) lead with the label and put
   * the number underneath; the original card leads with the number.
   */
  labelPosition?: 'below' | 'above';
  /** Not measured closely enough to trust: hollow digits and this word. */
  loose?: 'estimated' | 'unsure' | 'notAimed';
  /** Why the value is missing or loose, in a few words. */
  reason?: string;
  confidence?: SpinQuality | null;
  /** Override confidence copy while preserving its dot level. */
  confidenceLabel?: string;
  /** Renders the card as a button. Used by 6a's tap-a-tile-to-promote-it grid. */
  onClick?: () => void;
  /** Marks an interactive card as the currently promoted one (`aria-pressed`). */
  selected?: boolean;
  className?: string;
}

export function MetricCard({
  value,
  unit,
  label,
  subtext,
  variant = 'default',
  size = 'standard',
  labelPosition = 'below',
  confidence,
  confidenceLabel,
  onClick,
  selected,
  loose,
  reason,
  className,
}: MetricCardProps) {
  const classes = ['metric-card', `metric-card--${variant}`, `metric-card--label-${labelPosition}`];
  if (size === 'hero') {
    classes.push('metric-card--hero');
  }
  if (onClick) {
    classes.push('metric-card--interactive');
  }
  if (selected) {
    classes.push('metric-card--selected');
  }
  if (className) {
    classes.push(className);
  }

  // Dots would vouch for a value that no sensor read; a word of its own ("experimental") does not.
  const showConfidence = confidence && !(loose && !confidenceLabel);
  const word = loose && t(`shot.${loose}`);
  const notes = [reason ? null : word, subtext].filter(Boolean).join(', ');
  const label_ = <span className="metric-card__label">{label}</span>;
  const meta = (
    <>
      {notes ? <span className="metric-card__subtext metric-card__confidence-label">{notes}</span> : null}
      {reason ? (
        <span className="metric-card__reason">{[word, reason].filter(Boolean).join(': ')}</span>
      ) : null}
      {showConfidence ? (
        <div className={`metric-card__confidence metric-card__confidence--${confidence}`}>
          {confidence !== 'experimental' ? (
            <span className="metric-card__confidence-dots">
              <span className="dot filled" />
              <span className={`dot ${confidence === 'medium' || confidence === 'high' ? 'filled' : ''}`} />
              <span className={`dot ${confidence === 'high' ? 'filled' : ''}`} />
            </span>
          ) : null}
          <span className="metric-card__confidence-label">{confidenceLabel ?? t(`confidence.${confidence}`)}</span>
        </div>
      ) : null}
    </>
  );
  const body = (
    <>
      {labelPosition === 'above' ? label_ : null}
      <div className="metric-card__value-row">
        <span className={loose ? 'metric-card__value metric-card__value--outlined' : 'metric-card__value'}>
          {value}
        </span>
        {unit ? <span className="metric-card__unit">{unit}</span> : null}
      </div>
      {labelPosition === 'below' ? label_ : null}
      {labelPosition === 'above' ? <div className="metric-card__meta">{meta}</div> : meta}
    </>
  );

  if (onClick) {
    return (
      <button type="button" className={classes.join(' ')} aria-pressed={selected ?? false} onClick={onClick}>
        {body}
      </button>
    );
  }

  return <div className={classes.join(' ')}>{body}</div>;
}
