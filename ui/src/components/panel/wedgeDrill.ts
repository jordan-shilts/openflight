import type { Shot } from '../../types/shot';
import { getClubLabel, getClubName } from '../../data/clubs';
import { t } from '../../i18n';
import { usePracticeStore } from '../../stores/usePracticeStore';
import { useUnitPreferenceStore } from '../../stores/useUnitPreferenceStore';
import { againText, runDrill, whenFinal } from './practiceDrill';
import { readLanding, type BallProblem } from './practiceShot';
import { distanceText, problemText, squareName, SWING_LABELS } from './practiceText';
import { FILL_BALLS, removalsForShot, squareBalls, squareSummary, type Square } from './wedgeChart';

/** A shot deleted from the session leaves the wedge chart too. */
export async function forgetDeletedShot(profileId: string, shotTimestamp: string): Promise<void> {
  await usePracticeStore.getState().load(profileId);
  const { records, profileId: loaded, add } = usePracticeStore.getState();
  if (loaded !== profileId) return;
  for (const removal of removalsForShot(records, shotTimestamp)) {
    await add(profileId, 'wedge_reset', { ...removal });
  }
}

interface WedgeDrillOptions {
  profileId: string;
  square: Square;
  /** Stopped or finished: back to the chart. */
  onEnd: () => void;
}

type Verdict = 'reading' | 'counted' | 'other_club' | 'square_full' | BallProblem;

/**
 * Hits balls for one square: until it is filled, or three more when it already
 * was. Each ball is saved as it lands, so stopping loses nothing.
 */
export function startWedgeDrill({ profileId, square, onEnd }: WedgeDrillOptions): void {
  const chartRecords = () => {
    const { records, profileId: loaded } = usePracticeStore.getState();
    return loaded === profileId ? records : [];
  };
  const wasFilled = squareBalls(chartRecords(), square).length >= FILL_BALLS;
  const verdicts = new Map<string, Verdict>();
  /** Why the latest ball has to be hit again. */
  let problem: BallProblem | 'other_club' | null = null;

  // Read back from the chart, so a ball taken out again has to be hit again.
  const ballsDone = () => {
    const balls = squareBalls(chartRecords(), square);
    return wasFilled ? balls.filter((ball) => verdicts.has(ball.shotTimestamp ?? '')).length : balls.length;
  };

  const save = (shot: Shot, carry: number | null) =>
    void usePracticeStore.getState().add(profileId, 'wedge_ball', {
      club: square.club,
      swing: square.swing,
      carry_yards: carry,
      ball_speed_mph: shot.ball_speed_mph,
      shot_number: shot.shot_number ?? null,
      shot_timestamp: shot.timestamp,
    });
  /**
   * A part swing that does not count for the square must still not pass for a
   * full one in the bag. Saved without a carry, it is known there and left out here.
   */
  const setAside = (shot: Shot) => {
    if (square.swing !== 'full') save(shot, null);
  };

  const judge = (shot: Shot): void => {
    const landing = readLanding(shot);
    if (ballsDone() >= FILL_BALLS) {
      const partSwing = square.swing !== 'full' && shot.club === square.club;
      if (partSwing && (typeof landing !== 'string' || landing === 'not_read')) {
        verdicts.set(shot.timestamp, 'square_full');
        setAside(shot);
      } else {
        verdicts.delete(shot.timestamp);
      }
      return;
    }
    if (typeof landing === 'string') {
      problem = landing;
      verdicts.set(shot.timestamp, landing);
      if (landing === 'not_read' && shot.club === square.club) setAside(shot);
    } else if (shot.club !== square.club) {
      problem = 'other_club';
      verdicts.set(shot.timestamp, 'other_club');
    } else {
      problem = null;
      verdicts.set(shot.timestamp, 'counted');
      save(shot, landing.carry);
    }
  };

  const sentence = (shot: Shot): string | null => {
    const verdict = verdicts.get(shot.timestamp);
    switch (verdict) {
      case undefined:
        return null;
      case 'reading':
        return t('practice.reading');
      case 'other_club':
        return t('wedge.otherClub', { club: getClubName(shot.club), square: squareName(square) });
      case 'square_full':
        return t('wedge.squareFull', { square: squareName(square) });
      case 'counted': {
        const { median } = squareSummary(chartRecords(), square);
        const { unitSystem } = useUnitPreferenceStore.getState();
        // Null once this ball, the only one, was taken out again.
        return median === null
          ? null
          : t('wedge.counted', { square: squareName(square), carry: distanceText(median, unitSystem) });
      }
      default:
        return problemText(verdict);
    }
  };

  // The club set huge, as a target is: both say what to hit, read from the ball.
  const toHit = () => ({ number: getClubLabel(square.club), headline: t(SWING_LABELS[square.swing]), large: true });

  const drill = runDrill(profileId, (waitingFor) => {
    const done = ballsDone();
    const finished = done >= FILL_BALLS;
    return {
      kind: 'wedge',
      finished,
      describe: () => {
        if (waitingFor !== null) {
          return {
            caption: t('practice.waiting', { name: waitingFor }),
            ...toHit(),
            action: t('practice.stop'),
          };
        }
        if (finished) {
          return { caption: squareName(square), headline: t('wedge.saved'), action: t('wedge.openChart') };
        }
        return {
          caption: againText(problem, done + 1) ?? t('practice.ballOf', { ball: done + 1, total: FILL_BALLS }),
          ...toHit(),
          action: t('practice.stop'),
        };
      },
      sentence,
      onShot: (shot) => {
        verdicts.set(shot.timestamp, 'reading');
        whenFinal(shot.timestamp, (final) => {
          if (!drill.isRunning()) return;
          judge(final);
          drill.refresh();
        });
      },
      onAction: () => {
        drill.stop();
        onEnd();
      },
    };
  });
}
