import type { Drill } from '../../stores/useDrillStore';

/** Where a running drill stands, with the button that stops or finishes it. */
export function DrillBanner({ drill }: { drill: Drill }) {
  const status = drill.describe();
  return (
    <div className="drill-banner">
      <span className="drill-banner__text">
        <small>{status.caption}</small>
        <strong>{status.headline}</strong>
      </span>
      <button type="button" onClick={drill.onAction}>
        {status.action}
      </button>
    </div>
  );
}
