import { useMemo, type ReactNode } from 'react';
import type { Profile } from '../../types/profile';
import type { Shot } from '../../types/shot';
import { countShotsByProfile } from '../../types/shot';
import { useI18n } from '../../i18n/useI18n';
import { Pager } from './Pager';
import { PanelHeader } from './PanelHeader';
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
  /** Pinned header control, e.g. Add profile. */
  headerAction?: ReactNode;
}

const PLAYERS_PER_PAGE = 6;

export function ProfilesPanel({
  profiles,
  activeProfileId,
  shots,
  loaded,
  onSelectProfile,
  onRenameProfile,
  onRemoveProfile,
  headerAction,
}: ProfilesPanelProps) {
  const { t } = useI18n();
  const pages = usePages(profiles, PLAYERS_PER_PAGE);
  // Active profiles cannot be removed, nor can an inactive one that still
  // has session rows — the server refuses both, which would otherwise
  // orphan shots under an id that can never be selected again.
  const canRemove = profiles.length > 1;
  const activeProfile = profiles.find((profile) => profile.id === activeProfileId) ?? null;
  const shotCounts = useMemo(() => countShotsByProfile(shots), [shots]);

  return (
    <div className="panel">
      <PanelHeader title={t('nav.profiles')} subtitle={activeProfile?.name ?? ''} actions={headerAction} />
      <div
        className="panel__body profiles-panel__grid"
        role="region"
        aria-label={t('profiles.rosterAria')}
        aria-busy={!loaded}
      >
        {!loaded ? (
          <div className="profiles-panel__skeleton" aria-hidden="true" />
        ) : (
          pages.shown.map((profile) => {
            const selected = profile.id === activeProfileId;
            const count = shotCounts[profile.id] ?? 0;
            const shotLabel = t(count === 1 ? 'profiles.shot' : 'profiles.shots', { count });

            return (
              <div className="profiles-panel__card-wrap" key={profile.id}>
                <button
                  type="button"
                  className={`profiles-panel__card${selected ? ' profiles-panel__card--selected' : ''}`}
                  aria-pressed={selected}
                  onClick={() => onSelectProfile(profile.id)}
                >
                  <span className="profiles-panel__name">{profile.name}</span>
                  <span className="profiles-panel__count">{shotLabel}</span>
                </button>
                <div className="profiles-panel__actions">
                  <button
                    type="button"
                    className="profiles-panel__rename"
                    aria-label={t('menu.renameProfileNamed', { name: profile.name })}
                    onClick={() => onRenameProfile(profile)}
                  >
                    ✎
                  </button>
                  {canRemove && !selected && count === 0 ? (
                    <button
                      type="button"
                      className="profiles-panel__remove"
                      aria-label={t('menu.removeProfile', { name: profile.name })}
                      onClick={() => onRemoveProfile(profile.id)}
                    >
                      ✕
                    </button>
                  ) : null}
                </div>
              </div>
            );
          })
        )}
      </div>
      {pages.count > 1 ? <Pager pages={pages} /> : null}
    </div>
  );
}
