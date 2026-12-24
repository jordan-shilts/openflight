import type { ReactNode } from 'react';
import type { Shot } from '../../types/shot';
import { useI18n } from '../../i18n/useI18n';
import { carryProvenance, isLoose } from './provenance';
import './FlightCard.css';

/** How steeply the ball landed and how long it hung, under its flight; nothing for a shot without one. */
export function FlightCard({ shot, children }: { shot: Shot; children?: ReactNode }) {
  const { t } = useI18n();
  const { trajectory } = shot;
  const provenance = carryProvenance(shot);
  if (!trajectory || trajectory.points.length < 2 || provenance === 'unsure') return null;

  const word = isLoose(provenance) ? ` ${t(`shot.${provenance}`)}` : '';
  return (
    <div className="flight-card">
      <dl>
        <div>
          <dt>{t('flight.landingAngle')}</dt>
          <dd>{`${trajectory.landing_angle_deg.toFixed(1)}°${word}`}</dd>
        </div>
        <div>
          <dt>{t('flight.hangTime')}</dt>
          <dd>{`${trajectory.flight_time_s.toFixed(1)} s${word}`}</dd>
        </div>
      </dl>
      {children}
    </div>
  );
}
