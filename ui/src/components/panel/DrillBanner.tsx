import type { Drill } from '../../stores/useDrillStore';

/** Where a running drill stands, with the button that stops or finishes it. */
export function DrillBanner({ drill }: { drill: Drill }) {
  const status = drill.describe();
  return (
    <div className={status.choices ? 'drill-banner drill-banner--choices' : 'drill-banner'}>
      <span className="drill-banner__text">
        <small>{status.caption}</small>
        <strong>{status.headline}</strong>
      </span>
      {status.choices?.map((choice) => (
        <button
          key={choice.label}
          type="button"
          className={choice.quiet ? undefined : 'drill-banner__choice'}
          onClick={choice.onPress}
        >
          {choice.label}
        </button>
      ))}
      <button type="button" onClick={drill.onAction}>
        {status.action}
      </button>
    </div>
  );
}
