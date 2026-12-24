import { useMemo, useState, type ReactNode } from 'react';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile } from '../../types/shot';
import { getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import type { MessageKey } from '../../i18n';
import { ClubSpeeds } from './ClubSpeeds';
import { PanelAction } from './PanelAction';
import { PanelHeader } from './PanelHeader';
import { EmptyState } from './EmptyState';
import { InfoButton } from './InfoButton';
import { attackAngleText, NO_VALUE, sidedAngle } from './liveMetrics';
import { buildClubDelivery, type DeliveryAngle, type DeliverySource } from './clubDelivery';
import { whyMissing } from './whyMissing';

/** Path, face and attack are a few degrees; draw them larger so they read. */
export const DIAGRAM_SCALE = 3;
const MAX_DRAWN_DEG = 35;
const ANGLE_COUNT = 6;

interface ClubPanelProps {
  shots: Shot[];
  profileId: string;
  profileName: string;
  clubLabel: string;
  /** Pinned header control, e.g. Change club. */
  headerAction?: ReactNode;
  /** Open on the club angles; for tests, which cannot tap. */
  initialAngles?: boolean;
}

interface Reading {
  id: string;
  label: string;
  value: string;
  unit?: string;
  /** Where the number comes from; a missing one says why instead. */
  source: DeliverySource | null;
  note: string | null;
}

const SOURCE_KEYS: Record<DeliverySource, MessageKey> = {
  measured: 'club.measured',
  experimental: 'confidence.experimental',
  calculated: 'shot.calculated',
};

/** No side and no direction to it: how far the face leans back. */
function plainAngle(value: number | null): Pick<Reading, 'value' | 'unit'> {
  return value === null ? { value: NO_VALUE } : { value: value.toFixed(1), unit: '°' };
}

function drawn(deg: number | null, scale = DIAGRAM_SCALE): number | null {
  if (deg === null) return null;
  return Math.max(-MAX_DRAWN_DEG, Math.min(MAX_DRAWN_DEG, deg * scale));
}

const rad = (deg: number) => (deg * Math.PI) / 180;
const pt = (x: number, y: number) => `${x.toFixed(1)},${y.toFixed(1)}`;

function ArrowMarker({ id, className }: { id: string; className: string }) {
  return (
    <marker id={id} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto">
      <path d="M0,0 L10,5 L0,10 z" className={className} />
    </marker>
  );
}

/** Looking down, target up the page: path through the ball, face square to its aim. */
function TopDiagram({ path, face }: { path: number | null; face: number | null }) {
  const ball = { x: 100, y: 30, r: 9 };
  const contact = { x: ball.x, y: ball.y + ball.r + 2 };
  const pathDeg = drawn(path);
  const faceDeg = drawn(face);
  return (
    <svg viewBox="0 0 200 120" className="club-panel__svg">
      <defs>
        <ArrowMarker id="club-top-path-arrow" className="club-panel__fill-path" />
        <ArrowMarker id="club-top-face-arrow" className="club-panel__fill-face" />
      </defs>
      <line x1="100" y1="4" x2="100" y2="116" className="club-panel__guide" />
      {pathDeg !== null ? (
        <line
          x1={contact.x - Math.sin(rad(pathDeg)) * 78}
          y1={contact.y + Math.cos(rad(pathDeg)) * 78}
          x2={contact.x - Math.sin(rad(pathDeg)) * 6}
          y2={contact.y + Math.cos(rad(pathDeg)) * 6}
          className="club-panel__path"
          markerEnd="url(#club-top-path-arrow)"
        />
      ) : null}
      {faceDeg !== null ? (
        <g transform={`rotate(${faceDeg.toFixed(1)} ${contact.x} ${contact.y + 4})`}>
          <line
            x1={contact.x}
            y1={contact.y + 4}
            x2={contact.x}
            y2={contact.y - 34}
            className="club-panel__aim"
            markerEnd="url(#club-top-face-arrow)"
          />
          <line
            x1={contact.x - 24}
            y1={contact.y + 4}
            x2={contact.x + 24}
            y2={contact.y + 4}
            className="club-panel__face"
          />
        </g>
      ) : null}
      <circle cx={ball.x} cy={ball.y} r={ball.r} className="club-panel__ball" />
    </svg>
  );
}

/** From the side, target to the right: attack into the ball, face leaning back by its loft. */
function SideDiagram({ attack, loft }: { attack: number | null; loft: number | null }) {
  const ground = 104;
  const ball = { x: 132, y: ground - 9, r: 9 };
  const contact = { x: ball.x - ball.r - 2, y: ball.y };
  const attackDeg = drawn(attack);
  const loftDeg = loft === null ? null : Math.max(0, Math.min(60, loft));
  return (
    <svg viewBox="0 0 200 120" className="club-panel__svg">
      <defs>
        <ArrowMarker id="club-side-attack-arrow" className="club-panel__fill-path" />
        <ArrowMarker id="club-side-loft-arrow" className="club-panel__fill-face" />
      </defs>
      <line x1="6" y1={ground} x2="194" y2={ground} className="club-panel__ground" />
      {attackDeg !== null ? (
        <line
          x1={contact.x - Math.cos(rad(attackDeg)) * 82}
          y1={contact.y + Math.sin(rad(attackDeg)) * 82}
          x2={contact.x - Math.cos(rad(attackDeg)) * 6}
          y2={contact.y + Math.sin(rad(attackDeg)) * 6}
          className="club-panel__path"
          markerEnd="url(#club-side-attack-arrow)"
        />
      ) : null}
      {loftDeg !== null ? (
        <g>
          <line
            x1={contact.x}
            y1={contact.y}
            x2={contact.x + Math.cos(rad(loftDeg)) * 44}
            y2={contact.y - Math.sin(rad(loftDeg)) * 44}
            className="club-panel__aim"
            markerEnd="url(#club-side-loft-arrow)"
          />
          <polyline
            points={`${pt(contact.x + Math.sin(rad(loftDeg)) * 8, contact.y + Math.cos(rad(loftDeg)) * 8)} ${pt(
              contact.x - Math.sin(rad(loftDeg)) * 34,
              contact.y - Math.cos(rad(loftDeg)) * 34
            )}`}
            className="club-panel__face"
          />
        </g>
      ) : null}
      <circle cx={ball.x} cy={ball.y} r={ball.r} className="club-panel__ball" />
    </svg>
  );
}

function ClubCard({
  id,
  title,
  diagram,
  readings,
}: {
  id: string;
  title: string;
  diagram: ReactNode;
  readings: Reading[];
}) {
  return (
    <section className={`club-panel__card club-panel__card--${id}`} aria-label={title}>
      <div className="club-panel__diagram" aria-hidden="true">
        {diagram}
      </div>
      <h3 className="club-panel__card-title">{title}</h3>
      <div className="club-panel__readings">
        {readings.map((reading) => (
          <div key={reading.id} className="club-panel__reading" data-reading={reading.id}>
            <span className="club-panel__reading-label">{reading.label}</span>
            <span className="club-panel__reading-value">
              {reading.value}
              {reading.unit ? <span className="club-panel__reading-unit">{reading.unit}</span> : null}
            </span>
            {reading.note ? (
              <span className={`club-panel__reading-note club-panel__reading-note--${reading.source ?? 'missing'}`}>
                {reading.note}
              </span>
            ) : null}
          </div>
        ))}
      </div>
    </section>
  );
}

/** What the page's "i" says: how the numbers are made, and why angles are missing. */
export function ClubNotes({ share, missing }: { share: number; missing: Reading[] }) {
  const { t } = useI18n();
  const byReason = new Map<string, string[]>();
  for (const { label, note } of missing) {
    byReason.set(note ?? '', [...(byReason.get(note ?? '') ?? []), label]);
  }
  return (
    <>
      {[...byReason].map(([why, names]) => (
        <p key={why}>{t('club.missingAngles', { names: names.join(', '), why })}</p>
      ))}
      {missing.length < ANGLE_COUNT ? (
        <>
          <p>{t('club.legend', { share: Math.round(share * 100) })}</p>
          <p>{t('club.scale', { scale: DIAGRAM_SCALE })}</p>
        </>
      ) : null}
      <p>{t('club.impactNote')}</p>
    </>
  );
}

/**
 * The latest strike: how fast the club and the ball went and what the one made
 * of the other. A shot with club angles gets a button to them: a top view (face,
 * path, face to path) and a side view (attack, dynamic loft, spin loft). Every
 * angle carries its source, so measured, experimental and calculated values are
 * never confused; without any, the page's "i" says why.
 */
export function ClubPanel({
  shots,
  profileId,
  profileName,
  clubLabel,
  headerAction,
  initialAngles = false,
}: ClubPanelProps) {
  const { t } = useI18n();
  const [wantsAngles, setWantsAngles] = useState(initialAngles);
  const profileShots = useMemo(() => filterShotsByProfile(shots, profileId), [shots, profileId]);
  const shot = profileShots[profileShots.length - 1] ?? null;
  const delivery = useMemo(() => (shot ? buildClubDelivery(shot) : null), [shot]);

  if (!shot || !delivery) {
    return (
      <div className="panel">
        <PanelHeader title={t('nav.club')} subtitle={profileName} club={clubLabel} actions={headerAction} />
        <EmptyState icon="club" title={t('club.empty')} detail={t('club.emptyDetail')} />
      </div>
    );
  }

  const angle = (
    id: string,
    label: string,
    { value, source, needs, note }: DeliveryAngle,
    /** What to ask why about, unless the angle names the number it lacked. */
    asked: string,
    words: (value: number | null) => Pick<Reading, 'value' | 'unit'>
  ): Reading => ({
    id,
    label,
    ...words(value),
    source: value === null ? null : source,
    note:
      value === null ? whyMissing(needs ?? asked, shot) : [t(SOURCE_KEYS[source]), note].filter(Boolean).join(' · '),
  });
  const top = [
    angle('face_angle', t('club.faceAngle'), delivery.faceAngle, 'launch_h', sidedAngle),
    angle('club_path', t('metric.clubPath'), delivery.clubPath, 'club_path', sidedAngle),
    angle('face_to_path', t('club.faceToPath'), delivery.faceToPath, 'launch_h', sidedAngle),
  ];
  const side = [
    angle('attack_angle', t('club.attackAngle'), delivery.attackAngle, 'club_aoa', attackAngleText),
    angle('dynamic_loft', t('club.dynamicLoft'), delivery.dynamicLoft, 'launch_v', plainAngle),
    angle('spin_loft', t('club.spinLoft'), delivery.spinLoft, 'launch_v', plainAngle),
  ];
  const missing = [...top, ...side].filter(({ source }) => source === null);
  const hasAngles = missing.length < ANGLE_COUNT;
  const showAngles = hasAngles && wantsAngles;
  const shotNumber = shot.shot_number ?? profileShots.length;

  return (
    <div className="panel club-panel">
      <PanelHeader
        title={t('nav.club')}
        subtitle={profileName}
        club={t('club.shot', { number: shotNumber, club: getClubName(delivery.clubId) })}
        actions={
          <>
            <InfoButton title={t('nav.club')}>
              <ClubNotes share={delivery.faceShare} missing={missing} />
            </InfoButton>
            {hasAngles ? (
              <PanelAction variant="secondary" onClick={() => setWantsAngles(!showAngles)}>
                {t(showAngles ? 'club.speeds' : 'club.angles')}
              </PanelAction>
            ) : null}
            {headerAction}
          </>
        }
      />
      {showAngles ? (
        <div className="panel__body club-panel__body club-panel__body--angles">
          <ClubCard
            id="top"
            title={t('club.top')}
            diagram={<TopDiagram path={delivery.clubPath.value} face={delivery.faceAngle.value} />}
            readings={top}
          />
          <ClubCard
            id="side"
            title={t('club.side')}
            diagram={<SideDiagram attack={delivery.attackAngle.value} loft={delivery.dynamicLoft.value} />}
            readings={side}
          />
        </div>
      ) : (
        <ClubSpeeds shot={shot} earlier={profileShots.slice(0, -1)} />
      )}
    </div>
  );
}
