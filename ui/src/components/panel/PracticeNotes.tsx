import { useI18n } from '../../i18n/useI18n';

/** What keeps the numbers on a practice page from being the whole story. */
export function PracticeNotes({ waiting, loadFailed }: { waiting: number; loadFailed: boolean }) {
  const { t } = useI18n();
  if (waiting === 0 && !loadFailed) return null;
  return (
    <p className="page__note practice__alert" role="status">
      {[
        loadFailed ? t('practice.loadFailed') : null,
        waiting > 0
          ? t(waiting === 1 ? 'practice.waitingToSaveOne' : 'practice.waitingToSave', { count: waiting })
          : null,
      ]
        .filter((note) => note !== null)
        .join(' ')}
    </p>
  );
}
