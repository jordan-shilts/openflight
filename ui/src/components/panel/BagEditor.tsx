import { useState } from 'react';
import { BAG_CLUB_IDS, getClubLabel, getClubName } from '../../data/clubs';
import { useI18n } from '../../i18n/useI18n';
import { PanelAction } from './PanelAction';
import { Sheet } from './Sheet';

const EVERY_CLUB = [...BAG_CLUB_IDS, 'putter'];

interface BagEditorProps {
  playerName: string;
  /** The clubs that start switched on. */
  clubs: readonly string[];
  onSave: (clubs: string[]) => void;
  onClose: () => void;
}

/** Every club as a switch; the ones left on are this player's bag. */
export function BagEditor({ playerName, clubs, onSave, onClose }: BagEditorProps) {
  const { t } = useI18n();
  const [carried, setCarried] = useState(() => new Set(clubs));

  const toggle = (id: string) =>
    setCarried((before) => {
      const after = new Set(before);
      if (!after.delete(id)) after.add(id);
      return after;
    });

  return (
    <Sheet title={t('bag.whose', { name: playerName })} onClose={onClose}>
      <div className="bag-editor">
        {EVERY_CLUB.map((id) => (
          <button
            key={id}
            type="button"
            className="page__button"
            aria-pressed={carried.has(id)}
            aria-label={getClubName(id)}
            onClick={() => toggle(id)}
          >
            {getClubLabel(id)}
          </button>
        ))}
      </div>
      <div className="session-sheet__actions">
        <PanelAction
          disabled={carried.size === 0}
          onClick={() => {
            onSave(EVERY_CLUB.filter((id) => carried.has(id)));
            onClose();
          }}
        >
          {t('bag.save')}
        </PanelAction>
        <PanelAction variant="secondary" onClick={onClose}>
          {t('shutdown.cancel')}
        </PanelAction>
      </div>
    </Sheet>
  );
}
