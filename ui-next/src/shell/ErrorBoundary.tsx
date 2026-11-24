import { Component, type ErrorInfo, type ReactNode } from 'react';
import type { RootOptions } from 'react-dom/client';
import { Banner, Button } from '@aunoo/ui';

/** Logs a React error with the component trail, so a report from a browser says where it broke. */
const report = (kind: string, error: unknown, info: { componentStack?: string | null }) =>
  console.error(`[aunoo] ${kind}:`, error, `\nComponent trail:${info.componentStack ?? ' (none)'}`);

/** Options for every page's createRoot: errors no boundary catches still log their component trail. */
export const rootOptions: RootOptions = {
  onUncaughtError: (error, info) => report('uncaught error', error, info),
  onCaughtError: (error, info) => report('error caught by a boundary', error, info),
};

/**
 * Keeps a crash in one part of the page from blanking the whole page: the part shows an error
 * with a reload button instead. `area` names the part in the message.
 */
export class ErrorBoundary extends Component<{ area: string; children?: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    // rootOptions.onCaughtError logs it, with the component trail
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Banner
        tone="error"
        icon="WarningCircle"
        title={`${this.props.area} stopped working`}
        description={`${this.state.error.message}. Reload the page to try again; the browser console has the details.`}
        action={<Button variant="secondary" size="sm" onClick={() => window.location.reload()}>Reload</Button>}
      />
    );
  }
}
