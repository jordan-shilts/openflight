import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../index.css';
import { useLocaleStore } from '../stores/useLocaleStore';
import { applyTheme, readStoredTheme } from '../theme/theme';
import { SiteApp } from './SiteApp';
import { takeKeyFromAddress } from './siteData';
import { useSiteStore } from './useSiteStore';

applyTheme(readStoredTheme());
useLocaleStore.getState();

const { start, signIn, refresh } = useSiteStore.getState();
void start(takeKeyFromAddress());

// The sign-in link opened again in a tab that is already here only changes the hash.
window.addEventListener('hashchange', () => {
  const key = takeKeyFromAddress();
  if (key) void signIn(key);
});
window.addEventListener('online', () => void refresh());
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') void refresh();
});

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('/sw.js').catch(() => {
    // Without it the site only needs a signal to open.
  });
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <SiteApp />
  </StrictMode>
);
