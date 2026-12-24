import type { PanelView } from './views';

const PATHS: Record<PanelView | 'phone' | 'power' | 'site', string> = {
  live: 'M12 21V4l7 3.2-7 3.3M7 21h10',
  practice: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8',
  bag: 'M7 9h10l-1.2 12H8.2zM9 9V4M12 9V3M15 9V5',
  session: 'M5 20V11M12 20V4M19 20v-6',
  more: 'M5 5h5v5H5zM14 5h5v5h-5zM5 14h5v5H5zM14 14h5v5h-5z',
  setup: 'M3 20h18M6 20l3-12h6l3 12M12 8V4',
  settings: 'M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5',
  profiles:
    'M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M2.5 20c0-4 3-6 6.5-6s6.5 2 6.5 6M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.5c2.3.8 3.5 2.7 3.5 5.5',
  shots: 'M4 6h16M4 12h16M4 18h16',
  stats: 'M4 20h16M6 16l4-5 4 3 5-8',
  club: 'M16 3L9 17M9 17c-3 0-5 1-5 3h7l2-2z',
  power: 'M12 3v9M18.4 6.6a9 9 0 1 1-12.8 0',
  phone: 'M8 3h8v18H8zM11 18h2',
  site: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18',
  trouble: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 8v5M12 16v.5',
  camera: 'M3 8h4l2-3h6l2 3h4v11H3zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7',
  debug: 'M4 14h3l3-8 4 13 3-7h3',
};

export type PanelIconName = keyof typeof PATHS;

/** One line weight for every screen's sign, on its tab and on its More tile. */
export function PanelIcon({ name }: { name: PanelIconName }) {
  return (
    <svg className="panel-icon" viewBox="0 0 24 24" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
