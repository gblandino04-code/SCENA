import { Component, type ErrorInfo, type ReactNode, StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@/shared/styles/tokens.css';
import '@/shared/styles/global.css';
import { App } from './App';

interface IRootBoundaryState {
  error: Error | null;
}

class RootErrorBoundary extends Component<{ children: ReactNode }, IRootBoundaryState> {
  public override state: IRootBoundaryState = { error: null };

  public static getDerivedStateFromError(error: Error): IRootBoundaryState {
    return { error };
  }

  public override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('[SCENA RootErrorBoundary]', error, info);
  }

  public override render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          style={{
            minHeight: '100dvh',
            padding: 24,
            background: '#141418',
            color: '#ececf1',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 12,
            fontFamily: 'system-ui, sans-serif',
            textAlign: 'center',
          }}
        >
          <h2 style={{ margin: 0, fontSize: 18 }}>Errore imprevisto nell&apos;interfaccia</h2>
          <pre
            style={{
              maxWidth: '100%',
              overflowX: 'auto',
              padding: 12,
              borderRadius: 8,
              background: '#1b1b21',
              color: '#f87171',
              fontSize: 12,
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-word',
            }}
          >
            {this.state.error.message}
          </pre>
          <button
            type="button"
            onClick={() => {
              this.setState({ error: null });
              window.location.hash = '#/';
              window.location.reload();
            }}
            style={{
              padding: '8px 16px',
              borderRadius: 8,
              border: 'none',
              background: '#8b5cf6',
              color: '#fff',
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            Ricarica SCENA
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const rootEl = document.getElementById('root');
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <RootErrorBoundary>
        <App />
      </RootErrorBoundary>
    </StrictMode>
  );
}
