import { useCallback, useEffect, useRef, useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import {
  fetchPairingCode,
  fetchPhoneCount,
  forgetAllPhones,
  pairingUrl,
  type PairingCode,
} from '../../services/myPhone';
import { QrCode } from '../ui/QrCode';
import { EmptyState } from './EmptyState';
import { PanelAction } from './PanelAction';

/** How soon a phone that was just paired shows in the count. */
const COUNT_EVERY_MS = 3000;

/** The single-use code that makes a phone the owner's. Kept fresh while it is on screen. */
export function MyPhone({ url }: { url: string }) {
  const [pairing, setPairing] = useState<PairingCode | 'loading' | null>('loading');
  const [forgetFailed, setForgetFailed] = useState(false);

  // Only the latest code asked for is shown: it made the ones before it useless.
  const latest = useRef(0);
  const load = useCallback(() => {
    latest.current += 1;
    const mine = latest.current;
    void fetchPairingCode().then((answer) => {
      if (mine === latest.current) setPairing(answer);
    });
  }, []);
  useEffect(load, [load]);

  useEffect(() => {
    if (pairing === 'loading' || pairing === null) return;
    // A code is spent once a phone took it, and ends by itself after a while.
    const renew = setTimeout(load, pairing.expires_in_s * 1000);
    const watch = setInterval(() => {
      void fetchPhoneCount().then((count) => {
        if (count !== null && count !== pairing.count) load();
      });
    }, COUNT_EVERY_MS);
    return () => {
      clearTimeout(renew);
      clearInterval(watch);
    };
  }, [pairing, load]);

  return (
    <MyPhoneView
      url={url}
      pairing={pairing}
      forgetFailed={forgetFailed}
      onRetry={load}
      onForget={() =>
        void forgetAllPhones().then((forgotten) => {
          setForgetFailed(!forgotten);
          load();
        })
      }
    />
  );
}

interface MyPhoneViewProps {
  url: string;
  pairing: PairingCode | 'loading' | null;
  forgetFailed?: boolean;
  onRetry: () => void;
  onForget: () => void;
}

export function MyPhoneView({ url, pairing, forgetFailed = false, onRetry, onForget }: MyPhoneViewProps) {
  const { t } = useI18n();
  if (pairing === 'loading') return <p className="phone-link__status">{t('phone.loading')}</p>;
  if (pairing === null) {
    return (
      <EmptyState icon="phone" title={t('myPhone.noCode')} detail={t('myPhone.noCodeDetail')}>
        <PanelAction onClick={onRetry}>{t('phone.retry')}</PanelAction>
      </EmptyState>
    );
  }
  const link = pairingUrl(url, pairing.code);
  return (
    <>
      <QrCode value={link} label={t('myPhone.qrLabel')} />
      <div className="phone-link__guide">
        <ol className="phone-link__steps">
          <li>{t('phone.stepWifi')}</li>
          <li>{t('myPhone.stepScan')}</li>
          <li>{t('phone.stepInstall')}</li>
        </ol>
        <p className="phone-link__link">{link}</p>
        <p className="phone-link__note">{t('myPhone.note')}</p>
        <div className="phone-link__mine">
          <span>{t('myPhone.count', { count: pairing.count })}</span>
          {pairing.count > 0 || forgetFailed ? (
            <PanelAction variant="secondary" onClick={onForget}>
              {t('myPhone.forget')}
            </PanelAction>
          ) : null}
        </div>
        {forgetFailed ? (
          <p className="phone-link__note" role="alert">
            {t('myPhone.forgetFailed')}
          </p>
        ) : null}
      </div>
    </>
  );
}
