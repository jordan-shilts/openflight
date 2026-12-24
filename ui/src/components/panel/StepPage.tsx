import type { ReactNode } from 'react';
import { InfoButton } from './InfoButton';
import type { SquareTone } from './squareLevel';

interface StepPageProps {
  id: string;
  name: string;
  picture: ReactNode;
  /** The one big thing to read. */
  tone?: SquareTone | 'plain';
  text: string;
  detail?: string | null;
  info: ReactNode;
  /** Something just went wrong: said in place of the detail. */
  error?: string | null;
  children?: ReactNode;
  foot: ReactNode;
}

/** One step of Setup: a big picture, a big word, a line, the step's control and the way on. */
export function StepPage({
  id,
  name,
  picture,
  tone = 'plain',
  text,
  detail,
  info,
  error,
  children,
  foot,
}: StepPageProps) {
  return (
    <section className={`setup-step setup-step--${id}`} aria-label={name}>
      <div className="setup-step__picture">{picture}</div>
      <div className="setup-step__side">
        <div className="setup-step__head">
          <span className={`setup-step__text tone--${tone}`} role="status" aria-live="polite">
            {text}
          </span>
          <InfoButton title={name}>{info}</InfoButton>
        </div>
        {error ? (
          <p className="setup-step__detail setup-step__detail--error" role="alert">
            {error}
          </p>
        ) : detail ? (
          <p className="setup-step__detail">{detail}</p>
        ) : null}
        <div className="setup-step__controls">{children}</div>
        <div className="setup-step__foot">{foot}</div>
      </div>
    </section>
  );
}
