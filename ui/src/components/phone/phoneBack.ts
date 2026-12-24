import { createContext } from 'react';

/** What the arrow before a page's name does on a phone; null on a page with a tab of its own, and on the monitor. */
export const PhoneBack = createContext<(() => void) | null>(null);
