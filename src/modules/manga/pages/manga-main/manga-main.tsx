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
  Maximize,
  Minimize,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
  Star,
  Trash2,
  X,
} from 'lucide-react';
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
  addListener?: (
    eventName: string,
    cb: (data: Record<string, unknown>) => void
  ) => { remove?: () => void } | Promise<{ remove?: () => void }>;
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

const COVER_GRADIENTS = [
  'linear-gradient(160deg,#27b2ff,#1b2a78 55%,#0b0a2a)',
  'linear-gradient(160deg,#3ef0ff,#1269c9 50%,#06122e)',
  'linear-gradient(160deg,#ff8a3d,#6b2a9a 55%,#14091f)',
  'linear-gradient(160deg,#ff5a6e,#5a1a4a 55%,#140a1a)',
  'linear-gradient(160deg,#8b6cff,#2b1c63 55%,#0e0a1e)',
  'linear-gradient(160deg,#34d399,#0f5c4a 55%,#071b18)',
];

function coverGradient(seed: string): string {
  let h = 0;
  for (let i = 0; i < seed.length; i++) {
    h = (h * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return COVER_GRADIENTS[h % COVER_GRADIENTS.length];
}

function monogram(title: string): string {
  const words = String(title || '').trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  return (String(title || 'M').slice(0, 2) || 'M').toUpperCase();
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
  const [searchQuery, setSearchQuery] = useState('');
  const searchInputRef = useRef<HTMLInputElement | null>(null);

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
  const [mandatoryLink, setMandatoryLink] = useState(false);
  const [metaSearchQuery, setMetaSearchQuery] = useState('');
  const [metaResults, setMetaResults] = useState<IMangaMetadataMatch[]>([]);
  const [metaBusy, setMetaBusy] = useState(false);
  const seenFollowedIdsRef = useRef<Set<string> | null>(null);
  const [checkingReleases, setCheckingReleases] = useState(false);
  const [ongoingFilterChip, setOngoingFilterChip] = useState<'all' | 'it' | 'en' | 'completed'>('all');
  const [checkScope, setCheckScope] = useState<'all' | 'it' | 'global'>('all');
  const [openCardMenuId, setOpenCardMenuId] = useState('');
  const [menuPos, setMenuPos] = useState<{ left: number; top?: number; bottom?: number; maxH: number }>({
    left: 8,
    bottom: 8,
    maxH: 340,
  });
  const [progressDraft, setProgressDraft] = useState('');
  const [progressBusy, setProgressBusy] = useState(false);
  const [muPickerSeriesId, setMuPickerSeriesId] = useState('');
  const [zoomedCover, setZoomedCover] = useState<{ url: string; title: string } | null>(null);
  const [addSiteOpen, setAddSiteOpen] = useState(false);
  const [newSiteUrl, setNewSiteUrl] = useState('');
  const [newSiteName, setNewSiteName] = useState('');
  const [siteBusy, setSiteBusy] = useState(false);
  const [pageStatus, setPageStatus] = useState<{ tracked: boolean; bookmarked: boolean }>({
    tracked: false,
    bookmarked: false,
  });
  const [toggleBusy, setToggleBusy] = useState(false);
  const statusSeqRef = useRef(0);

  const returnTabRef = useRef<MangaTab>('ongoing');
  const androidReaderRef = useRef(false);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const isElectron = Boolean(window.scena?.manga?.open);

  // Scorciatoia `/` per focalizzare la barra di ricerca Manga
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (readerOpen) return;
      const ae = document.activeElement;
      const typing =
        ae instanceof HTMLInputElement || ae instanceof HTMLTextAreaElement || ae instanceof HTMLSelectElement;
      if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [readerOpen]);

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

  const overviewQuery = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
    enabled: isMangaInstalled,
    staleTime: 10_000,
  });

  const enabledSites = (overviewQuery.data?.sites || []).filter((s) => s.enabled);
  const allAllowedHosts = enabledSites.flatMap((s) => s.hosts || []);
  const allAdDomains = enabledSites.flatMap((s) => s.ad_block_domains || []);
  const adblockEnabled = overviewQuery.data?.thresholds?.adblock_enabled !== false;

  const afterReaderClosed = useCallback(
    (ack: IMangaCloseAck | null | undefined) => {
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      if (!ack) {
        setNotice("Chiusura: l'ultimo capitolo non è arrivato al backend.");
      } else if (!ack.parsed?.is_chapter) {
        setNotice(
          `Chiusura: la pagina aperta non è stata riconosciuta come capitolo (${ack.parsed?.url || 'indirizzo sconosciuto'}).`
        );
      } else if (ack.series_tracked === false) {
        setNotice(
          `Cap. ${ack.parsed.chapter_text} registrato in cronologia, ma «${ack.series_title || 'questa serie'}» non risulta tra le serie seguite.`
        );
      } else if (ack.highest_updated) {
        setNotice(`${ack.series_title || 'Serie'}: segnato fino al cap. ${ack.parsed.chapter_text}.`);
      }
      const sid = ack?.series_id;
      if (!sid) return;
      const cached = queryClient.getQueryData<{
        library?: Array<{ series: { id: string }; release_info?: { checked_at?: string } }>;
      }>(['manga', 'overview']);
      const entry = cached?.library?.find((x) => x.series.id === sid);
      if (entry && entry.release_info?.checked_at) return;
      scenaClient
        .checkMangaNewChapters(sid, 'all')
        .then((r) => queryClient.setQueryData(['manga', 'overview'], r.overview))
        .catch(() => {});
    },
    [queryClient]
  );

  const syncElectronBounds = useCallback(() => {
    if (!isElectron || !readerOpen || !viewportRef.current) return;
    const rect = viewportRef.current.getBoundingClientRect();
    window.scena?.manga
      ?.setBounds({
        x: Math.round(rect.left),
        y: Math.round(rect.top),
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      })
      .catch(() => {});
  }, [isElectron, readerOpen]);

  useEffect(() => {
    return () => {
      window.scena?.manga?.close?.().catch(() => {});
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

  const refreshPageStatus = useCallback((url: string, title: string) => {
    if (!url) return;
    const seq = ++statusSeqRef.current;
    scenaClient
      .getMangaPageStatus(url, title)
      .then((s) => {
        if (seq === statusSeqRef.current) setPageStatus({ tracked: s.tracked, bookmarked: s.bookmarked });
      })
      .catch(() => {});
  }, []);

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
      if (readerOpen && readerUrl) {
        refreshPageStatus(readerUrl, readerTitle);
      }
    });
    return () => {
      offState?.();
      offAck?.();
    };
  }, [isElectron, queryClient, readerOpen, readerUrl, readerTitle, refreshPageStatus]);

  // Listener eventi reader Android WebView nativo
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
                try {
                  h.remove?.();
                } catch {}
              }
            })
            .catch(() => {});
        } else if (typeof (res as { remove?: () => void }).remove === 'function') {
          removers.push(res as { remove?: () => void });
        }
      } catch {}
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
      if (u && !data?.handled) {
        const req =
          data?.bookmarked === false
            ? scenaClient.removeMangaChapterBookmarkByUrl(u)
            : scenaClient.saveMangaChapterBookmark({ url: u, title: String(data?.title || '') });
        await req.catch(() => {});
      }
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    });

    bindListener('mangaTrackRequest', async (data) => {
      if (!active) return;
      const u = String(data?.url || '');
      if (u && !data?.handled) {
        await scenaClient
          .trackMangaSeries({ url: u, title: String(data?.title || ''), tracked: data?.tracked !== false })
          .catch(() => {});
      }
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    });

    bindListener('mangaReaderClosed', () => {
      if (!active) return;
      if (androidReaderRef.current) {
        androidReaderRef.current = false;
        setActiveTab(returnTabRef.current);
      }
      void eventQueue.finally(() => {
        if (!active) return;
        for (const queryKey of [['manga', 'overview'], ['watch-history']]) {
          void queryClient.invalidateQueries({ queryKey }).then(() => queryClient.refetchQueries({ queryKey }));
        }
      });
    });

    return () => {
      active = false;
      for (const r of removers) {
        try {
          r.remove?.();
        } catch {}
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
        androidReaderRef.current = true;
        await cap.openMangaReader({
          url: clean,
          trackerScript: ts.script,
          adblockEnabled,
          allowedHosts: ts.allowed_hosts,
        });
      } catch (err) {
        androidReaderRef.current = false;
        setActiveTab(returnTabRef.current);
        setNotice(err instanceof Error ? err.message : 'Impossibile aprire il reader Manga.');
      }
      return;
    }

    window.open(clean, '_blank', 'noopener,noreferrer');
  };

  // Deep link «/manga?open=<url>»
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
      if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
      else window.scena?.setWindowFullscreen?.(false).catch(() => {});
    }
    const closeRes = (await window.scena?.manga?.close?.().catch(() => null)) as
      | { ok?: boolean; ack?: IMangaCloseAck | null; payload?: Record<string, unknown> | null }
      | null
      | undefined;
    let closeAck = closeRes?.ack;
    if (!closeAck && closeRes?.payload && typeof closeRes.payload.url === 'string') {
      closeAck = (await scenaClient
        .reportMangaEvent(closeRes.payload as unknown as Parameters<typeof scenaClient.reportMangaEvent>[0])
        .catch(() => null)) as unknown as IMangaCloseAck | null;
    }
    afterReaderClosed(closeAck);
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
      setNotice(
        `Sito aggiunto: ${newSiteName.trim() || host}. Capitoli e serie vengono riconosciuti dagli indirizzi (es. /manga/titolo/chapter-12).`
      );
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

  // Stato dei tasti booleani «Segui serie» / «Salva capitolo»
  useEffect(() => {
    if (!readerOpen || !readerUrl) {
      setPageStatus({ tracked: false, bookmarked: false });
      return;
    }
    refreshPageStatus(readerUrl, readerTitle);
  }, [readerOpen, readerUrl, readerTitle, refreshPageStatus]);

  const togglePage = async (key: 'tracked' | 'bookmarked') => {
    if (!readerUrl || toggleBusy) return;
    const prev = pageStatus;
    const next = !prev[key];
    statusSeqRef.current += 1;
    setPageStatus({ ...prev, [key]: next });
    setToggleBusy(true);
    try {
      if (key === 'tracked') {
        await scenaClient.trackMangaSeries({ url: readerUrl, title: readerTitle, tracked: next });
        setNotice(next ? 'Serie aggiunta a «Serie seguite».' : 'Serie rimossa da «Serie seguite».');
      } else if (next) {
        await scenaClient.saveMangaChapterBookmark({ url: readerUrl, title: readerTitle });
        setNotice('Capitolo salvato in «Da iniziare».');
      } else {
        await scenaClient.removeMangaChapterBookmarkByUrl(readerUrl);
        setNotice('Capitolo rimosso da «Da iniziare».');
      }
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
    } catch (err) {
      setPageStatus(prev);
      setNotice(err instanceof Error ? err.message : 'Errore di salvataggio.');
    } finally {
      setToggleBusy(false);
    }
  };

  const handleSearchCanonical = async (siteSeriesId: string, initialQuery: string, isMandatory = false) => {
    setLinkingSiteSeriesId(siteSeriesId);
    setMandatoryLink(isMandatory);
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
      setMandatoryLink(false);
      setMetaResults([]);
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice(`Serie collegata a "${match.title}" (${match.provider}): il progresso ora è unificato tra i siti.`);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore collegamento canonico.');
    }
  };

  const switchTab = async (t: MangaTab) => {
    if (readerOpen && t !== 'sites') {
      returnTabRef.current = t;
      await closeBrowser();
    }
    setOpenCardMenuId('');
    setActiveTab(t);
  };

  // --- Dati derivati ---
  const ov = overviewQuery.data;
  useEffect(() => {
    const lib = ov?.library;
    if (!lib) return;
    const curIds = new Set(lib.map((e) => e.series.id));
    if (seenFollowedIdsRef.current === null) {
      seenFollowedIdsRef.current = curIds;
      return;
    }
    const prev = seenFollowedIdsRef.current;
    const newlyAdded = lib.find(
      (e) => !prev.has(e.series.id) && !e.series.mu_id && e.site_series?.[0]
    );
    seenFollowedIdsRef.current = curIds;
    if (newlyAdded && newlyAdded.site_series?.[0]) {
      setActiveTab('ongoing');
      void handleSearchCanonical(newlyAdded.site_series[0].id, newlyAdded.series.title, true);
    }
  }, [ov?.library]);
  const qNorm = searchQuery.trim().toLowerCase();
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

  const positionText = (x: {
    reading_mode?: string;
    page_num?: number;
    total_pages?: number;
    img_index: number;
    scroll_ratio?: number;
  }) =>
    x.reading_mode === 'paged' && x.page_num
      ? `pag. ${x.page_num}${x.total_pages ? ` di ${x.total_pages}` : ''}`
      : x.img_index > 0 || (x.scroll_ratio && x.scroll_ratio > 0.02)
        ? `immagine ${x.img_index + 1}`
        : 'inizio capitolo';

  const navItems: Array<{ id: MangaTab; icon: ReactNode; label: string; count: number; badge?: string }> = [
    {
      id: 'ongoing',
      icon: <Star size={18} />,
      label: 'Serie seguite',
      count: followedCount,
      badge: newChaptersCount > 0 ? `${newChaptersCount} con novità` : undefined,
    },
    { id: 'library', icon: <Bookmark size={18} />, label: 'Da iniziare', count: savedCount },
    { id: 'history', icon: <Clock size={18} />, label: 'Cronologia', count: historyCount },
    { id: 'sites', icon: <Globe size={18} />, label: 'Siti', count: enabledSites.length },
  ];

  const renderThumb = (title: string, coverUrl?: string) => (
    <div className={styles.thumb} style={!coverUrl ? { ['--m-g' as string]: coverGradient(title) } : undefined}>
      {coverUrl ? <img src={coverUrl} alt="" loading="lazy" /> : <i>{monogram(title)}</i>}
    </div>
  );

  if (storeQuery.isSuccess && !isMangaInstalled) {
    return (
      <div className={styles.page}>
        <div className={styles.main}>
          <div className={styles.empty}>
            <b>Manga non installata</b>
            <p>Scarica l&apos;app Manga dallo Store di SCENA per attivare il reader e il tracking.</p>
            <button type="button" className={styles.btn} onClick={() => navigate('/store')}>
              Apri Store
            </button>
          </div>
        </div>
      </div>
    );
  }

  // Modalità reader desktop Electron a tutto spazio
  if (activeTab === 'sites' && readerOpen && isElectron) {
    return (
      <div className={styles.page}>
        {notice ? (
          <div className={styles.notice} style={{ margin: '10px 16px 0' }}>
            <Link2 size={18} className={styles.noticeIcon} />
            <span className={styles.noticeText}>{notice}</span>
            <button type="button" className={styles.noticeClose} aria-label="Chiudi avviso" onClick={() => setNotice('')}>
              <X size={16} />
            </button>
          </div>
        ) : null}
        <div className={styles.readerShell}>
          <div className={styles.readerToolbar}>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
              disabled={!canGoBack}
              onClick={() => window.scena?.manga?.navigate({ action: 'back' })}
              title="Indietro"
            >
              <ArrowLeft size={14} />
            </button>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
              disabled={!canGoForward}
              onClick={() => window.scena?.manga?.navigate({ action: 'forward' })}
              title="Avanti"
            >
              <ArrowRight size={14} />
            </button>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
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

            <button
              type="button"
              className={`${styles.btn} ${styles.btnSm} ${pageStatus.tracked ? styles.btnToggleOn : styles.btnGhost}`}
              aria-pressed={pageStatus.tracked}
              disabled={toggleBusy}
              onClick={() => void togglePage('tracked')}
            >
              <Star size={14} fill={pageStatus.tracked ? 'currentColor' : 'none'} />
              <span>{pageStatus.tracked ? 'Seguita' : 'Segui serie'}</span>
            </button>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnSm} ${pageStatus.bookmarked ? styles.btnToggleOn : styles.btnGhost}`}
              aria-pressed={pageStatus.bookmarked}
              disabled={toggleBusy}
              onClick={() => void togglePage('bookmarked')}
            >
              <Bookmark size={14} fill={pageStatus.bookmarked ? 'currentColor' : 'none'} />
              <span>{pageStatus.bookmarked ? 'Salvato' : 'Salva capitolo'}</span>
            </button>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
              onClick={handleToggleBrowserFullscreen}
              title={isBrowserFullscreen ? 'Esci da schermo intero' : 'Schermo intero'}
            >
              {isBrowserFullscreen ? <Minimize size={14} /> : <Maximize size={14} />}
              <span>{isBrowserFullscreen ? 'Riduci' : 'Schermo intero'}</span>
            </button>
            <button
              type="button"
              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
              onClick={closeBrowser}
              title="Chiudi reader"
            >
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
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.top}>
        <div className={styles.brand}>
          <div className={styles.logo} aria-hidden="true">
            <BookOpen size={17} />
          </div>
          <span>Manga</span>
        </div>
        <label className={styles.search}>
          <Search size={17} style={{ color: 'var(--m-muted)', flex: 'none' }} />
          <input
            ref={searchInputRef}
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Cerca nella tua libreria, cronologia o siti…"
            aria-label="Cerca nella libreria Manga"
          />
          {searchQuery ? (
            <button
              type="button"
              className={styles.searchClear}
              aria-label="Pulisci ricerca"
              onClick={() => setSearchQuery('')}
            >
              <X size={14} />
            </button>
          ) : null}
        </label>
        <div className={styles.topRight} />
      </header>

      <main className={styles.main}>
        <h1 className={styles.h1}>Manga, Manhwa &amp; Manhua</h1>

        <div className={styles.tabs} role="tablist" aria-label="Sezioni Manga">
          {navItems.map((n) => (
            <button
              key={n.id}
              type="button"
              role="tab"
              aria-selected={activeTab === n.id}
              className={styles.tab}
              onClick={() => void switchTab(n.id)}
            >
              {n.icon}
              <span className={styles.tabLabel}>{n.label}</span>
              {n.badge ? <span className={styles.tabFlag}>{n.badge}</span> : null}
              <span className={styles.tabCount}>{n.count}</span>
            </button>
          ))}
        </div>

        {notice ? (
          <div className={styles.notice} role="status">
            <Link2 size={18} className={styles.noticeIcon} />
            <span className={styles.noticeText}>{notice}</span>
            <button type="button" className={styles.noticeClose} aria-label="Chiudi avviso" onClick={() => setNotice('')}>
              <X size={16} />
            </button>
          </div>
        ) : null}

        {/* TAB 1: SERIE SEGUITE */}
        {activeTab === 'ongoing' ? (
          <>
            {continueReading.length > 0 && ongoingFilterChip === 'all' && !qNorm ? (
              <section className={styles.section}>
                <div className={styles.secHead}>
                  <h2 className={styles.h2}>Continua a leggere</h2>
                </div>
                <div className={styles.resume}>
                  {continueReading.map((h) => {
                    const cov = coverBySeries.get(h.series_id);
                    return (
                      <div key={h.url} className={styles.rc}>
                        {renderThumb(h.series_title || 'Manga', cov)}
                        <div className={styles.rcInfo}>
                          <b title={h.series_title}>{h.series_title}</b>
                          <span>
                            {h.chapter_text ? `Cap. ${h.chapter_text} · ` : ''}
                            {positionText(h)}
                          </span>
                        </div>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnSm}`}
                          onClick={() => void openUrlInBrowser(h.url)}
                        >
                          Riprendi
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : null}

            <section className={styles.section}>
              <div className={styles.secHead}>
                <div>
                  <h2 className={styles.h2}>Serie seguite</h2>
                  <div className={styles.sub}>
                    Ultimo controllo:{' '}
                    <strong>
                      {ov?.last_release_check_at
                        ? new Date(ov.last_release_check_at).toLocaleTimeString('it-IT', {
                            hour: '2-digit',
                            minute: '2-digit',
                          })
                        : 'mai eseguito'}
                    </strong>
                  </div>
                </div>
                <div className={styles.tools}>
                  <select
                    className={`${styles.btn} ${styles.btnGhost} ${styles.scopeSelect}`}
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
                    className={`${styles.btn} ${checkingReleases ? styles.spin : ''}`}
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
                    <RefreshCw size={16} />
                    <span>{checkingReleases ? 'Controllo…' : 'Controlla novità'}</span>
                  </button>
                </div>
              </div>

              {(() => {
                const ongoingList = ov?.ongoing_series || [];
                const completedList = ov?.completed_series || [];
                const itCount = ongoingList.filter(
                  (e) =>
                    e.release_info?.source_scope === 'local' ||
                    e.library.preferred_lang === 'it' ||
                    e.site_series.some((s) => s.site_id === 'mangaunion')
                ).length;
                const enCount = ongoingList.filter(
                  (e) =>
                    e.release_info?.source_scope === 'global' ||
                    e.library.preferred_lang === 'en' ||
                    e.site_series.some((s) => s.site_id !== 'mangaunion')
                ).length;

                const filterButtons: Array<['all' | 'it' | 'en' | 'completed', string]> = [
                  ['all', `Tutte (${ongoingList.length})${newChaptersCount > 0 ? ` · ${newChaptersCount} con novità` : ''}`],
                  ['it', `ITA (MangaUnion) · ${itCount}`],
                  ['en', `EN / Globale (MU) · ${enCount}`],
                  ['completed', `Completate (${completedList.length})`],
                ];

                const baseList = ongoingFilterChip === 'completed' ? completedList : ongoingList;
                const visible = baseList.filter((entry) => {
                  if (qNorm && !entry.series.title.toLowerCase().includes(qNorm)) return false;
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

                const ordered =
                  ongoingFilterChip === 'completed'
                    ? visible
                    : [
                        ...visible.filter((e) => Boolean(e.release_info?.has_new_chapters)),
                        ...visible.filter((e) => !e.release_info?.has_new_chapters),
                      ];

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

                  const readingSiteUrl =
                    (progressNum > lastReadNum ? entry.progress?.url : entry.last_read?.url) ||
                    entry.last_read?.url ||
                    entry.progress?.url ||
                    firstSiteSeries?.url ||
                    '';
                  const isMangaUnionUrl = Boolean(
                    rel?.next_unread_chapter_url && /mangaunion\./i.test(rel.next_unread_chapter_url)
                  );
                  const continueUrl =
                    !isGlobalScope && rel?.has_new_chapters && isMangaUnionUrl
                      ? rel.next_unread_chapter_url!
                      : readingSiteUrl;
                  const continueCap =
                    !isGlobalScope && rel?.has_new_chapters
                      ? rel.next_unread_chapter_text || rel.latest_chapter_text
                      : readCap;
                  const latestUrl = rel?.latest_chapter_url || '';

                  const readNum = Math.max(0, lastReadNum, progressNum);
                  const latestNum = rel?.latest_chapter_num || 0;
                  const hasKnownTotal = latestNum > 0;
                  const pct = hasKnownTotal && readNum > 0 ? Math.min(100, Math.round((readNum / latestNum) * 100)) : 0;
                  const isDone = hasKnownTotal && !rel?.has_new_chapters && readNum >= latestNum;
                  const hasNew = Boolean(rel?.has_new_chapters);

                  const prefLang = entry.library.preferred_lang || 'auto';
                  const langLabel =
                    prefLang === 'it' ? 'ITA' : prefLang === 'en' ? 'EN' : prefLang === 'all' ? 'TUTTE' : isGlobalScope ? 'EN' : 'ITA';

                  const menuOpen = openCardMenuId === entry.series.id;
                  const muCandidates = rel?.mu_candidates || [];
                  const showMuPicker =
                    muPickerSeriesId === entry.series.id || (checkState === 'match_uncertain' && muCandidates.length > 0);
                  const showLinkBox = Boolean(firstSiteSeries && linkingSiteSeriesId === firstSiteSeries.id);

                  const saveProgress = async () => {
                    if (progressBusy || !/\d/.test(progressDraft)) return;
                    setProgressBusy(true);
                    try {
                      const res = await scenaClient.setMangaSeriesProgress(entry.series.id, progressDraft.trim());
                      queryClient.setQueryData(['manga', 'overview'], res.overview);
                      setOpenCardMenuId('');
                      setNotice(`${entry.series.title}: segnato fino al cap. ${res.chapter_text}.`);
                      scenaClient
                        .checkMangaNewChapters(entry.series.id, 'all')
                        .then((r) => queryClient.setQueryData(['manga', 'overview'], r.overview))
                        .catch(() => {});
                    } catch (err) {
                      setNotice(err instanceof Error ? err.message : 'Impossibile salvare il capitolo.');
                    } finally {
                      setProgressBusy(false);
                    }
                  };

                  return (
                    <Fragment key={entry.series.id}>
                      <article className={`${styles.card} ${hasNew ? styles.cardHasNew : ''}`}>
                        <div className={styles.cover}>
                          <button
                            type="button"
                            className={styles.coverBtn}
                            aria-label={
                              entry.series.cover_url
                                ? `Ingrandisci copertina di ${entry.series.title}`
                                : `Apri ${entry.series.title}`
                            }
                            onClick={() => {
                              if (entry.series.cover_url) setZoomedCover({ url: entry.series.cover_url, title: entry.series.title });
                              else if (continueUrl) void openUrlInBrowser(continueUrl);
                            }}
                          >
                            {renderThumb(entry.series.title, entry.series.cover_url)}
                          </button>
                          {hasNew && unreadCnt > 0 ? (
                            <span
                              className={styles.badge}
                              title={
                                isGlobalScope
                                  ? 'Uscito globalmente su MangaUpdates (potrebbe non essere ancora sul tuo sito)'
                                  : 'Nuovi capitoli disponibili su MangaUnion'
                              }
                            >
                              {unreadCnt} {unreadCnt === 1 ? 'nuovo' : 'nuovi'}
                            </span>
                          ) : null}
                          <span className={styles.lang}>{langLabel}</span>
                        </div>

                        <div className={styles.body}>
                          <h3 title={entry.series.title}>{entry.series.title}</h3>
                          <div className={styles.status}>
                            <span className={styles.tag}>
                              {readCap === '—' ? 'Non iniziata' : `Letto cap. ${readCap}`}
                            </span>
                            {checkState === 'never_checked' ? (
                              <span className={styles.tag}>Mai controllata</span>
                            ) : checkState === 'needs_verification' ? (
                              <span className={`${styles.tag} ${styles.tagNew}`}>Verifica Cloudflare</span>
                            ) : checkState === 'match_uncertain' ? (
                              <span className={`${styles.tag} ${styles.tagNew}`}>Match MU incerto</span>
                            ) : checkState === 'source_error' ? (
                              <span className={styles.tag} title={rel?.error_message || undefined}>
                                Errore fonte
                              </span>
                            ) : hasNew ? (
                              <span className={`${styles.tag} ${styles.tagNew}`}>
                                {isGlobalScope ? 'Uscito' : 'Disponibile'} cap. {rel?.latest_chapter_text || '?'}
                                {unreadCnt > 0 ? ` · ancora ${unreadCnt} da leggere` : ''}
                              </span>
                            ) : (
                              <span className={`${styles.tag} ${styles.tagOk}`}>In pari</span>
                            )}
                          </div>

                          <div className={styles.prog}>
                            <div
                              className={`${styles.bar} ${!hasKnownTotal ? styles.barUnk : isDone ? styles.barDone : ''}`}
                              role="progressbar"
                              aria-valuenow={pct}
                              aria-valuemin={0}
                              aria-valuemax={100}
                            >
                              <div style={{ width: `${hasKnownTotal ? pct : 100}%` }} />
                            </div>
                            <div className={styles.meta}>
                              <span>{hasKnownTotal ? `${pct}% completato` : 'Progresso non disponibile'}</span>
                              <span>
                                {hasKnownTotal
                                  ? `Cap. ${readCap === '—' ? 0 : readCap} / ${rel?.latest_chapter_text || latestNum}`
                                  : readCap !== '—'
                                    ? `Cap. ${readCap}`
                                    : 'Da iniziare'}
                              </span>
                            </div>

                            <div className={styles.actions}>
                              {continueUrl ? (
                                <button
                                  type="button"
                                  className={styles.btn}
                                  onClick={() => void openUrlInBrowser(continueUrl)}
                                >
                                  <BookOpen size={16} />
                                  <span>{continueCap !== '—' ? `Riprendi · cap. ${continueCap}` : 'Apri serie'}</span>
                                </button>
                              ) : null}
                              <button
                                type="button"
                                className={styles.more}
                                title="Altre azioni"
                                aria-label={`Altre azioni per ${entry.series.title}`}
                                aria-expanded={menuOpen}
                                aria-haspopup="true"
                                data-card-menu-btn
                                onClick={(e) => {
                                  if (menuOpen) {
                                    setOpenCardMenuId('');
                                    return;
                                  }
                                  const r = e.currentTarget.getBoundingClientRect();
                                  const W = 268;
                                  const EST = 280;
                                  const left = Math.max(8, Math.min(window.innerWidth - W - 8, r.right - W));
                                  const above = r.top >= EST || r.top > window.innerHeight - r.bottom;
                                  setMenuPos(
                                    above
                                      ? { left, bottom: window.innerHeight - r.top + 8, maxH: Math.max(180, r.top - 16) }
                                      : {
                                          left,
                                          top: r.bottom + 8,
                                          maxH: Math.max(180, window.innerHeight - r.bottom - 16),
                                        }
                                  );
                                  setProgressDraft(readCap !== '—' ? String(readCap) : '');
                                  setOpenCardMenuId(entry.series.id);
                                }}
                              >
                                <MoreHorizontal size={18} />
                              </button>

                              {menuOpen ? (
                                <div
                                  className={styles.cardMenu}
                                  data-card-menu
                                  role="menu"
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
                                      className={styles.menuBtnPrimary}
                                      disabled={progressBusy || !/\d/.test(progressDraft)}
                                      onClick={() => void saveProgress()}
                                    >
                                      Salva
                                    </button>
                                  </div>

                                  {(latestUrl && rel?.latest_chapter_text) || hasNew ? (
                                    <div className={styles.menuRow}>
                                      {latestUrl && rel?.latest_chapter_text ? (
                                        <button
                                          type="button"
                                          title={
                                            isGlobalScope
                                              ? `Apri scheda MU (cap. ${rel.latest_chapter_text})`
                                              : `Vai all'ultimo (cap. ${rel.latest_chapter_text})`
                                          }
                                          onClick={() => {
                                            setOpenCardMenuId('');
                                            void openUrlInBrowser(latestUrl);
                                          }}
                                        >
                                          {isGlobalScope
                                            ? `Scheda MU · ${rel.latest_chapter_text}`
                                            : `Ultimo · cap. ${rel.latest_chapter_text}`}
                                        </button>
                                      ) : null}
                                      {hasNew ? (
                                        <button
                                          type="button"
                                          title="Segna tutti i capitoli come letti"
                                          onClick={async () => {
                                            const res = await scenaClient.markMangaSeriesRead(entry.series.id);
                                            queryClient.setQueryData(['manga', 'overview'], res.overview);
                                            setOpenCardMenuId('');
                                          }}
                                        >
                                          Segna come letta
                                        </button>
                                      ) : null}
                                    </div>
                                  ) : null}

                                  <div className={styles.menuRow}>
                                    <span className={styles.menuLabel}>Lingua</span>
                                    {(['auto', 'it', 'en', 'all'] as const).map((m) => (
                                      <button
                                        key={m}
                                        type="button"
                                        className={prefLang === m ? styles.menuBtnPrimary : ''}
                                        onClick={async () => {
                                          await scenaClient.setMangaSeriesStatus({
                                            series_id: entry.series.id,
                                            preferred_lang: m,
                                          });
                                          queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                                        }}
                                      >
                                        {m === 'auto' ? 'Auto' : m === 'it' ? 'ITA' : m === 'en' ? 'EN' : 'Tutte'}
                                      </button>
                                    ))}
                                  </div>

                                  <div className={styles.menuRow}>
                                    <span className={styles.menuLabel}>Fonti</span>
                                    {firstSiteSeries ? (
                                      <button
                                        type="button"
                                        title="Collega API (AniList / MangaUpdates / MangaDex)"
                                        onClick={() => {
                                          setOpenCardMenuId('');
                                          void handleSearchCanonical(firstSiteSeries.id, entry.series.title, false);
                                        }}
                                      >
                                        <Link2 size={12} />
                                        <span>Collega API</span>
                                      </button>
                                    ) : null}
                                  </div>

                                  <div className={`${styles.menuRow} ${styles.menuSep}`}>
                                    <button
                                      type="button"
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
                                      className={styles.menuDanger}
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
                          </div>
                        </div>
                      </article>

                      {showMuPicker ? (
                        <div className={styles.matchBox}>
                          <div className={styles.matchHeader}>
                            <strong>Seleziona il match MangaUpdates corretto per «{entry.series.title}»:</strong>
                            <button
                              type="button"
                              className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                              onClick={() => setMuPickerSeriesId('')}
                            >
                              Chiudi
                            </button>
                          </div>
                          {(muCandidates.length > 0
                            ? muCandidates.map((c) => ({
                                mu_id: c.mu_id,
                                title: c.title,
                                latest_chapter: c.latest_chapter,
                                cover_url: c.cover_url || '',
                              }))
                            : metaResults.map((m) => ({
                                mu_id: String(m.mu_id || ''),
                                title: m.title,
                                latest_chapter: m.latest_chapter,
                                cover_url: m.cover_url || '',
                              }))
                          )
                            .filter((c) => Boolean(c.mu_id))
                            .slice(0, 3)
                            .map((cand) => (
                              <div key={cand.mu_id} className={styles.matchCard}>
                                <div>
                                  <b>{cand.title}</b>
                                  <div className={styles.sub}>
                                    MU #{cand.mu_id}
                                    {cand.latest_chapter ? ` · Ultimo cap.: ${cand.latest_chapter}` : ''}
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  className={`${styles.btn} ${styles.btnSm}`}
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
                        <div className={styles.matchBox}>
                          {mandatoryLink ? (
                            <div className={styles.matchHeader}>
                              <strong>Nuova serie aggiunta: seleziona il manga corrispondente per completare il collegamento.</strong>
                            </div>
                          ) : null}
                          <div className={styles.tools}>
                            <input
                              type="text"
                              className={styles.urlInput}
                              value={metaSearchQuery}
                              onChange={(e) => setMetaSearchQuery(e.target.value)}
                              placeholder="Cerca su AniList / MangaUpdates / MangaDex…"
                            />
                            <button
                              type="button"
                              className={`${styles.btn} ${styles.btnSm}`}
                              disabled={metaBusy}
                              onClick={() => void handleSearchCanonical(firstSiteSeries.id, metaSearchQuery, mandatoryLink)}
                            >
                              {metaBusy ? 'Ricerca…' : 'Cerca'}
                            </button>
                            {!mandatoryLink ? (
                              <button
                                type="button"
                                className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                                onClick={() => setLinkingSiteSeriesId('')}
                              >
                                Chiudi
                              </button>
                            ) : null}
                          </div>
                          {metaResults.map((m) => (
                            <div key={m.canonical_id} className={styles.matchCard}>
                              <div>
                                <b>{m.title}</b>
                                <div className={styles.sub}>
                                  Provider: {m.provider} · ID: {m.canonical_id}
                                  {m.latest_chapter ? ` · Ultimo cap.: ${m.latest_chapter}` : ''}
                                </div>
                              </div>
                              <button
                                type="button"
                                className={`${styles.btn} ${styles.btnSm}`}
                                onClick={() => void handleConfirmCanonicalLink(m)}
                              >
                                Conferma match
                              </button>
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </Fragment>
                  );
                };

                return (
                  <>
                    <div className={styles.chips}>
                      {filterButtons.map(([cid, label]) => (
                        <button
                          key={cid}
                          type="button"
                          className={styles.chip}
                          aria-pressed={ongoingFilterChip === cid}
                          onClick={() => setOngoingFilterChip(cid)}
                        >
                          {label}
                        </button>
                      ))}
                    </div>

                    <div className={styles.grid}>
                      {ordered.length > 0 ? (
                        ordered.map(renderSeriesCard)
                      ) : (
                        <div className={styles.empty}>
                          <b>
                            {qNorm
                              ? 'Nessuna serie trovata'
                              : ongoingFilterChip === 'all'
                                ? 'Non stai ancora seguendo nessuna serie'
                                : 'Nessuna serie in questo filtro'}
                          </b>
                          <p>
                            Apri Comix, AsuraScans o MangaUnion, entra in una serie e attiva <strong>Segui serie</strong>.
                          </p>
                          <button type="button" className={styles.btn} onClick={() => void switchTab('sites')}>
                            <Globe size={16} />
                            <span>Scegli un sito</span>
                          </button>
                        </div>
                      )}

                      {ongoingFilterChip !== 'completed' ? (
                        <button type="button" className={styles.add} onClick={() => void switchTab('sites')}>
                          <b>
                            <Globe size={20} />
                            Segui una nuova serie
                          </b>
                          <span>Apri un sito e aggiungi la serie alla libreria</span>
                        </button>
                      ) : null}
                    </div>
                  </>
                );
              })()}
            </section>
          </>
        ) : null}

        {/* TAB 2: DA INIZIARE (capitoli salvati) */}
        {activeTab === 'library' ? (
          <section className={styles.section}>
            <div className={styles.secHead}>
              <div>
                <h2 className={styles.h2}>Da iniziare ({savedCount})</h2>
                <div className={styles.sub}>
                  Capitoli salvati con la posizione raggiunta. Usa <strong>Salva capitolo</strong> dal reader per aggiungerli o rimuoverli.
                </div>
              </div>
            </div>

            {(() => {
              const bms = (ov?.chapter_bookmarks || []).filter(
                (bm) => !qNorm || `${bm.series_title} ${bm.title} ${bm.site_name}`.toLowerCase().includes(qNorm)
              );
              if (bms.length === 0) {
                return (
                  <div className={styles.empty}>
                    <b>{qNorm ? 'Nessun capitolo salvato corrisponde alla ricerca' : 'Nessuna serie da iniziare'}</b>
                    <p>Salva una serie o un capitolo mentre navighi nei siti e lo ritroverai qui.</p>
                    <button type="button" className={styles.btn} onClick={() => void switchTab('sites')}>
                      Scegli un sito
                    </button>
                  </div>
                );
              }
              return (
                <div className={styles.list}>
                  {bms.map((bm) => {
                    const cov = coverBySeries.get(bm.series_id);
                    const savedOn = bm.created_at
                      ? new Date(bm.created_at).toLocaleDateString('it-IT', { day: 'numeric', month: 'short' })
                      : '';
                    const posExtra =
                      bm.scroll_ratio && bm.scroll_ratio > 0.02 ? ` (${Math.round(bm.scroll_ratio * 100)}%)` : '';
                    return (
                      <div key={bm.id} className={styles.row}>
                        {renderThumb(bm.series_title || bm.title, cov)}
                        <div className={styles.rowText}>
                          <b>{bm.series_title || bm.title}</b>
                          <span>
                            {bm.chapter_num >= 0 ? `Cap. ${bm.chapter_text} · ` : ''}
                            {positionText(bm)}
                            {posExtra} · {bm.site_name}
                          </span>
                        </div>
                        {savedOn ? <span className={styles.rowTime}>{savedOn}</span> : null}
                        <div className={styles.rowActions}>
                          <button
                            type="button"
                            className={`${styles.btn} ${styles.btnSm}`}
                            onClick={() => void openUrlInBrowser(bm.url)}
                          >
                            <BookOpen size={14} />
                            <span>Riprendi</span>
                          </button>
                          <button
                            type="button"
                            className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                            title="Rimuovi dai salvati"
                            aria-label={`Rimuovi ${bm.title}`}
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
              );
            })()}
          </section>
        ) : null}

        {/* TAB 3: CRONOLOGIA */}
        {activeTab === 'history' ? (
          <section className={styles.section}>
            <div className={styles.secHead}>
              <div>
                <h2 className={styles.h2}>Cronologia ({historyCount})</h2>
                <div className={styles.sub}>Tutte le letture recenti con avanzamento salvato.</div>
              </div>
              {historyCount > 0 ? (
                <button
                  type="button"
                  className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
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

            {ov?.history_enabled === false ? (
              <div className={styles.notice} style={{ marginBottom: 14 }}>
                <span className={styles.noticeText}>
                  La registrazione della cronologia Manga è disattivata in Impostazioni → Cronologia &amp; Download.
                </span>
                <button
                  type="button"
                  className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                  onClick={() => navigate('/settings')}
                >
                  Impostazioni
                </button>
              </div>
            ) : null}

            {(() => {
              const histItems = (ov?.history || []).filter(
                (h) => !qNorm || `${h.series_title} ${h.site_name} ${h.chapter_text}`.toLowerCase().includes(qNorm)
              );
              if (histItems.length === 0) {
                return (
                  <div className={styles.empty}>
                    <b>Nessuna lettura registrata</b>
                    <p>
                      Le visite compaiono automaticamente dopo {ov?.thresholds?.history_delay_sec ?? 8}s o alla chiusura del reader.
                    </p>
                  </div>
                );
              }
              return (
                <div className={styles.list}>
                  {histItems.map((h) => (
                    <div key={h.url} className={styles.row}>
                      {renderThumb(h.series_title || 'Manga', coverBySeries.get(h.series_id))}
                      <div className={styles.rowText}>
                        <b>
                          {h.series_title}
                          {h.chapter_text ? ` · Cap. ${h.chapter_text}` : ''}
                        </b>
                        <span>
                          {h.site_name} · Avanzamento {Math.round((h.ratio || 0) * 100)}% ·{' '}
                          {h.reading_mode === 'paged' && h.page_num
                            ? `Pag. ${h.page_num}${h.total_pages ? `/${h.total_pages}` : ''}`
                            : `Img #${h.img_index + 1}`}
                        </span>
                      </div>
                      <span className={styles.rowTime}>
                        {new Date(h.visited_at).toLocaleString('it-IT', {
                          day: '2-digit',
                          month: '2-digit',
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                      </span>
                      <div className={styles.rowActions}>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnSm}`}
                          onClick={() => void openUrlInBrowser(h.url)}
                        >
                          <BookOpen size={14} />
                          <span>Riprendi</span>
                        </button>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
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
                  ))}
                </div>
              );
            })()}
          </section>
        ) : null}

        {/* TAB 4: SITI COLLEGATI */}
        {activeTab === 'sites' ? (
          <section className={styles.section}>
            <div className={styles.secHead}>
              <div>
                <h2 className={styles.h2}>Siti collegati</h2>
                <div className={styles.sub}>Apri un sito nel browser isolato per leggere con tracking automatico.</div>
              </div>
              {!addSiteOpen ? (
                <button type="button" className={`${styles.btn} ${styles.btnSm}`} onClick={() => setAddSiteOpen(true)}>
                  <Plus size={15} />
                  <span>Aggiungi un sito</span>
                </button>
              ) : null}
            </div>

            <div className={styles.list}>
              {addSiteOpen ? (
                <form
                  className={styles.addSiteForm}
                  onSubmit={(e) => {
                    e.preventDefault();
                    void handleAddSite();
                  }}
                >
                  <div>
                    <b>Nuovo sito di lettura</b>
                    <div className={styles.sub}>
                      Funziona con i siti che hanno indirizzi tipo <code>/manga/titolo/chapter-12</code>.
                    </div>
                  </div>
                  <div className={styles.tools}>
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
                  </div>
                  <div className={styles.tools}>
                    <button
                      type="submit"
                      className={`${styles.btn} ${styles.btnSm}`}
                      disabled={siteBusy || !newSiteUrl.trim()}
                    >
                      <Plus size={14} />
                      <span>{siteBusy ? 'Salvo…' : 'Aggiungi'}</span>
                    </button>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                      onClick={() => setAddSiteOpen(false)}
                    >
                      Annulla
                    </button>
                  </div>
                </form>
              ) : null}

              {enabledSites
                .filter((s) => !qNorm || `${s.name} ${s.domain} ${s.description || ''}`.toLowerCase().includes(qNorm))
                .map((site: IMangaSiteEntry) => (
                  <div key={site.id} className={styles.row}>
                    {renderThumb(site.name)}
                    <div className={styles.rowText}>
                      <b>
                        {site.name} <span style={{ fontWeight: 500, opacity: 0.65, fontSize: 13 }}>· {site.domain}</span>
                      </b>
                      <span>{site.description || site.base_url}</span>
                    </div>
                    <div className={styles.rowActions}>
                      <button
                        type="button"
                        className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                        onClick={() => void openUrlInBrowser(site.base_url)}
                      >
                        <ExternalLink size={14} />
                        <span>Apri sito</span>
                      </button>
                      {(site as IMangaSiteEntry & { custom?: boolean }).custom ? (
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnGhost} ${styles.btnSm}`}
                          disabled={siteBusy}
                          title={`Rimuovi ${site.name}`}
                          aria-label={`Rimuovi ${site.name}`}
                          onClick={() => void handleRemoveSite(site)}
                        >
                          <Trash2 size={14} />
                        </button>
                      ) : null}
                    </div>
                  </div>
                ))}
            </div>
          </section>
        ) : null}
      </main>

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
