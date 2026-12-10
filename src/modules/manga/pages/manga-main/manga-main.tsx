import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useStoreOverview } from '@/modules/store/hooks/useStore';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  BookOpen,
  Clock,
  ExternalLink,
  Globe,
  Link2,
  MoreHorizontal,
  RefreshCw,
  Star,
  Trash2,
  X, Maximize, Minimize, Plus } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IMangaHistoryEntry, IMangaMetadataMatch, IMangaSiteEntry } from '@/shared/types/scena.types';
import styles from './manga-main.module.css';

type MangaTab = 'sites' | 'ongoing' | 'library' | 'history';

interface ICapMangaPlugin {
  openMangaReader?: (opts: {
    url: string;
    trackerScript?: string;
    adblockEnabled?: boolean;
    allowedHosts?: string[];
  }) => Promise<{ ok?: boolean; error?: string }>;
  addListener?: (eventName: string, cb: (data: Record<string, unknown>) => void) => { remove?: () => void } | Promise<{ remove?: () => void }>;
}

function getAndroidMangaBridge(): ICapMangaPlugin | undefined {
  return (window as unknown as {
    Capacitor?: { Plugins?: { ScenaBridge?: ICapMangaPlugin } };
  }).Capacitor?.Plugins?.ScenaBridge;
}

type ICustomSiteDraft = { url: string; name: string };

interface IMangaCloseAck {
  series_id?: string;
  series_title?: string;
  series_tracked?: boolean;
  highest_updated?: boolean;
  parsed?: { url?: string; is_chapter?: boolean; chapter_text?: string };
}

/** Salva la lista dei siti personalizzati (chiave di config `manga_custom_sites`, già letta dal backend). */
async function saveMangaCustomSites(list: ICustomSiteDraft[]): Promise<void> {
  await scenaClient.updateSettings({ manga_custom_sites: list as unknown as Array<Record<string, unknown>> });
}

function normalizeSiteUrl(input: string): string | null {
  const raw = input.trim();
  if (!raw) return null;
  try {
    const u = new URL(/^https?:\/\//i.test(raw) ? raw : `https://${raw}`);
    if (!u.hostname.includes('.')) return null;
    return `${u.protocol}//${u.host}`;
  } catch {
    return null;
  }
}

export function MangaPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const storeQuery = useStoreOverview();
  const isMangaInstalled = Boolean(
    storeQuery.data?.installed?.some((m) => m.id === 'manga' || m.ui_page === 'manga')
  );
  const [activeTab, setActiveTab] = useState<MangaTab>('ongoing');
  const [readerOpen, setReaderOpen] = useState(false);
  const [readerUrl, setReaderUrl] = useState('');
  const [readerTitle, setReaderTitle] = useState('');
  const [urlDraft, setUrlDraft] = useState('');
  const [canGoBack, setCanGoBack] = useState(false);
  const [canGoForward, setCanGoForward] = useState(false);
  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState('');

  // Stato ricerca unificazione canonica (AniList / MangaUpdates / MangaDex)
  const [linkingSiteSeriesId, setLinkingSiteSeriesId] = useState('');
  const [metaSearchQuery, setMetaSearchQuery] = useState('');
  const [metaResults, setMetaResults] = useState<IMangaMetadataMatch[]>([]);
  const [metaBusy, setMetaBusy] = useState(false);
  const [checkingReleases, setCheckingReleases] = useState(false);
  const [ongoingFilterChip, setOngoingFilterChip] = useState<'all' | 'it' | 'en' | 'completed'>('all');
  const [checkScope, setCheckScope] = useState<'all' | 'it' | 'global'>('all');
  const [openCardMenuId, setOpenCardMenuId] = useState('');
  const gridHostRef = useRef<HTMLDivElement | null>(null);
  const [fitScale, setFitScale] = useState(1);
  const [menuPos, setMenuPos] = useState<{ left: number; top?: number; bottom?: number; maxH: number }>({ left: 8, bottom: 8, maxH: 320 });
  const [progressDraft, setProgressDraft] = useState('');
  const [progressBusy, setProgressBusy] = useState(false);
  const [muPickerSeriesId, setMuPickerSeriesId] = useState('');
  const [zoomedCover, setZoomedCover] = useState<{ url: string; title: string } | null>(null);
  const [addSiteOpen, setAddSiteOpen] = useState(false);
  const [newSiteUrl, setNewSiteUrl] = useState('');
  const [newSiteName, setNewSiteName] = useState('');
  const [siteBusy, setSiteBusy] = useState(false);

  const returnTabRef = useRef<MangaTab>('ongoing');

  // Menu «⋯» delle card: si chiude con clic fuori, Esc, scroll della pagina o ridimensionamento
  useEffect(() => {
    if (!openCardMenuId) return;
    const close = () => setOpenCardMenuId('');
    const typingInMenu = () => {
      const a = document.activeElement;
      return a instanceof Element && Boolean(a.closest('[data-card-menu]'));
    };
    const closeUnlessTyping = () => {
      if (!typingInMenu()) close();
    };
    const inMenu = (target: EventTarget | null) =>
      target instanceof Element && Boolean(target.closest('[data-card-menu], [data-card-menu-btn]'));
    const onDown = (ev: MouseEvent) => {
      if (!inMenu(ev.target)) close();
    };
    const onScroll = (ev: Event) => {
      if (!inMenu(ev.target) && !typingInMenu()) close();
    };
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') close();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', closeUnlessTyping);
    window.addEventListener('scroll', onScroll, true);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', closeUnlessTyping);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [openCardMenuId]);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const isElectron = Boolean(window.scena?.manga?.open);

  const overviewQuery = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
    enabled: isMangaInstalled,
    staleTime: 10_000,
  });

  // Adatta la dimensione delle card allo spazio libero: poche serie = card grandi, tante = compatte (mai sotto 1×)
  useEffect(() => {
    if (activeTab !== 'ongoing') return;
    let raf1 = 0;
    let raf2 = 0;
    // Su schermi touch i pulsanti partono più grandi (bersagli da ~40px)
    const MIN_S = window.matchMedia?.('(pointer: coarse)').matches ? 1.3 : 1;
    const MAX_S = 1.8;
    const CARD_W = 280;
    const GAP_X = 12;
    const GAP_Y = 10;
    const getScroller = (el: HTMLElement): HTMLElement | null => {
      let p: HTMLElement | null = el.parentElement;
      while (p) {
        const oy = window.getComputedStyle(p).overflowY;
        if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 1) return p;
        p = p.parentElement;
      }
      return null;
    };
    const fit = () => {
      const host = gridHostRef.current;
      if (!host) return;
      const ae = document.activeElement;
      if (ae instanceof HTMLInputElement || ae instanceof HTMLTextAreaElement || ae instanceof HTMLSelectElement) return;
      const grid = host.querySelector<HTMLElement>('[data-card-grid]');
      if (!grid) return;
      const cards = Array.from(grid.querySelectorAll<HTMLElement>('article'));
      if (cards.length === 0) return;
      const cur = parseFloat(host.style.getPropertyValue('--s')) || 1;
      const hUnit = (Math.max(...cards.map((c) => c.offsetHeight)) / cur) * 1.03;
      const items = cards.length + 1; // + card «Segui una nuova serie»
      const scroller = getScroller(host);
      const rect = host.getBoundingClientRect();
      const mobile = window.innerWidth <= 768;
      const bottomPad = mobile ? 90 : 14;
      let avail: number;
      if (scroller) {
        const top0 = rect.top - scroller.getBoundingClientRect().top + scroller.scrollTop;
        avail = scroller.clientHeight - top0 - bottomPad;
      } else {
        avail = window.innerHeight - (rect.top + window.scrollY) - bottomPad + window.scrollY;
      }
      const W = host.clientWidth;
      let best = MIN_S;
      for (let s = MAX_S; s >= MIN_S; s = Math.round((s - 0.05) * 100) / 100) {
        const cols = Math.max(1, Math.floor((W + GAP_X) / (CARD_W * s + GAP_X)));
        const rows = Math.ceil(items / cols);
        if (rows * hUnit * s + (rows - 1) * GAP_Y <= avail) {
          best = s;
          break;
        }
      }
      host.style.setProperty('--s', String(best));
      setFitScale((prev) => (Math.abs(prev - best) > 0.01 ? best : prev));
    };
    const run = () => {
      cancelAnimationFrame(raf1);
      cancelAnimationFrame(raf2);
      raf1 = requestAnimationFrame(() => {
        fit();
        raf2 = requestAnimationFrame(fit); // secondo passaggio: misura con la scala appena applicata
      });
    };
    run();
    window.addEventListener('resize', run);
    return () => {
      cancelAnimationFrame(raf1);
      cancelAnimationFrame(raf2);
      window.removeEventListener('resize', run);
    };
  }, [activeTab, overviewQuery.data, ongoingFilterChip, notice]);

  const enabledSites = (overviewQuery.data?.sites || []).filter((s) => s.enabled);
  const allAllowedHosts = enabledSites.flatMap((s) => s.hosts || []);
  const allAdDomains = enabledSites.flatMap((s) => s.ad_block_domains || []);
  const adblockEnabled = overviewQuery.data?.thresholds?.adblock_enabled !== false;

  /**
   * Dopo la chiusura del reader: il processo Electron ha già inviato al backend l'ultimo evento
   * del capitolo aperto (con la posizione reale). Qui uso la risposta per aggiornare la lista
   * e controllare subito le uscite di quella serie, così la card non resta su «mai controllata».
   */
  const afterReaderClosed = useCallback(
    (ack: IMangaCloseAck | null | undefined) => {
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      // Esito visibile della chiusura: così si capisce subito se il capitolo è stato contato
      if (!ack) {
        setNotice('Chiusura: l\'ultimo capitolo non è arrivato al backend. Guarda le righe [SCENA-MangaDbg] nel terminale.');
      } else if (!ack.parsed?.is_chapter) {
        setNotice(`Chiusura: la pagina aperta non è stata riconosciuta come capitolo (${ack.parsed?.url || 'indirizzo sconosciuto'}).`);
      } else if (ack.series_tracked === false) {
        setNotice(`Cap. ${ack.parsed.chapter_text} registrato in cronologia, ma «${ack.series_title || 'questa serie'}» non risulta tra le serie seguite.`);
      } else if (ack.highest_updated) {
        setNotice(`${ack.series_title || 'Serie'}: segnato fino al cap. ${ack.parsed.chapter_text}.`);
      }
      const sid = ack?.series_id;
      if (!sid) return;
      const cached = queryClient.getQueryData<{ library?: Array<{ series: { id: string }; release_info?: { checked_at?: string } }> }>(['manga', 'overview']);
      const entry = cached?.library?.find((x) => x.series.id === sid);
      if (entry && entry.release_info?.checked_at) return;
      scenaClient
        .checkMangaNewChapters(sid, 'all')
        .then((r) => queryClient.setQueryData(['manga', 'overview'], r.overview))
        .catch(() => { });
    },
    [queryClient]
  );

  const syncElectronBounds = useCallback(() => {
    if (!isElectron || !readerOpen || !viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    window.scena?.manga?.setBounds({
      x: Math.round(rect.left),
      y: Math.round(rect.top),
      width: Math.round(rect.width),
      height: Math.round(rect.height),
    }).catch(() => { });
  }, [isElectron, readerOpen]);

  // Chiudi WebContentsView quando si lascia la pagina Manga o si chiude il reader
  useEffect(() => {
    return () => {
      window.scena?.manga?.close?.().catch(() => { });
    };
  }, []);

  useEffect(() => {
    if (!isElectron || !readerOpen) return;
    syncElectronBounds();
    const ro = new ResizeObserver(() => syncElectronBounds());
    if (viewportRef.current) ro.observe(viewportRef.current);
    window.addEventListener('resize', syncElectronBounds);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', syncElectronBounds);
    };
  }, [isElectron, readerOpen, syncElectronBounds]);

  // Listener stato browser Electron & ack eventi tracking
  useEffect(() => {
    if (!isElectron) return;
    const offState = window.scena?.manga?.onState?.((st) => {
      if (st.url) {
        setReaderUrl(st.url);
        setUrlDraft(st.url);
      }
      if (st.title) setReaderTitle(st.title);
      setCanGoBack(Boolean(st.canGoBack));
      setCanGoForward(Boolean(st.canGoForward));
      setLoading(Boolean(st.loading));
    });
    const offAck = window.scena?.manga?.onEventAck?.(() => {
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    });
    return () => {
      offState?.();
      offAck?.();
    };
  }, [isElectron, queryClient]);

  // Listener eventi reader Android WebView nativo (compatibile sia con handle sincrono sia Promise)
  useEffect(() => {
    const cap = getAndroidMangaBridge();
    if (!cap?.addListener) return;
    let active = true;
    const removers: Array<{ remove?: () => void }> = [];

    const bindListener = (eventName: string, cb: (data: Record<string, unknown>) => void | Promise<void>) => {
      try {
        const res = cap.addListener?.(eventName, (data) => {
          void cb(data);
        });
        if (!res) return;
        if (typeof (res as Promise<{ remove?: () => void }>).then === 'function') {
          (res as Promise<{ remove?: () => void }>)
            .then((h) => {
              if (!h) return;
              if (active) removers.push(h);
              else {
                try { h.remove?.(); } catch { }
              }
            })
            .catch(() => { });
        } else if (typeof (res as { remove?: () => void }).remove === 'function') {
          removers.push(res as { remove?: () => void });
        }
      } catch { }
    };

    let eventQueue: Promise<void> = Promise.resolve();
    const postEventWithRetry = async (parsed: Parameters<typeof scenaClient.reportMangaEvent>[0]) => {
      const delays = [0, 300, 900];
      let lastErr: unknown = null;
      for (const d of delays) {
        if (d > 0) await new Promise((r) => window.setTimeout(r, d));
        try {
          await scenaClient.reportMangaEvent(parsed);
          return true;
        } catch (err) {
          lastErr = err;
        }
      }
      console.warn('[SCENA-Manga] reportMangaEvent fallito dopo retry:', lastErr);
      return false;
    };

    bindListener('mangaReaderEvent', (data) => {
      if (!active) return;
      if (data?.handledNatively) {
        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
        queryClient.invalidateQueries({ queryKey: ['watch-history'] });
        return;
      }
      eventQueue = eventQueue.then(async () => {
        if (!active) return;
        try {
          const parsed = JSON.parse(String(data?.payload || '{}'));
          if (parsed && parsed.url) {
            const ok = await postEventWithRetry(parsed);
            if (ok) {
              queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
              queryClient.invalidateQueries({ queryKey: ['watch-history'] });
            }
          }
        } catch (err) {
          console.warn('[SCENA-Manga] parse mangaReaderEvent:', err);
        }
      });
    });

    bindListener('mangaBookmarkRequest', async (data) => {
      if (!active) return;
      const u = String(data?.url || '');
      const t = String(data?.title || '');
      if (u) {
        await scenaClient.saveMangaChapterBookmark({ url: u, title: t }).catch(() => { });
        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      }
    });

    bindListener('mangaTrackRequest', async (data) => {
      if (!active) return;
      const u = String(data?.url || '');
      const t = String(data?.title || '');
      if (u) {
        await scenaClient.trackMangaSeries({ url: u, title: t, tracked: true }).catch(() => { });
        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      }
    });

    bindListener('mangaReaderClosed', () => {
      if (!active) return;
      void eventQueue.finally(() => {
        if (!active) return;
        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
        queryClient.invalidateQueries({ queryKey: ['watch-history'] });
      });
    });

    return () => {
      active = false;
      for (const r of removers) {
        try { r.remove?.(); } catch { }
      }
    };
  }, [queryClient]);

  const openUrlInBrowser = async (targetUrl: string) => {
    const clean = targetUrl.trim();
    if (!clean) return;
    setNotice('');
    if (!readerOpen) returnTabRef.current = activeTab;
    setActiveTab('sites');

    if (isElectron) {
      setReaderOpen(true);
      setReaderUrl(clean);
      setUrlDraft(clean);
      window.setTimeout(async () => {
        const rect = viewportRef.current?.getBoundingClientRect();
        await window.scena?.manga?.open({
          url: clean,
          bounds: rect
            ? {
                x: Math.round(rect.left),
                y: Math.round(rect.top),
                width: Math.round(rect.width),
                height: Math.round(rect.height),
              }
            : undefined,
          adblockEnabled,
          allowedHosts: allAllowedHosts,
          adBlockDomains: allAdDomains,
        });
      }, 30);
      return;
    }

    const cap = getAndroidMangaBridge();
    if (cap?.openMangaReader) {
      try {
        const ts = await scenaClient.getMangaTrackerScript(clean);
        await cap.openMangaReader({
          url: clean,
          trackerScript: ts.script,
          adblockEnabled,
          allowedHosts: ts.allowed_hosts,
        });
      } catch (err) {
        setNotice(err instanceof Error ? err.message : 'Impossibile aprire il reader Manga.');
      }
      return;
    }

    window.open(clean, '_blank', 'noopener,noreferrer');
  };

  // Deep link «/manga?open=<url>» (dalla Home «La tua attività» e dai Bookmark): apre subito il reader
  // su quel capitolo, appena l'overview è caricata (servono host consentiti e impostazione adblock).
  const [searchParams, setSearchParams] = useSearchParams();
  const deepLinkHandledRef = useRef('');
  const deepLinkTarget = searchParams.get('open') || '';
  useEffect(() => {
    if (!deepLinkTarget || deepLinkHandledRef.current === deepLinkTarget) return;
    if (!isMangaInstalled || !overviewQuery.data) return;
    deepLinkHandledRef.current = deepLinkTarget;
    const nextParams = new URLSearchParams(searchParams);
    nextParams.delete('open');
    setSearchParams(nextParams, { replace: true });
    void openUrlInBrowser(deepLinkTarget);
    // openUrlInBrowser cambia a ogni render: il ref sopra evita aperture doppie
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deepLinkTarget, isMangaInstalled, overviewQuery.data]);

  const [isBrowserFullscreen, setIsBrowserFullscreen] = useState(false);
  const handleToggleBrowserFullscreen = () => {
    const nextFs = !Boolean(document.fullscreenElement || isBrowserFullscreen);
    setIsBrowserFullscreen(nextFs);
    if (nextFs) {
      document.documentElement.requestFullscreen?.().catch(() => {
        window.scena?.setWindowFullscreen?.(true).catch(() => {});
      });
    } else if (document.fullscreenElement) {
      document.exitFullscreen?.().catch(() => {
        window.scena?.setWindowFullscreen?.(false).catch(() => {});
      });
    } else {
      window.scena?.setWindowFullscreen?.(false).catch(() => {});
    }
  };

  const closeBrowser = async () => {
    setReaderOpen(false);
    if (isBrowserFullscreen || document.fullscreenElement) {
      setIsBrowserFullscreen(false);
      if (document.fullscreenElement) document.exitFullscreen?.().catch(() => { });
      else window.scena?.setWindowFullscreen?.(false).catch(() => { });
    }
    const closeRes = (await window.scena?.manga?.close?.().catch(() => null)) as
      | { ok?: boolean; ack?: IMangaCloseAck | null; payload?: Record<string, unknown> | null }
      | null
      | undefined;
    let closeAck = closeRes?.ack;
    // Rete di sicurezza: se Electron non è riuscito a inviarlo, mando io l'ultimo capitolo al backend
    if (!closeAck && closeRes?.payload && typeof closeRes.payload.url === 'string') {
      closeAck = (await scenaClient
        .reportMangaEvent(closeRes.payload as unknown as Parameters<typeof scenaClient.reportMangaEvent>[0])
        .catch(() => null)) as unknown as IMangaCloseAck | null;
    }
    afterReaderClosed(closeAck);
    // Torna alla sezione da cui avevi aperto la lettura (di solito «Serie seguite»)
    setActiveTab(returnTabRef.current);
  };

  const customSites: ICustomSiteDraft[] = (overviewQuery.data?.sites || [])
    .filter((s) => Boolean((s as IMangaSiteEntry & { custom?: boolean }).custom))
    .map((s) => ({ url: s.base_url, name: s.name }));

  const handleAddSite = async () => {
    const url = normalizeSiteUrl(newSiteUrl);
    if (!url) {
      setNotice('Indirizzo non valido: scrivi qualcosa come https://sitomanga.com');
      return;
    }
    const host = new URL(url).hostname.replace(/^www\./, '');
    const known = (overviewQuery.data?.sites || []).find((s) =>
      [s.domain, ...(s.hosts || [])].some((h) => String(h).toLowerCase().replace(/^www\./, '') === host)
    );
    if (known) {
      setNotice(`${host} c'è già nella lista come «${known.name}».`);
      return;
    }
    setSiteBusy(true);
    try {
      await saveMangaCustomSites([...customSites, { url, name: newSiteName.trim() || host }]);
      await queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNewSiteUrl('');
      setNewSiteName('');
      setAddSiteOpen(false);
      setNotice(`Sito aggiunto: ${newSiteName.trim() || host}. Capitoli e serie vengono riconosciuti dagli indirizzi (es. /manga/titolo/chapter-12).`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore durante il salvataggio del sito.');
    } finally {
      setSiteBusy(false);
    }
  };

  const handleRemoveSite = async (site: IMangaSiteEntry) => {
    setSiteBusy(true);
    try {
      await saveMangaCustomSites(customSites.filter((c) => c.url !== site.base_url));
      await queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice(`Sito rimosso: ${site.name}. Serie e progressi già salvati restano.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore durante la rimozione del sito.');
    } finally {
      setSiteBusy(false);
    }
  };

  const handleTrackCurrentSeries = async () => {
    if (!readerUrl) return;
    try {
      await scenaClient.trackMangaSeries({ url: readerUrl, title: readerTitle, tracked: true });
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice('Serie aggiunta a «Serie seguite»: i capitoli letti (≥85% + ≥25s) aggiorneranno automaticamente il capitolo più alto.');
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore salvataggio serie.');
    }
  };

  const handleSaveChapterBookmark = async () => {
    if (!readerUrl) return;
    try {
      const res = await scenaClient.saveMangaChapterBookmark({ url: readerUrl, title: readerTitle });
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice(`Serie aggiunta a «Da iniziare» (cap. 1): ${res.bookmark.title}`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore salvataggio segnalibro.');
    }
  };

  const handleSearchCanonical = async (siteSeriesId: string, initialQuery: string) => {
    setLinkingSiteSeriesId(siteSeriesId);
    setMetaSearchQuery(initialQuery);
    setMetaBusy(true);
    setMetaResults([]);
    try {
      const res = await scenaClient.searchMangaCanonicalMetadata(initialQuery);
      setMetaResults(res.results || []);
    } catch {
      setMetaResults([]);
    } finally {
      setMetaBusy(false);
    }
  };

  const handleConfirmCanonicalLink = async (match: IMangaMetadataMatch) => {
    if (!linkingSiteSeriesId) return;
    try {
      await scenaClient.linkMangaSiteSeries(linkingSiteSeriesId, match);
      setLinkingSiteSeriesId('');
      setMetaResults([]);
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice(`Serie collegata a "${match.title}" (${match.provider}): il progresso ora è unificato cross-sito.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore collegamento canonico.');
    }
  };

  const switchTab = async (t: MangaTab) => {
    if (readerOpen && t !== 'sites') {
      returnTabRef.current = t;
      await closeBrowser();
    }
    setActiveTab(t);
  };

  // --- Dati derivati per il nuovo layout (copertine, contatori, "Continua a leggere") ---
  const ov = overviewQuery.data;
  const coverBySeries = new Map<string, string>();
  for (const e of [...(ov?.library || []), ...(ov?.ongoing_series || []), ...(ov?.completed_series || [])]) {
    if (e.series.cover_url) coverBySeries.set(e.series.id, e.series.cover_url);
  }
  const followedCount = ov?.ongoing_series?.length ?? ov?.library.length ?? 0;
  const savedCount = ov?.chapter_bookmarks.length || 0;
  const historyCount = ov?.history.length || 0;
  const newChaptersCount = ov?.new_chapters_count || 0;
  const continueReading = (() => {
    const sorted = [...(ov?.history || [])].sort((a, b) => String(b.visited_at).localeCompare(String(a.visited_at)));
    const seen = new Set<string>();
    const out: IMangaHistoryEntry[] = [];
    for (const h of sorted) {
      const key = h.series_id || h.url;
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(h);
      if (out.length >= 3) break;
    }
    return out;
  })();
  const positionText = (x: { reading_mode?: string; page_num?: number; total_pages?: number; img_index: number; scroll_ratio?: number }) =>
    x.reading_mode === 'paged' && x.page_num
      ? `pag. ${x.page_num}${x.total_pages ? ` di ${x.total_pages}` : ''}`
      : x.img_index > 0 || (x.scroll_ratio && x.scroll_ratio > 0.02)
        ? `immagine ${x.img_index + 1}`
        : 'inizio capitolo';
  const navItems: Array<{ id: MangaTab; icon: ReactNode; label: string; count: number; hint: string; badge?: string }> = [
    { id: 'ongoing', icon: <Star size={16} />, label: 'Serie seguite', count: followedCount, hint: 'Le serie che segui: ti avviso quando esce un capitolo nuovo.', badge: newChaptersCount > 0 ? `${newChaptersCount} con novità` : undefined },
    { id: 'library', icon: <Bookmark size={16} />, label: 'Da iniziare', count: savedCount, hint: 'Serie messe da parte da iniziare: restano tutte al capitolo 1.' },
    { id: 'history', icon: <Clock size={16} />, label: 'Cronologia', count: historyCount, hint: 'Tutto ciò che hai letto di recente.' },
    { id: 'sites', icon: <Globe size={16} />, label: 'Siti', count: enabledSites.length, hint: 'Apri un sito e leggi nel browser isolato.' },
  ];
  if (storeQuery.isSuccess && !isMangaInstalled) {
    return (
      <div className={styles.page}>
        <div className={styles.header}>
          <div className={styles.titleBlock}>
            <h1>Manga non installata</h1>
            <p>Scarica l&apos;app Manga dallo Store di SCENA per attivare il reader e il tracking.</p>
          </div>
          <button type="button" className="sc-btn-primary" onClick={() => navigate('/store')}>
            Apri Store
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <div className={styles.header}>
        <div className={styles.titleBlock}>
          <h1>Manga, Manhwa &amp; Manhua</h1>
          <p>
            Leggi nel browser isolato: salvo i progressi da solo (capitolo letto all&apos;
            {Math.round((overviewQuery.data?.thresholds?.read_scroll_ratio ?? 0.85) * 100)}% per almeno{' '}
            {overviewQuery.data?.thresholds?.read_dwell_sec ?? 25}s) e ti riporto dove eri rimasto.
          </p>
        </div>
      </div>

      <div className={styles.navCards} role="tablist" aria-label="Sezioni Manga">
        {navItems.map((n) => (
          <button
            key={n.id}
            type="button"
            role="tab"
            aria-selected={activeTab === n.id}
            className={`${styles.navCard} ${activeTab === n.id ? styles.navCardActive : ''}`}
            onClick={() => void switchTab(n.id)}
          >
            <span className={styles.navTop}>
              {n.icon}
              <strong>{n.label}</strong>
              <span className={styles.navCount}>{n.count}</span>
            </span>
            <span className={styles.navHint}>{n.hint}</span>
            {n.badge ? <span className={styles.navNew}>{n.badge}</span> : null}
          </button>
        ))}
      </div>

      {notice ? <div className={styles.notice}>{notice}</div> : null}

      {/* TAB 1: SITI & READER BROWSER ISOLATO */}
      {activeTab === 'sites' ? (
        readerOpen && isElectron ? (
          <div className={styles.readerShell}>
            <div className={styles.readerToolbar}>
              <button
                type="button"
                className="sc-btn-secondary"
                disabled={!canGoBack}
                onClick={() => window.scena?.manga?.navigate({ action: 'back' })}
                title="Indietro"
              >
                <ArrowLeft size={14} />
              </button>
              <button
                type="button"
                className="sc-btn-secondary"
                disabled={!canGoForward}
                onClick={() => window.scena?.manga?.navigate({ action: 'forward' })}
                title="Avanti"
              >
                <ArrowRight size={14} />
              </button>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={() => window.scena?.manga?.navigate({ action: 'reload' })}
                title="Ricarica"
              >
                <RefreshCw size={14} />
              </button>

              <input
                type="url"
                className={styles.urlInput}
                value={urlDraft}
                onChange={(e) => setUrlDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && urlDraft.trim()) {
                    window.scena?.manga?.navigate({ action: 'load', url: urlDraft.trim() });
                  }
                }}
              />

              <button type="button" className="sc-btn-secondary" onClick={handleTrackCurrentSeries}>
                <Star size={14} />
                <span>Segui serie</span>
              </button>
              <button type="button" className="sc-btn-primary" onClick={handleSaveChapterBookmark}>
                <Bookmark size={14} />
                <span>Da iniziare</span>
              </button>
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={handleToggleBrowserFullscreen}
                title={isBrowserFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
              >
                {isBrowserFullscreen ? <Minimize size={14} /> : <Maximize size={14} />}
                <span>{isBrowserFullscreen ? 'Riduci' : 'Schermo intero'}</span>
              </button>
              <button type="button" className="sc-btn-secondary" onClick={closeBrowser} title="Chiudi reader">
                <X size={14} />
                <span>Chiudi</span>
              </button>
            </div>
            <div ref={viewportRef} className={styles.readerViewport}>
              <div className={styles.readerHint}>
                <BookOpen size={24} />
                <span>{loading ? 'Caricamento pagina manga…' : 'Reader browser isolato attivo'}</span>
              </div>
            </div>
          </div>
        ) : (
          <div className={styles.sitesGrid}>
            {enabledSites.map((site: IMangaSiteEntry) => (
              <div key={site.id} className={styles.siteCard}>
                <div>
                  <div className={styles.siteCardHead}>
                    <strong>{site.name}</strong>
                    <span className={styles.domainBadge}>{site.domain}</span>
                    {(site as IMangaSiteEntry & { custom?: boolean }).custom ? (
                      <button
                        type="button"
                        className={styles.siteRemove}
                        disabled={siteBusy}
                        title={`Rimuovi ${site.name}`}
                        aria-label={`Rimuovi ${site.name}`}
                        onClick={() => void handleRemoveSite(site)}
                      >
                        <Trash2 size={14} />
                      </button>
                    ) : null}
                  </div>
                  <p className={styles.siteDesc} style={{ marginTop: 8 }}>
                    {site.description || site.base_url}
                  </p>
                </div>
                <button
                  type="button"
                  className="sc-btn-primary"
                  onClick={() => void openUrlInBrowser(site.base_url)}
                >
                  <ExternalLink size={14} />
                  <span>Apri {site.name}</span>
                </button>
              </div>
            ))}

            {addSiteOpen ? (
              <form
                className={`${styles.siteCard} ${styles.addSiteForm}`}
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleAddSite();
                }}
              >
                <div>
                  <div className={styles.siteCardHead}>
                    <strong>Nuovo sito di lettura</strong>
                  </div>
                  <p className={styles.siteDesc} style={{ marginTop: 8 }}>
                    Funziona con i siti che hanno indirizzi tipo <code>/manga/titolo/chapter-12</code>.
                  </p>
                </div>
                <input
                  type="text"
                  inputMode="url"
                  className={styles.urlInput}
                  placeholder="https://sitomanga.com"
                  value={newSiteUrl}
                  autoFocus
                  onChange={(e) => setNewSiteUrl(e.target.value)}
                  aria-label="Indirizzo del sito"
                />
                <input
                  type="text"
                  className={styles.urlInput}
                  placeholder="Nome (facoltativo)"
                  value={newSiteName}
                  onChange={(e) => setNewSiteName(e.target.value)}
                  aria-label="Nome del sito"
                />
                <div className={styles.rowActions}>
                  <button type="submit" className="sc-btn-primary" disabled={siteBusy || !newSiteUrl.trim()}>
                    <Plus size={14} />
                    <span>{siteBusy ? 'Salvo…' : 'Aggiungi'}</span>
                  </button>
                  <button type="button" className="sc-btn-secondary" onClick={() => setAddSiteOpen(false)}>
                    Annulla
                  </button>
                </div>
              </form>
            ) : (
              <button type="button" className={styles.addCard} onClick={() => setAddSiteOpen(true)}>
                <Plus size={22} />
                <strong>Aggiungi un sito</strong>
                <span>Incolla l&apos;indirizzo di un altro sito manga</span>
              </button>
            )}
          </div>
        )
      ) : null}

      {/* TAB: SERIE IN CORSO & NUOVI CAPITOLI */}
      {/* TAB: SERIE SEGUITE (card con copertina) */}
      {activeTab === 'ongoing' ? (
        <div className={styles.section}>
          {continueReading.length > 0 && ongoingFilterChip === 'all' ? (
            <section className={styles.block}>
              <h3 className={styles.blockTitle}>Continua a leggere</h3>
              <div className={styles.continueRow}>
                {continueReading.map((h) => {
                  const cov = coverBySeries.get(h.series_id);
                  const pct = Math.round(Math.min(1, Math.max(0, h.ratio || 0)) * 100);
                  return (
                    <div key={h.url} className={styles.continueCard}>
                      <div className={styles.thumb} aria-hidden="true">
                        {cov ? <img src={cov} alt="" loading="lazy" /> : <span>{(h.series_title || '?').slice(0, 2).toUpperCase()}</span>}
                      </div>
                      <div className={styles.continueInfo}>
                        <strong title={h.series_title}>{h.series_title}</strong>
                        <span className={styles.itemSub}>
                          {h.chapter_text ? `Cap. ${h.chapter_text} · ` : ''}{positionText(h)}
                        </span>
                        <div className={styles.progress} aria-hidden="true"><i style={{ width: `${pct}%` }} /></div>
                      </div>
                      <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(h.url)}>
                        <BookOpen size={14} />
                        <span>Riprendi</span>
                      </button>
                    </div>
                  );
                })}
              </div>
            </section>
          ) : null}

          <section className={styles.block}>
            <div className={styles.sectionHead}>
              <div>
                <h3 className={styles.blockTitle}>Serie seguite</h3>
                <p
                  className={styles.siteDesc}
                  title="Etichetta piena = disponibile in italiano su MangaUnion; etichetta con bordo = uscito in inglese (MangaUpdates)."
                >
                  Ultimo controllo:{' '}
                  <strong>
                    {overviewQuery.data?.last_release_check_at
                      ? new Date(overviewQuery.data.last_release_check_at).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' })
                      : 'mai eseguito'}
                  </strong>
                </p>
              </div>
              <div className={styles.rowActions}>
                <select
                  className={styles.urlInput}
                  style={{ width: 'auto', minWidth: 124, height: 34, flex: 'none' }}
                  value={checkScope}
                  aria-label="Ambito controllo capitoli"
                  onChange={(e) => setCheckScope(e.target.value as 'all' | 'it' | 'global')}
                >
                  <option value="all">Controlla tutto</option>
                  <option value="it">Solo ITA</option>
                  <option value="global">Solo Globale</option>
                </select>
                <button
                  type="button"
                  className="sc-btn-primary"
                  disabled={checkingReleases}
                  onClick={async () => {
                    setCheckingReleases(true);
                    setNotice('');
                    try {
                      const res = await scenaClient.checkMangaNewChapters('', checkScope);
                      queryClient.setQueryData(['manga', 'overview'], res.overview);
                      setNotice(
                        res.busy
                          ? 'Controllo già in corso…'
                          : res.new_chapters_count > 0
                            ? `Controllo completato (${res.checked} serie): novità su ${res.new_chapters_count} serie.`
                            : `Controllo completato (${res.checked} serie): nessuna novità.`
                      );
                    } catch (err) {
                      setNotice(err instanceof Error ? err.message : 'Errore controllo nuovi capitoli.');
                    } finally {
                      setCheckingReleases(false);
                    }
                  }}
                >
                  <RefreshCw size={14} />
                  <span>{checkingReleases ? 'Controllo…' : 'Controlla novità'}</span>
                </button>
              </div>
            </div>

            <div className={styles.rowActions}>
              {(
                [
                  ['all', `Tutte (${overviewQuery.data?.ongoing_series?.length || 0})${newChaptersCount > 0 ? ` · ${newChaptersCount} con novità` : ''}`],
                  ['it', 'ITA (MangaUnion)'],
                  ['en', 'EN / Globale (MU)'],
                  ['completed', `Completate (${overviewQuery.data?.completed_series?.length || 0})`],
                ] as const
              ).map(([cid, label]) => (
                <button
                  key={cid}
                  type="button"
                  className={ongoingFilterChip === cid ? 'sc-btn-primary' : 'sc-btn-secondary'}
                  style={{ height: 30, padding: '0 12px', fontSize: 12 }}
                  onClick={() => setOngoingFilterChip(cid)}
                >
                  {label}
                </button>
              ))}
            </div>

            {(() => {
              const baseList =
                ongoingFilterChip === 'completed'
                  ? (overviewQuery.data?.completed_series || [])
                  : (overviewQuery.data?.ongoing_series || []);

              const visible = baseList.filter((entry) => {
                if (ongoingFilterChip === 'it') {
                  return (
                    entry.release_info?.source_scope === 'local' ||
                    entry.library.preferred_lang === 'it' ||
                    entry.site_series.some((s) => s.site_id === 'mangaunion')
                  );
                }
                if (ongoingFilterChip === 'en') {
                  return (
                    entry.release_info?.source_scope === 'global' ||
                    entry.library.preferred_lang === 'en' ||
                    entry.site_series.some((s) => s.site_id !== 'mangaunion')
                  );
                }
                return true;
              });

              if (visible.length === 0) {
                return (
                  <div className={styles.emptyState}>
                    <strong>
                      {ongoingFilterChip === 'all' ? 'Non stai ancora seguendo nessuna serie' : 'Nessuna serie in questa vista'}
                    </strong>
                    <p className={styles.siteDesc}>
                      Apri MangaUnion, Comix o AsuraScans, entra nella pagina di una serie e premi <strong>Segui serie</strong>: la troverai qui con la copertina e ti avviserò dei nuovi capitoli.
                    </p>
                    <button type="button" className="sc-btn-primary" onClick={() => void switchTab('sites')}>
                      <Globe size={14} />
                      <span>Sfoglia i siti</span>
                    </button>
                  </div>
                );
              }

              const renderSeriesCard = (entry: (typeof visible)[number]) => {
                    const rel = entry.release_info;
                    const checkState = rel?.check_state || 'never_checked';
                    const isGlobalScope = rel?.source_scope === 'global';
                    const pubStatus = String(entry.library.publication_status || entry.series.publication_status || 'ongoing');
                    const unreadCnt = rel?.unread_count || 0;
                    const lastReadNum = entry.last_read?.chapter_num ?? -1;
                    const progressNum = entry.progress?.chapter_num ?? -1;
                    const readCap =
                      (progressNum > lastReadNum ? entry.progress?.chapter_text : entry.last_read?.chapter_text) ||
                      entry.last_read?.chapter_text ||
                      entry.progress?.chapter_text ||
                      '—';
                    const firstSiteSeries = entry.site_series[0];

                    // Continua apre SEMPRE il sito manhwa/manga che stai leggendo (mai mangaupdates.com!)
                    // Stesso criterio di readCap: se il progresso è più avanti dell'ultimo letto, usa l'indirizzo del progresso
                    const readingSiteUrl =
                      (progressNum > lastReadNum ? entry.progress?.url : entry.last_read?.url) ||
                      entry.last_read?.url ||
                      entry.progress?.url ||
                      firstSiteSeries?.url ||
                      '';
                    const isMangaUnionUrl = Boolean(rel?.next_unread_chapter_url && /mangaunion\./i.test(rel.next_unread_chapter_url));
                    const continueUrl = (!isGlobalScope && rel?.has_new_chapters && isMangaUnionUrl)
                      ? rel.next_unread_chapter_url!
                      : readingSiteUrl;
                    const continueCap = (!isGlobalScope && rel?.has_new_chapters)
                      ? (rel.next_unread_chapter_text || rel.latest_chapter_text)
                      : readCap;
                    const latestUrl = rel?.latest_chapter_url || '';

                    const readNum = Math.max(0, lastReadNum, progressNum);
                    const latestNum = rel?.latest_chapter_num || 0;
                    const pct = latestNum > 0 && readNum > 0 ? Math.min(100, Math.round((readNum / latestNum) * 100)) : 0;

                    const readTxt = readCap === '—' ? 'Non ancora iniziata' : `Letto: cap. ${readCap}`;
                    const remainingTxt = rel?.has_new_chapters && unreadCnt > 0 ? ` · ancora ${unreadCnt} da leggere` : '';
                    const statusText =
                      checkState === 'never_checked'
                        ? `${readTxt} · mai controllata`
                        : checkState === 'needs_verification'
                          ? 'Serve verifica Cloudflare'
                          : checkState === 'match_uncertain'
                            ? 'Match MangaUpdates incerto'
                            : checkState === 'source_error'
                              ? `Errore fonte${rel?.error_message ? `: ${rel.error_message}` : ''}`
                              : rel?.has_new_chapters
                                ? `${readTxt} · ${isGlobalScope ? 'uscito' : 'disponibile'} cap. ${rel.latest_chapter_text || '?'}${remainingTxt}`
                                : `In pari · ${readTxt.toLowerCase()}`;

                    const prefLang = entry.library.preferred_lang || 'auto';
                    const langLabel = prefLang === 'it' ? 'ITA' : prefLang === 'en' ? 'EN' : prefLang === 'all' ? 'TUTTE' : isGlobalScope ? 'EN' : 'ITA';

                    const menuOpen = openCardMenuId === entry.series.id;
                    const muCandidates = rel?.mu_candidates || [];
                    const showMuPicker = muPickerSeriesId === entry.series.id || (checkState === 'match_uncertain' && muCandidates.length > 0);
                    const showLinkBox = Boolean(firstSiteSeries && linkingSiteSeriesId === firstSiteSeries.id);

                    const saveProgress = async () => {
                      if (progressBusy || !/\d/.test(progressDraft)) return;
                      setProgressBusy(true);
                      try {
                        const res = await scenaClient.setMangaSeriesProgress(entry.series.id, progressDraft.trim());
                        queryClient.setQueryData(['manga', 'overview'], res.overview);
                        setOpenCardMenuId('');
                        setNotice(`${entry.series.title}: segnato fino al cap. ${res.chapter_text}.`);
                        // Ricontrolla subito le uscite della serie, così i capitoli rimasti sono aggiornati
                        scenaClient
                          .checkMangaNewChapters(entry.series.id, 'all')
                          .then((r) => queryClient.setQueryData(['manga', 'overview'], r.overview))
                          .catch(() => { });
                      } catch (err) {
                        setNotice(err instanceof Error ? err.message : 'Impossibile salvare il capitolo.');
                      } finally {
                        setProgressBusy(false);
                      }
                    };

                    return (
                      <Fragment key={entry.series.id}>
                        <article className={styles.seriesCard}>
                          <div className={styles.cover}>
                            <button
                              type="button"
                              className={styles.coverBtn}
                              aria-label={entry.series.cover_url ? `Ingrandisci copertina di ${entry.series.title}` : `Apri ${entry.series.title}`}
                              onClick={() => {
                                if (entry.series.cover_url) setZoomedCover({ url: entry.series.cover_url, title: entry.series.title });
                                else if (continueUrl) void openUrlInBrowser(continueUrl);
                              }}
                            >
                              {entry.series.cover_url ? (
                                <img src={entry.series.cover_url} alt="" loading="lazy" />
                              ) : (
                                <span className={styles.coverFallback}>{entry.series.title.slice(0, 2).toUpperCase()}</span>
                              )}
                            </button>
                            {rel?.has_new_chapters && unreadCnt > 0 ? (
                              <span
                                className={`${styles.newBadge} ${isGlobalScope ? styles.badgeOutline : ''}`}
                                title={isGlobalScope ? 'Uscito globalmente su MangaUpdates (potrebbe non essere ancora sul tuo sito)' : 'Nuovi capitoli disponibili su MangaUnion'}
                              >
                                {unreadCnt} {unreadCnt === 1 ? 'nuovo' : 'nuovi'}
                              </span>
                            ) : null}
                            <span className={`${styles.langBadge} ${isGlobalScope ? styles.badgeOutline : ''}`}>{langLabel}</span>
                          </div>

                          <div className={styles.cardBody}>
                            <h4 className={styles.cardTitle} title={entry.series.title}>{entry.series.title}</h4>
                            <div className={styles.cardSub}>{statusText}</div>
                            {latestNum > 0 ? (
                              <div className={styles.progress} role="img" aria-label={`Letti ${readNum} capitoli su ${latestNum}`}>
                                <i style={{ width: `${pct}%` }} />
                              </div>
                            ) : null}

                            <div className={styles.cardActions}>
                              {continueUrl ? (
                                <button type="button" className={`sc-btn-primary ${styles.cardPrimary}`} onClick={() => void openUrlInBrowser(continueUrl)}>
                                  <BookOpen size={14} />
                                  <span>{continueCap !== '—' ? `Continua · cap. ${continueCap}` : 'Apri serie'}</span>
                                </button>
                              ) : null}
                              <button
                                type="button"
                                className="sc-btn-secondary"
                                title="Altre azioni"
                                aria-label={`Altre azioni per ${entry.series.title}`}
                                aria-expanded={menuOpen}
                                data-card-menu-btn
                                onClick={(e) => {
                                  if (menuOpen) {
                                    setOpenCardMenuId('');
                                    return;
                                  }
                                  // Il menu si apre SOPRA il bottone (sotto solo se sopra non c'è spazio)
                                  const r = e.currentTarget.getBoundingClientRect();
                                  const ms = Math.min(fitScale, 1.5);
                                  const W = 236 * ms;
                                  const EST = 260 * ms;
                                  const left = Math.max(8, Math.min(window.innerWidth - W - 8, r.right - W));
                                  const above = r.top >= EST || r.top > window.innerHeight - r.bottom;
                                  setMenuPos(
                                    above
                                      ? { left, bottom: window.innerHeight - r.top + 6, maxH: Math.max(160, r.top - 14) }
                                      : { left, top: r.bottom + 6, maxH: Math.max(160, window.innerHeight - r.bottom - 14) }
                                  );
                                  setProgressDraft(readCap !== '—' ? String(readCap) : '');
                                  setOpenCardMenuId(entry.series.id);
                                }}
                              >
                                <MoreHorizontal size={16} />
                              </button>
                            </div>

                            {menuOpen ? (
                              <div
                                className={styles.cardMenu}
                                data-card-menu
                                style={{
                                  left: menuPos.left,
                                  ...(menuPos.top !== undefined ? { top: menuPos.top } : { bottom: menuPos.bottom }),
                                  maxHeight: menuPos.maxH,
                                }}
                              >
                                <div className={styles.menuRow}>
                                  <span className={styles.menuLabel}>Sono al</span>
                                  <input
                                    className={styles.menuInput}
                                    type="text"
                                    inputMode="decimal"
                                    placeholder="cap."
                                    aria-label="Capitolo a cui sei arrivato"
                                    value={progressDraft}
                                    onChange={(e) => setProgressDraft(e.target.value)}
                                    onKeyDown={(e) => {
                                      if (e.key === 'Enter') void saveProgress();
                                    }}
                                  />
                                  <button
                                    type="button"
                                    className="sc-btn-primary"
                                    disabled={progressBusy || !/\d/.test(progressDraft)}
                                    onClick={() => void saveProgress()}
                                  >
                                    Salva
                                  </button>
                                </div>

                                {(latestUrl && rel?.latest_chapter_text) || rel?.has_new_chapters ? (
                                  <div className={styles.menuRow}>
                                    {latestUrl && rel?.latest_chapter_text ? (
                                      <button
                                        type="button"
                                        className="sc-btn-secondary"
                                        title={isGlobalScope ? `Apri scheda MU (cap. ${rel.latest_chapter_text})` : `Vai all'ultimo (cap. ${rel.latest_chapter_text})`}
                                        onClick={() => {
                                          setOpenCardMenuId('');
                                          void openUrlInBrowser(latestUrl);
                                        }}
                                      >
                                        {isGlobalScope ? `Scheda MU · ${rel.latest_chapter_text}` : `Ultimo · cap. ${rel.latest_chapter_text}`}
                                      </button>
                                    ) : null}
                                    {rel?.has_new_chapters ? (
                                      <button
                                        type="button"
                                        className="sc-btn-secondary"
                                        title="Segna tutti i capitoli come letti"
                                        onClick={async () => {
                                          const res = await scenaClient.markMangaSeriesRead(entry.series.id);
                                          queryClient.setQueryData(['manga', 'overview'], res.overview);
                                          setOpenCardMenuId('');
                                        }}
                                      >
                                        Segna letto
                                      </button>
                                    ) : null}
                                  </div>
                                ) : null}

                                <div className={styles.menuRow}>
                                  <span className={styles.menuLabel} title="Lingua usata per controllare i nuovi capitoli">Lingua</span>
                                  {(['auto', 'it', 'en', 'all'] as const).map((m) => (
                                    <button
                                      key={m}
                                      type="button"
                                      className={prefLang === m ? 'sc-btn-primary' : 'sc-btn-secondary'}
                                      onClick={async () => {
                                        await scenaClient.setMangaSeriesStatus({ series_id: entry.series.id, preferred_lang: m });
                                        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                                      }}
                                    >
                                      {m === 'auto' ? 'Auto' : m === 'it' ? 'ITA' : m === 'en' ? 'EN' : 'Tutte'}
                                    </button>
                                  ))}
                                </div>

                                <div className={styles.menuRow}>
                                  <span className={styles.menuLabel}>Fonti</span>
                                  <button
                                    type="button"
                                    className="sc-btn-secondary"
                                    title="Correggi il match MangaUpdates"
                                    onClick={async () => {
                                      setMuPickerSeriesId(entry.series.id);
                                      setOpenCardMenuId('');
                                      const res = await scenaClient.searchMangaCanonicalMetadata(entry.series.title);
                                      setMetaResults((res.results || []).filter((r) => r.provider === 'mangaupdates').slice(0, 3));
                                    }}
                                  >
                                    Match MU
                                  </button>
                                  {firstSiteSeries ? (
                                    <button
                                      type="button"
                                      className="sc-btn-secondary"
                                      title="Collega API (AniList / MangaUpdates / MangaDex)"
                                      onClick={() => {
                                        setOpenCardMenuId('');
                                        void handleSearchCanonical(firstSiteSeries.id, entry.series.title);
                                      }}
                                    >
                                      <Link2 size={12} />
                                      <span>API</span>
                                    </button>
                                  ) : null}
                                </div>

                                <div className={`${styles.menuRow} ${styles.menuSep}`}>
                                  <button
                                    type="button"
                                    className="sc-btn-secondary"
                                    title={pubStatus === 'completed' ? 'Riporta tra le seguite' : 'Segna come completata'}
                                    onClick={async () => {
                                      await scenaClient.setMangaSeriesStatus({
                                        series_id: entry.series.id,
                                        publication_status: pubStatus === 'completed' ? 'ongoing' : 'completed',
                                      });
                                      setOpenCardMenuId('');
                                      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                                    }}
                                  >
                                    {pubStatus === 'completed' ? 'Riporta tra le seguite' : 'Completata'}
                                  </button>
                                  <button
                                    type="button"
                                    className={`sc-btn-secondary ${styles.menuDanger}`}
                                    title="Smetti di seguire"
                                    onClick={async () => {
                                      await scenaClient.trackMangaSeries({ series_id: entry.series.id, tracked: false });
                                      setOpenCardMenuId('');
                                      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                                    }}
                                  >
                                    <Trash2 size={12} />
                                    <span>Smetti</span>
                                  </button>
                                </div>
                              </div>
                            ) : null}
                          </div>
                        </article>

                        {showMuPicker ? (
                          <div className={`${styles.matchBox} ${styles.fullRow}`}>
                            <div className={styles.libraryRowHeader}>
                              <strong style={{ fontSize: 12.5 }}>Seleziona il match MangaUpdates corretto per «{entry.series.title}» (top 3):</strong>
                              <button type="button" className="sc-btn-secondary" style={{ height: 24, fontSize: 11 }} onClick={() => setMuPickerSeriesId('')}>
                                Chiudi
                              </button>
                            </div>
                            {(muCandidates.length > 0
                              ? muCandidates.map((c) => ({ mu_id: c.mu_id, title: c.title, latest_chapter: c.latest_chapter, cover_url: c.cover_url || '' }))
                              : metaResults.map((m) => ({ mu_id: String(m.mu_id || ''), title: m.title, latest_chapter: m.latest_chapter, cover_url: m.cover_url || '' }))
                            )
                              .filter((c) => Boolean(c.mu_id))
                              .slice(0, 3)
                              .map((cand) => (
                                <div key={cand.mu_id} className={styles.matchCard}>
                                  <div>
                                    <strong>{cand.title}</strong>
                                    <div className={styles.itemSub}>
                                      MU #{cand.mu_id}
                                      {cand.latest_chapter ? ` · Ultimo cap.: ${cand.latest_chapter}` : ''}
                                    </div>
                                  </div>
                                  <button
                                    type="button"
                                    className="sc-btn-primary"
                                    onClick={async () => {
                                      const res = await scenaClient.confirmMangaUpdatesMatch({
                                        series_id: entry.series.id,
                                        mu_id: cand.mu_id,
                                        title: cand.title,
                                        cover_url: cand.cover_url,
                                      });
                                      queryClient.setQueryData(['manga', 'overview'], res.overview);
                                      setMuPickerSeriesId('');
                                      setNotice(`Match MangaUpdates confermato per "${cand.title}".`);
                                    }}
                                  >
                                    Conferma
                                  </button>
                                </div>
                              ))}
                          </div>
                        ) : null}

                        {showLinkBox && firstSiteSeries ? (
                          <div className={`${styles.matchBox} ${styles.fullRow}`}>
                            <div className={styles.rowActions}>
                              <input
                                type="text"
                                className={styles.urlInput}
                                value={metaSearchQuery}
                                onChange={(e) => setMetaSearchQuery(e.target.value)}
                                placeholder="Cerca su AniList / MangaUpdates / MangaDex…"
                              />
                              <button
                                type="button"
                                className="sc-btn-primary"
                                disabled={metaBusy}
                                onClick={() => void handleSearchCanonical(firstSiteSeries.id, metaSearchQuery)}
                              >
                                {metaBusy ? 'Ricerca…' : 'Cerca'}
                              </button>
                              <button type="button" className="sc-btn-secondary" onClick={() => setLinkingSiteSeriesId('')}>
                                Chiudi
                              </button>
                            </div>
                            {metaResults.map((m) => (
                              <div key={m.canonical_id} className={styles.matchCard}>
                                <div>
                                  <strong>{m.title}</strong>
                                  <div className={styles.itemSub}>
                                    Provider: {m.provider} · ID: {m.canonical_id}
                                    {m.latest_chapter ? ` · Ultimo cap.: ${m.latest_chapter}` : ''}
                                  </div>
                                </div>
                                <button type="button" className="sc-btn-primary" onClick={() => void handleConfirmCanonicalLink(m)}>
                                  Conferma match
                                </button>
                              </div>
                            ))}
                          </div>
                        ) : null}
                      </Fragment>
                    );
              };

              // «Tutte» e «Con novità» nella stessa vista: prima le serie con capitoli nuovi, poi le altre
              // Un'unica lista «Libreria»: prima le serie con capitoli nuovi, poi le altre (ordine stabile)
              const ordered =
                ongoingFilterChip === 'completed'
                  ? visible
                  : [
                      ...visible.filter((e) => Boolean(e.release_info?.has_new_chapters)),
                      ...visible.filter((e) => !e.release_info?.has_new_chapters),
                    ];
              const addCard =
                ongoingFilterChip !== 'completed' ? (
                  <button type="button" className={styles.addCard} onClick={() => void switchTab('sites')}>
                    <Globe size={22} />
                    <strong>Segui una nuova serie</strong>
                    <span>Apri un sito e premi «Segui serie»</span>
                  </button>
                ) : null;

              return (
                <>
                  <h4 className={styles.groupTitle}>
                    Libreria <span className={styles.groupCount}>{ordered.length}</span>
                  </h4>
                  <div ref={gridHostRef} className={styles.gridHost}>
                    <div className={styles.cardGrid} data-card-grid>
                      {ordered.map(renderSeriesCard)}

                      {addCard}
                    </div>
                  </div>
                </>
              );
            })()}
          </section>
        </div>
      ) : null}

      {/* TAB: CAPITOLI SALVATI (segnalibri su capitoli/pagine, multi-sito) */}
      {activeTab === 'library' ? (
        <div className={styles.section}>
          <div className={styles.sectionHead}>
            <div>
              <h3 className={styles.blockTitle}>Da iniziare ({savedCount})</h3>
              <p className={styles.siteDesc}>
                Serie messe da parte per iniziarle in seguito: qui restano tutte ferme al <strong>capitolo 1</strong>. Per aggiungerle premi <strong>Da iniziare</strong> dal reader.
              </p>
            </div>
          </div>

          {savedCount === 0 ? (
            <div className={styles.emptyState}>
              <strong>Nessuna serie in ?Da iniziare?</strong>
              <p className={styles.siteDesc}>
                Mentre navighi su Comix, AsuraScans o MangaUnion premi <strong>Da iniziare</strong>: la serie rester? qui ferma al capitolo 1.
              </p>
              <button type="button" className="sc-btn-primary" onClick={() => void switchTab('sites')}>
                <Globe size={14} />
                <span>Vai ai siti</span>
              </button>
            </div>
          ) : (
            <div className={styles.listStack}>
              {(overviewQuery.data?.chapter_bookmarks || []).map((bm) => {
                const cov = coverBySeries.get(bm.series_id);
                const savedOn = bm.created_at
                  ? new Date(bm.created_at).toLocaleDateString('it-IT', { day: 'numeric', month: 'short' })
                  : '';
                const posExtra = bm.scroll_ratio && bm.scroll_ratio > 0.02 ? ` (${Math.round(bm.scroll_ratio * 100)}%)` : '';
                return (
                  <div key={bm.id} className={styles.savedRow}>
                    <div className={styles.savedThumb} aria-hidden="true">
                      {cov ? <img src={cov} alt="" loading="lazy" /> : <span>{(bm.series_title || bm.title || '?').slice(0, 2).toUpperCase()}</span>}
                    </div>
                    <div className={styles.itemMeta}>
                      <strong>{bm.series_title || bm.title}</strong>
                      <span className={styles.itemSub}>
                        Cap. {bm.chapter_text} · {positionText(bm)}{posExtra}
                      </span>
                    </div>
                    <span className={styles.siteChip}>{bm.site_name}</span>
                    <span className={styles.siteChip}>Cap. 1</span>
                    {savedOn ? <span className={styles.itemSub}>Aggiunto il {savedOn}</span> : null}
                    <div className={styles.rowActions}>
                      <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(bm.url)}>
                        <BookOpen size={14} />
                        <span>Inizia ? cap. 1</span>
                      </button>
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        title="Rimuovi da ?Da iniziare?"
                        aria-label={`Rimuovi ${bm.title} da Da iniziare`}
                        onClick={async () => {
                          await scenaClient.removeMangaChapterBookmark(bm.id);
                          queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : null}

      {/* TAB 3: CRONOLOGIA LETTURA */}
      {activeTab === 'history' ? (
        <div className={styles.listStack}>
          <div className={styles.libraryRowHeader}>
            <h3 style={{ margin: '4px 0' }}>Cronologia lettura Manga ({overviewQuery.data?.history.length || 0})</h3>
            {(overviewQuery.data?.history || []).length > 0 ? (
              <button
                type="button"
                className="sc-btn-secondary"
                onClick={async () => {
                  await scenaClient.clearMangaHistory();
                  queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                  queryClient.invalidateQueries({ queryKey: ['watch-history'] });
                  setNotice('Cronologia Manga svuotata.');
                }}
              >
                <Trash2 size={14} />
                <span>Svuota cronologia</span>
              </button>
            ) : null}
          </div>
          {overviewQuery.data?.history_enabled === false ? (
            <div className={styles.notice} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
              <span>La registrazione della cronologia Manga è disattivata in Impostazioni → Cronologia &amp; Download.</span>
              <button type="button" className="sc-btn-secondary" onClick={() => navigate('/settings')}>Impostazioni</button>
            </div>
          ) : null}
          {(overviewQuery.data?.history || []).length === 0 ? (
            <p className={styles.siteDesc}>
              Nessuna lettura registrata finora (le visite compaiono automaticamente dopo {overviewQuery.data?.thresholds?.history_delay_sec ?? 8}s).
            </p>
          ) : (
            (overviewQuery.data?.history || []).map((h) => (
              <div key={h.url} className={styles.itemRow}>
                <div className={styles.itemMeta}>
                  <strong>
                    {h.series_title}
                    {h.chapter_text ? ` · Cap. ${h.chapter_text}` : ''}
                  </strong>
                  <span className={styles.itemSub}>
                    {h.site_name} · Avanzamento {Math.round((h.ratio || 0) * 100)}%
                    {h.reading_mode === 'paged' && h.page_num ? ` · Pag. ${h.page_num}${h.total_pages ? `/${h.total_pages}` : ''}` : ` · Img #${h.img_index + 1}`}
                    {' · '}{new Date(h.visited_at).toLocaleString('it-IT')}
                  </span>
                </div>
                <div className={styles.rowActions}>
                  <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(h.url)}>
                    <BookOpen size={14} />
                    <span>Riprendi</span>
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    title="Rimuovi dalla cronologia"
                    onClick={async () => {
                      await scenaClient.removeMangaHistoryItem(h.url);
                      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                    }}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      ) : null}
      {zoomedCover ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Copertina ${zoomedCover.title}`}
          onClick={() => setZoomedCover(null)}
          style={{
            position: 'fixed',
            inset: 0,
            zIndex: 9999,
            background: 'rgba(0, 0, 0, 0.84)',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 24,
            gap: 12,
          }}
        >
          <button
            type="button"
            aria-label="Chiudi anteprima copertina"
            onClick={(e) => {
              e.stopPropagation();
              setZoomedCover(null);
            }}
            style={{
              position: 'fixed',
              top: 20,
              right: 20,
              width: 40,
              height: 40,
              borderRadius: 999,
              border: '1px solid rgba(255,255,255,0.25)',
              background: 'rgba(20,20,24,0.9)',
              color: '#fff',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              cursor: 'pointer',
            }}
          >
            <X size={20} />
          </button>
          <img
            src={zoomedCover.url}
            alt={zoomedCover.title}
            onClick={(e) => e.stopPropagation()}
            style={{
              maxHeight: '82vh',
              maxWidth: '88vw',
              borderRadius: 12,
              boxShadow: '0 18px 48px rgba(0,0,0,0.65)',
              objectFit: 'contain',
            }}
          />
          <strong style={{ color: '#fff', fontSize: 15, textAlign: 'center' }}>{zoomedCover.title}</strong>
        </div>
      ) : null}
    </div>
  );
}
