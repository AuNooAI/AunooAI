import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { rootOptions } from '../shell/ErrorBoundary';
import '@aunoo/ui/styles.css';
import '../shell/phoneWrap.css';
import { OperationsHQ } from './OperationsHQ';

createRoot(document.getElementById('root')!, rootOptions).render(
  <StrictMode>
    <OperationsHQ />
  </StrictMode>,
);
