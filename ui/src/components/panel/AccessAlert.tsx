import { useI18n } from '../../i18n/useI18n';
import { useAccessStore, type AccessNotice } from '../../stores/useAccessStore';
import { AppAlert } from './AppAlert';

const KIND = { refused: 'warning', badCode: 'warning', noSite: 'warning', paired: 'done' } as const;

/** Says that only the owner can do what was asked, or how pairing this phone went. */
export function AccessAlert({ notice: given }: { notice?: AccessNotice }) {
  const { t } = useI18n();
  const stored = useAccessStore((state) => state.notice);
  const notify = useAccessStore((state) => state.notify);
  const notice = given ?? stored;
  return notice ? (
    <AppAlert
      kind={KIND[notice]}
      title={t(`access.${notice}`)}
      detail={t(`access.${notice}Detail`)}
      onDismiss={() => notify(null)}
    />
  ) : null;
}
