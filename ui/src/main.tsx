import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import './index.css';
import App from './App.tsx';
import './components/phone/phone.css';
import { applyTheme, readStoredTheme } from './theme/theme';
import { useLocaleStore } from './stores/useLocaleStore';
import { markPhone } from './utils/phone';
import { watchForPairing } from './services/myPhone';

applyTheme(readStoredTheme());
markPhone();
watchForPairing();
useLocaleStore.getState();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
