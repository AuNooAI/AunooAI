import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { rootOptions } from '../shell/ErrorBoundary';
import '@aunoo/ui/styles.css';
import '../shell/phoneWrap.css';
import { Settings } from './Settings';

createRoot(document.getElementById('root')!, rootOptions).render(
  <StrictMode>
    <Settings />
  </StrictMode>,
);
