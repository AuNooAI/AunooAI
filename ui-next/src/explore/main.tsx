import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { rootOptions } from '../shell/ErrorBoundary';
import '@aunoo/ui/styles.css';
import '../shell/phoneWrap.css';
import { Explore } from './Explore';

createRoot(document.getElementById('root')!, rootOptions).render(
  <StrictMode>
    <Explore />
  </StrictMode>,
);
