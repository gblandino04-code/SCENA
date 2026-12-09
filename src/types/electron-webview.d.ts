import type React from 'react';

interface ElectronWebViewProps extends React.HTMLAttributes<HTMLElement> {
  src?: string;
  partition?: string;
  preload?: string;
  allowpopups?: boolean;
  webpreferences?: string;
}

declare global {
  namespace JSX {
    interface IntrinsicElements {
      webview: React.DetailedHTMLProps<ElectronWebViewProps, HTMLElement>;
    }
  }
}

declare module 'react' {
  namespace JSX {
    interface IntrinsicElements {
      webview: React.DetailedHTMLProps<ElectronWebViewProps, HTMLElement>;
    }
  }
}

export {};
