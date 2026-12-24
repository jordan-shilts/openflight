import type { ReactNode } from 'react';
import { PanelIcon, type PanelIconName } from './icons';
import './EmptyState.css';

interface EmptyStateProps {
  icon: PanelIconName;
  title: string;
  /** Why there is nothing, or what brings it. */
  detail?: string;
  /** The one thing to press. */
  children?: ReactNode;
}

/** A screen with nothing to show yet: its sign, what is missing and what to do. */
export function EmptyState({ icon, title, detail, children }: EmptyStateProps) {
  return (
    <div className="empty-state" role="status">
      <span className="empty-state__sign">
        <PanelIcon name={icon} />
      </span>
      <h2 className="empty-state__title">{title}</h2>
      {detail ? <p className="empty-state__detail">{detail}</p> : null}
      {children}
    </div>
  );
}
