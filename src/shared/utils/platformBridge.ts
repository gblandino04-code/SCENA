interface IAndroidScenaBridge {
  getBackendInfo?: () => Promise<{
    ok?: boolean;
    baseUrl?: string;
    port?: number;
    token?: string;
    python?: string;
    ready?: boolean;
    error?: string;
    message?: string;
  }>;
  restartBackend?: () => Promise<{ ok?: boolean }>;
  openExternal?: (opts: { url: string }) => Promise<{ ok?: boolean }>;
  copyText?: (opts: { text: string }) => Promise<{ ok?: boolean }>;
  setFullscreen?: (opts: { fullscreen: boolean; landscape?: boolean }) => Promise<{ ok?: boolean }>;
  setKeepScreenOn?: (opts: { enabled: boolean }) => Promise<{ ok?: boolean }>;
}

export function getAndroidScenaBridge(): IAndroidScenaBridge | null {
  if (typeof window === 'undefined') return null;
  const cap = (window as unknown as {
    Capacitor?: { Plugins?: { ScenaBridge?: IAndroidScenaBridge } };
  }).Capacitor;
  return cap?.Plugins?.ScenaBridge ?? null;
}

export function isElectronDesktop(): boolean {
  return typeof window !== 'undefined' && Boolean(window.scena);
}

export function isCapacitorAndroid(): boolean {
  return Boolean(getAndroidScenaBridge());
}

export async function openExternalUrl(url: string): Promise<boolean> {
  const clean = String(url || '').trim();
  if (!clean) return false;
  if (window.scena?.openExternal) {
    try {
      await window.scena.openExternal(clean);
      return true;
    } catch {
      // fallback sotto
    }
  }
  const androidBridge = getAndroidScenaBridge();
  if (androidBridge?.openExternal) {
    try {
      const res = await androidBridge.openExternal({ url: clean });
      if (res?.ok) return true;
    } catch {
      // fallback sotto
    }
  }
  try {
    window.open(clean, '_blank', 'noopener,noreferrer');
    return true;
  } catch {
    return false;
  }
}

export async function copyToClipboard(text: string): Promise<boolean> {
  const value = String(text ?? '');
  if (!value) return false;
  if (window.scena?.copyText) {
    try {
      await window.scena.copyText(value);
      return true;
    } catch {
      // fallback sotto
    }
  }
  const androidBridge = getAndroidScenaBridge();
  if (androidBridge?.copyText) {
    try {
      const res = await androidBridge.copyText({ text: value });
      if (res?.ok) return true;
    } catch {
      // fallback sotto
    }
  }
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // fallback sotto
    }
  }
  try {
    const ta = document.createElement('textarea');
    ta.value = value;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

export async function setNativeFullscreen(fullscreen: boolean, landscape = fullscreen): Promise<void> {
  if (window.scena?.setWindowFullscreen) {
    await window.scena.setWindowFullscreen(fullscreen).catch(() => {});
    return;
  }
  const androidBridge = getAndroidScenaBridge();
  if (androidBridge?.setFullscreen) {
    await androidBridge.setFullscreen({ fullscreen, landscape }).catch(() => {});
  }
}

export async function setNativeKeepScreenOn(enabled: boolean): Promise<void> {
  const androidBridge = getAndroidScenaBridge();
  if (androidBridge?.setKeepScreenOn) {
    await androidBridge.setKeepScreenOn({ enabled }).catch(() => {});
  }
}
