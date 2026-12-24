import { useI18n } from '../../i18n/useI18n';

/** From above: monitor, ball and target on one line. */
export function StraightPicture({ set }: { set: boolean }) {
  const { t } = useI18n();
  return (
    <svg className="setup-drawing" viewBox="0 0 470 236" aria-hidden="true">
      <rect className="setup-drawing__ground" x="-600" y="46" width="1700" height="130" />
      <path
        className={`setup-drawing__line setup-drawing__line--grass${set ? ' setup-drawing__line--set' : ''}`}
        d="M82 111H384"
      />
      <rect className="setup-drawing__monitor" x="38" y="76" width="44" height="70" rx="8" />
      <circle className="setup-drawing__lens" cx="72" cy="111" r="6" />
      <circle className="setup-drawing__ball" cx="180" cy="111" r="11" />
      <circle className="straight-picture__target" cx="412" cy="111" r="28" />
      <circle className="straight-picture__target" cx="412" cy="111" r="14" />
      <circle className="straight-picture__bull" cx="412" cy="111" r="4" />
      <text x="60" y="204">
        {t('setup.monitor')}
      </text>
      <text x="180" y="204">
        {t('shots.colBall')}
      </text>
      <text x="412" y="204">
        {t('setup.target')}
      </text>
    </svg>
  );
}
