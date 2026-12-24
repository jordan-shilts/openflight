import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../index.css';
import { useLocaleStore } from '../stores/useLocaleStore';
import { applyTheme, readStoredTheme } from '../theme/theme';
import { markPhone } from '../utils/phone';
import { SiteApp } from './SiteApp';
import '../components/phone/phone.css';
import { codeInAddress, takeKeyFromAddress } from './siteData';
import { useSiteStore } from './useSiteStore';

applyTheme(readStoredTheme());
markPhone();
useLocaleStore.getState();

const { start, signIn, scan, refresh } = useSiteStore.getState();
void start({ key: takeKeyFromAddress(), ...codeInAddress() });

// A link opened again in a tab that is already here only changes the hash.
window.addEventListener('hashchange', () => {
  const key = takeKeyFromAddress();
  if (key) void signIn(key);
  const opening = codeInAddress();
  if (opening) void scan(opening);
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
