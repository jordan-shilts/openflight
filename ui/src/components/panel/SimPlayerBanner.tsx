import { useI18n } from '../../i18n/useI18n';
import { useProfileStore } from '../../stores/useProfileStore';
import type { SimPlayerHint } from '../../types/profile';
import { simTargetLabel } from '../../utils/simTarget';
import './SimPlayerBanner.css';

interface SimPlayerBannerViewProps {
  hint: SimPlayerHint | null;
  /** Who the next shot is saved under. */
  profileName: string;
  /** Add the game's player as a profile; only offered for a real name. */
  onAdd?: (name: string) => void;
}

/**
 * Says when the game named a player the monitor did not follow, and who the
 * shots go to instead. GSPro's range names its player "Practice"; that and other
 * stand-ins keep the last real player. A real name nobody has can be added here
 * with one tap; the monitor never adds it by itself.
 */
export function SimPlayerBannerView({ hint, profileName, onAdd }: SimPlayerBannerViewProps) {
  const { t } = useI18n();
  // The game's player was added or picked meanwhile: nothing left to say.
  if (!hint || !profileName || hint.name.toLowerCase() === profileName.toLowerCase()) return null;
  const game = simTargetLabel(hint.target);
  const sim = hint.name || t('simPlayer.noName');
  const canAdd = hint.reason === 'unknown' && Boolean(hint.name) && onAdd;
  return (
    <div className="sim-player" role="status">
      <span className="sim-player__text">
        {t(hint.reason === 'unknown' ? 'simPlayer.unknown' : 'simPlayer.standIn', { game, sim, name: profileName })}
      </span>
      {canAdd ? (
        <button
          type="button"
          className="page__button page__button--primary sim-player__add"
          aria-label={t('simPlayer.addLabel', { sim: hint.name })}
          onClick={() => onAdd(hint.name)}
        >
          {t('simPlayer.add')}
        </button>
      ) : null}
    </div>
  );
}

export function SimPlayerBanner({ profileName, onAdd }: Omit<SimPlayerBannerViewProps, 'hint'>) {
  const hint = useProfileStore((state) => state.simPlayerHint);
  return <SimPlayerBannerView hint={hint} profileName={profileName} onAdd={onAdd} />;
}
