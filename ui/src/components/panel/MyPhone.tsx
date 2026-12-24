import { useI18n } from '../../i18n/useI18n';
import { pairingUrl } from '../../services/myPhone';
import { QrCode } from '../ui/QrCode';
import { PanelAction } from './PanelAction';
import type { MyPhones } from './useMyPhones';

/** The owner's code, or what stands in its place. */
export function MyPhoneCode({ url, pairing, onRetry }: { url: string } & Pick<MyPhones, 'pairing' | 'onRetry'>) {
  const { t } = useI18n();
  if (pairing === 'loading') return <div className="phone-link__no-code" />;
  if (pairing === null) {
    return (
      <div className="phone-link__no-code" role="status">
        <span>{t('myPhone.noCode')}</span>
        <PanelAction onClick={onRetry}>{t('phone.retry')}</PanelAction>
      </div>
    );
  }
  const link = pairingUrl(url, pairing.code);
  return (
    <>
      <QrCode value={link} label={t('myPhone.qrLabel')} />
      <p className="phone-link__link">{link}</p>
    </>
  );
}

/** How many phones are the owner's, and the way to undo that. */
export function MyPhoneCount({ pairing, forgetFailed, onForget }: Omit<MyPhones, 'onRetry'>) {
  const { t } = useI18n();
  if (pairing === 'loading' || pairing === null || (pairing.count === 0 && !forgetFailed)) return null;
  return (
    <div className="phone-link__mine">
      <span role={forgetFailed ? 'alert' : undefined}>
        {forgetFailed ? t('myPhone.forgetFailed') : t('myPhone.count', { count: pairing.count })}
      </span>
      <PanelAction variant="secondary" onClick={onForget}>
        {t('myPhone.forget')}
      </PanelAction>
    </div>
  );
}
