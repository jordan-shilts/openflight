import { useI18n } from '../../i18n/useI18n';

interface PracticeNotesProps {
  waiting: number;
  refused: number;
  loadFailed: boolean;
}

/** What keeps the numbers on a practice page from being the whole story. */
export function PracticeNotes({ waiting, refused, loadFailed }: PracticeNotesProps) {
  const { t } = useI18n();
  if (waiting === 0 && refused === 0 && !loadFailed) return null;
  return (
    <p className="page__note practice__alert" role="status">
      {[
        loadFailed ? t('practice.loadFailed') : null,
        refused > 0 ? t('practice.refused', { count: refused }) : null,
        waiting > 0
          ? t(waiting === 1 ? 'practice.waitingToSaveOne' : 'practice.waitingToSave', { count: waiting })
          : null,
      ]
        .filter((note) => note !== null)
        .join(' ')}
    </p>
  );
}
