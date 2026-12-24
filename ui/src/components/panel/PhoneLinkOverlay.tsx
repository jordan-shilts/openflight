import { useEffect, useState } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { fetchPhoneLink } from '../../services/phoneLink';
import { choosePhoneLink, wifiQrText, type PhoneLink, type PhoneLinkChoice } from '../../utils/phoneLink';
import { isMonitorsOwnScreen } from '../../utils/ownScreen';
import { QrCode } from '../ui/QrCode';
import { EmptyState } from './EmptyState';
import { MyPhone } from './MyPhone';
import { PanelAction } from './PanelAction';
import './PhoneLinkOverlay.css';

/** Still asking, an address to show, or (null) nothing a phone could reach. */
export type PhoneLinkLookup = 'loading' | PhoneLinkChoice | null;

interface PhoneLinkOverlayProps {
  onClose: () => void;
}

/** "Open on your phone": asks the server for its LAN address each time it opens. */
export function PhoneLinkOverlay({ onClose }: PhoneLinkOverlayProps) {
  const [attempt, setAttempt] = useState(0);
  const [answer, setAnswer] = useState<{ attempt: number; link: PhoneLink | null } | null>(null);

  useEffect(() => {
    let stale = false;
    void fetchPhoneLink().then((link) => {
      if (!stale) setAnswer({ attempt, link });
    });
    return () => {
      stale = true;
    };
  }, [attempt]);

  const lookup: PhoneLinkLookup = answer?.attempt === attempt ? choosePhoneLink(answer.link) : 'loading';

  return <PhoneLinkView lookup={lookup} onRetry={() => setAttempt((current) => current + 1)} onClose={onClose} />;
}

interface PhoneLinkViewProps extends PhoneLinkOverlayProps {
  /** Pairing the owner's phone is done at the monitor itself. */
  ownScreen?: boolean;
  lookup: PhoneLinkLookup;
  onRetry: () => void;
}

/** The QR code for the kiosk's address, the address as text, and three steps; or two codes on the Pi's own Wi-Fi. */
export function PhoneLinkView({ lookup, onRetry, onClose, ownScreen = isMonitorsOwnScreen() }: PhoneLinkViewProps) {
  const { t } = useI18n();
  const [pairing, setPairing] = useState(false);
  const title = t('menu.openOnPhone');
  const canPair = ownScreen && lookup !== 'loading' && lookup !== null;

  let body;
  if (canPair && pairing) {
    body = <MyPhone url={lookup.primary.url} />;
  } else if (lookup === 'loading') {
    body = <p className="phone-link__status">{t('phone.loading')}</p>;
  } else if (lookup === null) {
    body = (
      <EmptyState icon="phone" title={t('phone.unavailable')} detail={t('phone.unavailableDetail')}>
        <PanelAction onClick={onRetry}>{t('phone.retry')}</PanelAction>
      </EmptyState>
    );
  } else if (lookup.wifi) {
    // No home Wi-Fi: the phone joins the monitor's own first, then opens the page.
    const { primary, wifi } = lookup;
    body = (
      <ol className="phone-link__codes">
        <li>
          <p className="phone-link__step">{t('phone.joinWifi')}</p>
          <QrCode value={wifiQrText(wifi)} label={t('phone.wifiQrLabel', { ssid: wifi.ssid })} />
          <p className="phone-link__url">{wifi.ssid}</p>
        </li>
        <li>
          <p className="phone-link__step">{t('phone.openPage')}</p>
          <QrCode value={primary.url} label={t('phone.qrLabel', { url: primary.url })} />
          <p className="phone-link__url">{primary.url}</p>
        </li>
      </ol>
    );
  } else {
    const { primary, alternates } = lookup;
    body = (
      <>
        <QrCode value={primary.url} label={t('phone.qrLabel', { url: primary.url })} />
        <div className="phone-link__guide">
          <ol className="phone-link__steps">
            <li>{t('phone.stepWifi')}</li>
            <li>{t('phone.stepScan')}</li>
            <li>{t('phone.stepInstall')}</li>
          </ol>
          <p className="phone-link__url">{primary.url}</p>
          {alternates.length > 0 ? (
            <p className="phone-link__alternates">
              {t('phone.alternates')}
              {alternates.map((alternate) => (
                <span key={alternate.url}>{alternate.url}</span>
              ))}
            </p>
          ) : null}
          <p className="phone-link__note">{t('phone.note')}</p>
        </div>
      </>
    );
  }

  return (
    <div className="picker-overlay phone-link" role="dialog" aria-modal="true" aria-label={title}>
      <div className="picker-overlay__header">
        <span className="picker-overlay__title">{title}</span>
        {canPair ? (
          <PanelAction variant="secondary" onClick={() => setPairing((current) => !current)}>
            {t(pairing ? 'myPhone.friends' : 'myPhone.make')}
          </PanelAction>
        ) : null}
        <button
          type="button"
          className="picker-overlay__close"
          onClick={onClose}
          aria-label={t('picker.close', { title })}
        >
          ✕
        </button>
      </div>
      <div className="phone-link__body">{body}</div>
    </div>
  );
}
