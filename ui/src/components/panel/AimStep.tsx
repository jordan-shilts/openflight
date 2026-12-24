import { useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { setBallLine, type CameraAimState } from '../../services/cameraAim';
import { useCameraPicture } from '../../services/cameraPicture';
import { AimPicture } from './AimPicture';
import { PanelIcon } from './icons';
import { squareDetail, squareLine, wantsNewLine } from './squareLevel';
import { StepPage } from './StepPage';
import type { StepChrome } from './SetupPanel';

interface AimStepProps extends StepChrome {
  aim: CameraAimState;
  onNewLine: () => void;
}

/** The step with the camera's picture kept live, for as long as it is open. */
export function LiveAimStep(props: AimStepProps) {
  const picture = useCameraPicture(props.aim.kind === 'report');
  return <AimStep {...props} picture={picture} />;
}

/**
 * Lining the monitor up by eye: the live camera picture with the line to meet,
 * and one big line for how it stands (green, amber, red), read from the mat.
 */
export function AimStep({ aim, onNewLine, picture = null, ...chrome }: AimStepProps & { picture?: string | null }) {
  const { t } = useI18n();
  const { tone, text } = squareLine(aim, t);
  const [asked, setAsked] = useState<boolean | null>(null);
  const ballLineOn = aim.kind === 'report' ? (asked ?? Boolean(aim.report.ball_line)) : null;
  const toggle = () => {
    const next = !ballLineOn;
    setAsked(next);
    void setBallLine(next).then((ok) => {
      if (!ok) setAsked(null);
    });
  };
  return (
    <StepPage
      {...chrome}
      id="aim"
      name={t('setup.aimStep')}
      picture={
        aim.kind === 'report' && picture !== null ? (
          <AimPicture src={picture} view={aim.report.view ?? null} tone={tone} />
        ) : (
          <div className="setup-step__no-picture">
            <PanelIcon name="camera" />
            {aim.kind === 'report' ? t('square.noCamera') : null}
          </div>
        )
      }
      tone={tone}
      text={text}
      detail={squareDetail(aim, t)}
      info={
        <>
          <p>{t('setup.infoAim')}</p>
          <p>{t('setup.infoBallLine')}</p>
        </>
      }
    >
      {wantsNewLine(aim) ? (
        <button type="button" className="page__button" onClick={onNewLine}>
          {t('square.setNewLine')}
        </button>
      ) : null}
      {ballLineOn !== null ? (
        <button type="button" className="switch-button" aria-pressed={ballLineOn} onClick={toggle}>
          <span>{t('square.ballLine')}</span>
          <span className="switch-button__state">{t(ballLineOn ? 'setup.on' : 'setup.off')}</span>
        </button>
      ) : null}
    </StepPage>
  );
}
