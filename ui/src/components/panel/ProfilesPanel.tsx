import { useMemo } from 'react';
import { MAX_PROFILES, type Profile } from '../../types/profile';
import type { Shot } from '../../types/shot';
import { filterShotsByProfile, getUniqueClubs, isSwingSpeedShot } from '../../types/shot';
import { useI18n } from '../../i18n/useI18n';
import { useUnitPreference } from '../../state/useUnitPreference';
import { formatSpeed, getSpeedUnit } from '../../utils/units';
import { useOwner } from '../../stores/useAccessStore';
import { usePhone } from '../../utils/phone';
import { Pager } from './Pager';
import { PanelHeader } from './PanelHeader';
import { metricProvenance } from './provenance';
import { usePages } from './usePages';

interface ProfilesPanelProps {
  profiles: Profile[];
  activeProfileId: string;
  shots: Shot[];
  /** False until the server's first roster snapshot arrives. */
  loaded: boolean;
  onSelectProfile: (profileId: string) => void;
  onRenameProfile: (profile: Profile) => void;
  onRemoveProfile: (profileId: string) => void;
  onAddProfile: () => void;
}

/** Room for one more tile, which adds a player. */
const PLAYERS_PER_PAGE = 5;

/** Best speed that was really read; an unsure or estimated one is no record. */
function topSpeed(shots: Shot[]): number | null {
  const speeds = shots
    .filter((shot) => !isSwingSpeedShot(shot) && metricProvenance('ball_speed', shot) === 'measured')
    .map((shot) => shot.ball_speed_mph);
  return speeds.length > 0 ? Math.max(...speeds) : null;
}

/** One fact in words with its number set large, wherever the language puts it. */
function Fact({ text }: { text: string }) {
  return (
    <span className="profiles-panel__fact">
      {text.split(/(\d+)/).map((part, index) =>
        index % 2 === 1 ? (
          <strong className="page__number" key={index}>
            {part}
          </strong>
        ) : (
          part
        )
      )}
    </span>
  );
}

export function ProfilesPanel({
  profiles,
  activeProfileId,
  shots,
  loaded,
  onSelectProfile,
  onRenameProfile,
  onRemoveProfile,
  onAddProfile,
}: ProfilesPanelProps) {
  const { t } = useI18n();
  const phone = usePhone();
  const owner = useOwner();
  const pages = usePages(profiles, phone ? MAX_PROFILES : PLAYERS_PER_PAGE);
  // Active profiles cannot be removed, nor can an inactive one that still
  // has session rows — the server refuses both, which would otherwise
  // orphan shots under an id that can never be selected again.
  const canRemove = profiles.length > 1;
  const { unitSystem } = useUnitPreference();
  const players = useMemo(
    () =>
      new Map(
        profiles.map(({ id }) => {
          const own = filterShotsByProfile(shots, id);
          return [id, { count: own.length, clubs: getUniqueClubs(own).length, top: topSpeed(own) }];
        })
      ),
    [profiles, shots]
  );
  const canAdd = loaded && profiles.length < MAX_PROFILES;
  const tiles = pages.shown.length + (canAdd ? 1 : 0);

  return (
    <div className="panel">
      <PanelHeader title={t('nav.profiles')} />
      <div
        className={`panel__body profiles-panel__grid profiles-panel__grid--of-${tiles}`}
        role="region"
        aria-label={t('profiles.rosterAria')}
        aria-busy={!loaded}
      >
        {!loaded ? (
          <div className="profiles-panel__skeleton" aria-hidden="true" />
        ) : (
          pages.shown.map((profile) => {
            const selected = profile.id === activeProfileId;
            const { count, clubs, top } = players.get(profile.id) ?? { count: 0, clubs: 0, top: null };

            return (
              <div
                className={`profiles-panel__card-wrap${selected ? ' profiles-panel__card-wrap--selected' : ''}`}
                key={profile.id}
              >
                <button
                  type="button"
                  className="profiles-panel__card"
                  aria-pressed={selected}
                  onClick={() => onSelectProfile(profile.id)}
                >
                  <span className="profiles-panel__name">{profile.name}</span>
                  <span className="profiles-panel__facts">
                    <Fact text={t(count === 1 ? 'profiles.shot' : 'profiles.shots', { count })} />
                    {clubs > 0 ? (
                      <Fact text={t(clubs === 1 ? 'profiles.club' : 'profiles.clubs', { count: clubs })} />
                    ) : null}
                    {top !== null ? (
                      <Fact
                        text={t('profiles.topSpeed', {
                          speed: formatSpeed(top, unitSystem, 0),
                          unit: getSpeedUnit(unitSystem),
                        })}
                      />
                    ) : null}
                  </span>
                </button>
                {owner ? (
                  <div className="profiles-panel__actions">
                    <button
                      type="button"
                      className="profiles-panel__rename"
                      aria-label={t('menu.renameProfileNamed', { name: profile.name })}
                      onClick={() => onRenameProfile(profile)}
                    >
                      {t('profiles.rename')}
                    </button>
                    {canRemove && !selected && count === 0 ? (
                      <button
                        type="button"
                        className="profiles-panel__remove"
                        aria-label={t('menu.removeProfile', { name: profile.name })}
                        onClick={() => onRemoveProfile(profile.id)}
                      >
                        {t('profiles.remove')}
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            );
          })
        )}
        {canAdd ? (
          <button type="button" className="profiles-panel__add" onClick={onAddProfile}>
            <span aria-hidden="true">+</span>
            {t('menu.addProfile')}
          </button>
        ) : null}
      </div>
      {pages.count > 1 ? <Pager pages={pages} /> : null}
    </div>
  );
}
