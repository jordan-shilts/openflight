import { useEffect, useState, type ReactNode } from 'react';
import { useI18n } from '../../i18n/useI18n';
import { fetchPhoneLink } from '../../services/phoneLink';
import { useAccessStore } from '../../stores/useAccessStore';
import { choosePhoneLink, wifiQrText, type PhoneLink, type PhoneLinkChoice } from '../../utils/phoneLink';
import { isMonitorsOwnScreen } from '../../utils/ownScreen';
import { QrCode } from '../ui/QrCode';
import { EmptyState } from './EmptyState';
import { MyPhoneCode, MyPhoneCount } from './MyPhone';
import { PanelAction } from './PanelAction';
import { useMyPhones } from './useMyPhones';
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

/** The window itself; `action` stands beside the way out. */
function PhoneLinkDialog({
  action,
  onClose,
  children,
}: PhoneLinkOverlayProps & { action?: ReactNode; children: ReactNode }) {
  const { t } = useI18n();
  const title = t('menu.openOnPhone');
  return (
    <div className="picker-overlay phone-link" role="dialog" aria-modal="true" aria-label={title}>
      <div className="picker-overlay__header">
        <span className="picker-overlay__title">{title}</span>
        {action}
        <button
          type="button"
          className="picker-overlay__close"
          onClick={onClose}
          aria-label={t('picker.close', { title })}
        >
          ✕
        </button>
      </div>
      <div className="phone-link__body">{children}</div>
    </div>
  );
}

/** On the monitor: a code for the owner's phone beside one for a friend's, and first its own Wi-Fi's if it has one. */
function MonitorsCodes({ choice, onClose }: { choice: PhoneLinkChoice } & PhoneLinkOverlayProps) {
  const { t } = useI18n();
  const mine = useMyPhones();
  const site = useAccessStore((state) => state.site);
  const { primary, alternates, wifi } = choice;
  const step = wifi ? '2. ' : '';
  return (
    <PhoneLinkDialog onClose={onClose} action={<MyPhoneCount {...mine} />}>
      <ol className={`phone-link__codes phone-link__codes--${wifi ? 'three' : 'two'}`}>
        {wifi ? <JoinWifi wifi={wifi} /> : null}
        <li>
          <p className="phone-link__step">{`${step}${t('myPhone.yours')}`}</p>
          <p className="phone-link__what">{t(site ? 'myPhone.anywhere' : 'myPhone.everything')}</p>
          <MyPhoneCode url={primary.url} pairing={mine.pairing} onRetry={mine.onRetry} />
        </li>
        <li>
          <p className="phone-link__step">{`${step}${t('myPhone.friends')}`}</p>
          <p className="phone-link__what">{t('myPhone.friendsCan')}</p>
          <QrCode value={primary.url} label={t('phone.qrLabel', { url: primary.url })} />
          <p className="phone-link__link">
            {(wifi ? [primary] : [primary, ...alternates.slice(0, 1)]).map(({ url }) => url).join(' · ')}
          </p>
        </li>
      </ol>
      {wifi ? null : <p className="phone-link__what">{t('phone.stepWifi')}</p>}
    </PhoneLinkDialog>
  );
}

function JoinWifi({ wifi }: { wifi: NonNullable<PhoneLinkChoice['wifi']> }) {
  const { t } = useI18n();
  return (
    <li>
      <p className="phone-link__step">{t('phone.joinWifi')}</p>
      <p className="phone-link__what">{wifi.ssid}</p>
      <QrCode value={wifiQrText(wifi)} label={t('phone.wifiQrLabel', { ssid: wifi.ssid })} />
    </li>
  );
}

/** The codes to scan at the monitor; on a phone or laptop, the address to pass on and three steps. */
export function PhoneLinkView({ lookup, onRetry, onClose, ownScreen = isMonitorsOwnScreen() }: PhoneLinkViewProps) {
  const { t } = useI18n();
  if (ownScreen && lookup !== 'loading' && lookup !== null) return <MonitorsCodes choice={lookup} onClose={onClose} />;

  let body;
  if (lookup === 'loading') {
    body = <p className="phone-link__status">{t('phone.loading')}</p>;
  } else if (lookup === null) {
    body = (
      <EmptyState icon="phone" title={t('phone.unavailable')} detail={t('phone.unavailableDetail')}>
        <PanelAction onClick={onRetry}>{t('phone.retry')}</PanelAction>
      </EmptyState>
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

  return <PhoneLinkDialog onClose={onClose}>{body}</PhoneLinkDialog>;
}
