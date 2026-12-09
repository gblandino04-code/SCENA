import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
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
  X,, Maximize, Minimize } from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IMangaMetadataMatch, IMangaSiteEntry } from '@/shared/types/scena.types';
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

export function MangaPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const storeQuery = useStoreOverview();
  const isMangaInstalled = Boolean(
    storeQuery.data?.installed?.some((m) => m.id === 'manga' || m.ui_page === 'manga')
  );
  const [activeTab, setActiveTab] = useState<MangaTab>('sites');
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
  const [ongoingFilterChip, setOngoingFilterChip] = useState<'all' | 'new' | 'it' | 'en' | 'completed'>('all');
  const [checkScope, setCheckScope] = useState<'all' | 'it' | 'global'>('all');
  const [openCardMenuId, setOpenCardMenuId] = useState('');
  const [openSourcePickerId, setOpenSourcePickerId] = useState('');
  const [muPickerSeriesId, setMuPickerSeriesId] = useState('');
  const [zoomedCover, setZoomedCover] = useState<{ url: string; title: string } | null>(null);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const isElectron = Boolean(window.scena?.manga?.open);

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

    bindListener('mangaReaderEvent', async (data) => {
      if (!active) return;
      try {
        const parsed = JSON.parse(String(data?.payload || '{}'));
        if (parsed && parsed.url) {
          await scenaClient.reportMangaEvent(parsed);
          queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
        }
      } catch { }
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
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      queryClient.invalidateQueries({ queryKey: ['watch-history'] });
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
    await window.scena?.manga?.close?.().catch(() => { });
    queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
  };

  const handleTrackCurrentSeries = async () => {
    if (!readerUrl) return;
    try {
      await scenaClient.trackMangaSeries({ url: readerUrl, title: readerTitle, tracked: true });
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice('Serie aggiunta in Tracking: i capitoli letti (≥85% + ≥25s) aggiorneranno automaticamente il capitolo più alto.');
    } catch (err) {
      setNotice(err instanceof Error ? err.message : 'Errore salvataggio serie.');
    }
  };

  const handleSaveChapterBookmark = async () => {
    if (!readerUrl) return;
    try {
      const res = await scenaClient.saveMangaChapterBookmark({ url: readerUrl, title: readerTitle });
      queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      setNotice(`Capitolo salvato nei segnalibri globali: ${res.bookmark.title}`);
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
      await closeBrowser();
    }
    setActiveTab(t);
  };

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
            Browser isolato (cookie separati), tracking automatico (soglia{' '}
            {Math.round((overviewQuery.data?.thresholds?.read_scroll_ratio ?? 0.85) * 100)}% +{' '}
            {overviewQuery.data?.thresholds?.read_dwell_sec ?? 25}s), ripresa per immagine e segnalibri unificati cross-sito.
          </p>
        </div>

        <div className={styles.tabs}>
          <button
            type="button"
            className={`${styles.tabBtn} ${activeTab === 'sites' ? styles.tabBtnActive : ''}`}
            onClick={() => void switchTab('sites')}
          >
            <Globe size={15} />
            <span>Siti ({enabledSites.length})</span>
          </button>
          <button
            type="button"
            className={`${styles.tabBtn} ${activeTab === 'ongoing' ? styles.tabBtnActive : ''}`}
            onClick={() => void switchTab('ongoing')}
          >
            <Star size={15} />
            <span>
              In Corso ({overviewQuery.data?.ongoing_series?.length ?? overviewQuery.data?.library.length ?? 0})
              {(overviewQuery.data?.new_chapters_count || 0) > 0 ? ` · +${overviewQuery.data?.new_chapters_count} nuovi` : ''}
            </span>
          </button>
          <button
            type="button"
            className={`${styles.tabBtn} ${activeTab === 'library' ? styles.tabBtnActive : ''}`}
            onClick={() => void switchTab('library')}
          >
            <Bookmark size={15} />
            <span>
              Libreria &amp; Segnalibri ({(overviewQuery.data?.library.length || 0) + (overviewQuery.data?.chapter_bookmarks.length || 0)})
            </span>
          </button>
          <button
            type="button"
            className={`${styles.tabBtn} ${activeTab === 'history' ? styles.tabBtnActive : ''}`}
            onClick={() => void switchTab('history')}
          >
            <Clock size={15} />
            <span>Cronologia ({overviewQuery.data?.history.length || 0})</span>
          </button>
        </div>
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
                <span>Salva capitolo</span>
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
          </div>
        )
      ) : null}

      {/* TAB: SERIE IN CORSO & NUOVI CAPITOLI */}
      {activeTab === 'ongoing' ? (
        <div className={styles.listStack}>
          <div className={styles.itemRow} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
            <div className={styles.libraryRowHeader}>
              <div>
                <h3 style={{ margin: 0 }}>Serie In Corso</h3>
                <p className={styles.siteDesc} style={{ margin: '4px 0 0' }}>
                  Ultimo controllo:{' '}
                  <strong>
                    {overviewQuery.data?.last_release_check_at
                      ? new Date(overviewQuery.data.last_release_check_at).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' })
                      : 'mai eseguito'}
                  </strong>
                  {' · '}Badge pieno = disponibile su MangaUnion (ITA); badge bordato = uscito globalmente (MangaUpdates).
                </p>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <select
                  className={styles.urlInput}
                  style={{ width: 'auto', minWidth: 124, height: 34 }}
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
                  <span>{checkingReleases ? 'Controllo…' : 'Controlla'}</span>
                </button>
              </div>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              {(
                [
                  ['all', `Tutti (${overviewQuery.data?.ongoing_series?.length || 0})`],
                  ['new', `Con novità (${overviewQuery.data?.new_chapters_count || 0})`],
                  ['it', 'ITA (MangaUnion)'],
                  ['en', 'EN / Globale (MU)'],
                  ['completed', `Completati (${overviewQuery.data?.completed_series?.length || 0})`],
                ] as const
              ).map(([cid, label]) => (
                <button
                  key={cid}
                  type="button"
                  className={ongoingFilterChip === cid ? 'sc-btn-primary' : 'sc-btn-secondary'}
                  style={{ height: 28, padding: '0 10px', fontSize: 12 }}
                  onClick={() => setOngoingFilterChip(cid)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {(() => {
            const baseList =
              ongoingFilterChip === 'completed'
                ? (overviewQuery.data?.completed_series || [])
                : (overviewQuery.data?.ongoing_series || []);

            const visible = baseList.filter((entry) => {
              if (ongoingFilterChip === 'new') return Boolean(entry.release_info?.has_new_chapters);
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
                <p className={styles.siteDesc}>
                  Nessuna serie trovata in questa vista. Apri MangaUnion, Comix.to o AsuraScans e premi <strong>Segui serie</strong> per monitorare i nuovi capitoli.
                </p>
              );
            }

            return visible.map((entry) => {
              const rel = entry.release_info;
              const checkState = rel?.check_state || 'never_checked';
              const isGlobalScope = rel?.source_scope === 'global';
              const pubStatus = String(entry.library.publication_status || entry.series.publication_status || 'ongoing');
              const unreadCnt = rel?.unread_count || 0;
              const badgeTxt = unreadCnt > 9 ? '9+' : `+${unreadCnt}`;
              const readCap = entry.last_read?.chapter_text || entry.progress?.chapter_text || '—';
              const firstSiteSeries = entry.site_series[0];

              // Continua apre SEMPRE il sito manhwa/manga che stai leggendo (mai mangaupdates.com!)
              const readingSiteUrl = entry.last_read?.url || entry.progress?.url || firstSiteSeries?.url || '';
              const isMangaUnionUrl = Boolean(rel?.next_unread_chapter_url && /mangaunion\./i.test(rel.next_unread_chapter_url));
              const continueUrl = (!isGlobalScope && rel?.has_new_chapters && isMangaUnionUrl)
                ? rel.next_unread_chapter_url!
                : readingSiteUrl;
              const continueCap = (!isGlobalScope && rel?.has_new_chapters)
                ? (rel.next_unread_chapter_text || rel.latest_chapter_text)
                : readCap;
              const latestUrl = rel?.latest_chapter_url || '';

              const stateText =
                checkState === 'never_checked'
                  ? 'Mai controllato'
                  : checkState === 'needs_verification'
                    ? 'Serve verifica Cloudflare'
                    : checkState === 'match_uncertain'
                      ? 'Match MU incerto'
                      : checkState === 'source_error'
                        ? `Errore fonte${rel?.error_message ? `: ${rel.error_message}` : ''}`
                        : checkState === 'up_to_date'
                          ? '0 novità'
                          : isGlobalScope
                            ? `Uscito globalmente (Cap. ${rel?.latest_chapter_text || '?'})`
                            : `Disponibile (Cap. ${rel?.latest_chapter_text || '?'})`;

              const menuOpen = openCardMenuId === entry.series.id;
              const pickerOpen = openSourcePickerId === entry.series.id;
              const muCandidates = rel?.mu_candidates || [];
              const showMuPicker = muPickerSeriesId === entry.series.id || (checkState === 'match_uncertain' && muCandidates.length > 0);

              return (
                <div key={entry.series.id} className={styles.itemRow} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'flex-start', gap: 14 }}>
                    <div
                      role={entry.series.cover_url ? 'button' : undefined}
                      tabIndex={entry.series.cover_url ? 0 : undefined}
                      title={entry.series.cover_url ? 'Clicca per ingrandire la copertina' : undefined}
                      onClick={() => {
                        if (entry.series.cover_url) {
                          setZoomedCover({ url: entry.series.cover_url, title: entry.series.title });
                        }
                      }}
                      style={{
                        position: 'relative',
                        width: 82,
                        height: 116,
                        borderRadius: 10,
                        overflow: 'visible',
                        flexShrink: 0,
                        cursor: entry.series.cover_url ? 'zoom-in' : 'default',
                        background: 'var(--bg-color)',
                        border: '1px solid var(--border-subtle-color)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        fontWeight: 700,
                        fontSize: 18,
                      }}
                    >
                      {entry.series.cover_url ? (
                        <img
                          src={entry.series.cover_url}
                          alt={entry.series.title}
                          style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 9 }}
                        />
                      ) : (
                        <span>{entry.series.title.slice(0, 2).toUpperCase()}</span>
                      )}
                      {rel?.has_new_chapters && unreadCnt > 0 ? (
                        <span
                          title={isGlobalScope ? 'Uscito globalmente su MangaUpdates (potrebbe non essere ancora sul tuo sito)' : 'Nuovi capitoli disponibili su MangaUnion'}
                          style={{
                            position: 'absolute',
                            top: -8,
                            right: -8,
                            minWidth: 26,
                            height: 26,
                            padding: '0 6px',
                            borderRadius: 999,
                            display: 'inline-flex',
                            alignItems: 'center',
                            justifyContent: 'center',
                            fontSize: 11.5,
                            fontWeight: 700,
                            background: isGlobalScope ? 'var(--card-bg-color)' : 'var(--accent-fg)',
                            color: isGlobalScope ? 'var(--accent-fg)' : '#fff',
                            border: isGlobalScope ? '2px solid var(--accent-fg)' : '2px solid var(--card-bg-color)',
                          }}
                        >
                          {badgeTxt}
                        </span>
                      ) : null}
                    </div>

                    <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 7 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 15.5 }}>{entry.series.title}</strong>
                        <span className={styles.itemSub}>
                          {rel?.checked_at
                            ? `aggiornato ${new Date(rel.checked_at).toLocaleTimeString('it-IT', { hour: '2-digit', minute: '2-digit' })}`
                            : 'mai controllato'}
                        </span>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className={styles.pill}
                          style={{ cursor: 'pointer', border: '1px solid var(--border-subtle-color)', display: 'inline-flex', alignItems: 'center', gap: 5 }}
                          title="Cambia modalità controllo per questa serie"
                          onClick={() => setOpenSourcePickerId((prev) => (prev === entry.series.id ? '' : entry.series.id))}
                        >
                          <Globe size={12} />
                          <span>
                            {isGlobalScope ? 'MU (Globale)' : 'ITA · MangaUnion'}
                            {entry.library.preferred_lang && entry.library.preferred_lang !== 'auto'
                              ? ` · ${entry.library.preferred_lang.toUpperCase()}`
                              : ''}
                          </span>
                        </button>
                        <span className={styles.itemSub}>Letto: {readCap}</span>
                        <span className={styles.pill}>{stateText}</span>
                      </div>

                      {pickerOpen ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', paddingTop: 2 }}>
                          {(['auto', 'it', 'en', 'all'] as const).map((m) => (
                            <button
                              key={m}
                              type="button"
                              className={(entry.library.preferred_lang || 'auto') === m ? 'sc-btn-primary' : 'sc-btn-secondary'}
                              style={{ height: 26, padding: '0 8px', fontSize: 11.5 }}
                              onClick={async () => {
                                await scenaClient.setMangaSeriesStatus({ series_id: entry.series.id, preferred_lang: m });
                                setOpenSourcePickerId('');
                                queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                              }}
                            >
                              {m === 'auto' ? 'Auto' : m === 'it' ? 'ITA' : m === 'en' ? 'EN' : 'Tutte'}
                            </button>
                          ))}
                        </div>
                      ) : null}

                      <div className={styles.rowActions} style={{ marginTop: 2 }}>
                        {continueUrl ? (
                          <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(continueUrl)}>
                            <BookOpen size={14} />
                            <span>{continueCap !== '—' ? `Continua cap. ${continueCap}` : 'Apri serie'}</span>
                          </button>
                        ) : null}

                        <button
                          type="button"
                          className="sc-btn-secondary"
                          title="Altre azioni"
                          aria-label="Altre azioni"
                          onClick={() => setOpenCardMenuId((prev) => (prev === entry.series.id ? '' : entry.series.id))}
                        >
                          <MoreHorizontal size={16} />
                        </button>
                      </div>

                      {menuOpen ? (
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', paddingTop: 4 }}>
                          {latestUrl && rel?.latest_chapter_text ? (
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 28, fontSize: 12 }}
                              onClick={() => {
                                setOpenCardMenuId('');
                                void openUrlInBrowser(latestUrl);
                              }}
                            >
                              {isGlobalScope
                                ? `Apri scheda MU (Cap. ${rel.latest_chapter_text})`
                                : `Vai all'ultimo (Cap. ${rel.latest_chapter_text})`}
                            </button>
                          ) : null}
                          {rel?.has_new_chapters ? (
                            <button
                              type="button"
                              className="sc-btn-secondary"
                              style={{ height: 28, fontSize: 12 }}
                              onClick={async () => {
                                const res = await scenaClient.markMangaSeriesRead(entry.series.id);
                                queryClient.setQueryData(['manga', 'overview'], res.overview);
                                setOpenCardMenuId('');
                              }}
                            >
                              Segna come letto
                            </button>
                          ) : null}
                          <button
                            type="button"
                            className="sc-btn-secondary"
                            style={{ height: 28, fontSize: 12 }}
                            onClick={async () => {
                              setMuPickerSeriesId(entry.series.id);
                              setOpenCardMenuId('');
                              const res = await scenaClient.searchMangaCanonicalMetadata(entry.series.title);
                              setMetaResults((res.results || []).filter((r) => r.provider === 'mangaupdates').slice(0, 3));
                            }}
                          >
                            Correggi match MU
                          </button>
                          <button
                            type="button"
                            className="sc-btn-secondary"
                            style={{ height: 28, fontSize: 12 }}
                            onClick={async () => {
                              await scenaClient.setMangaSeriesStatus({
                                series_id: entry.series.id,
                                publication_status: pubStatus === 'completed' ? 'ongoing' : 'completed',
                              });
                              setOpenCardMenuId('');
                              queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                            }}
                          >
                            {pubStatus === 'completed' ? 'Riporta In Corso' : 'Segna Completata'}
                          </button>
                        </div>
                      ) : null}
                    </div>
                  </div>

                  {showMuPicker ? (
                    <div className={styles.matchBox}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                        <strong style={{ fontSize: 12.5 }}>Seleziona il match MangaUpdates corretto (top 3):</strong>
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
                </div>
              );
            });
          })()}
        </div>
      ) : null}

      {/* TAB 2: LIBRERIA TRACKED & SEGNALIBRI CAPITOLI MULTI-SITO */}
      {activeTab === 'library' ? (
        <div className={styles.listStack}>
          <h3 style={{ margin: '4px 0' }}>Serie in Tracking ({overviewQuery.data?.library.length || 0})</h3>
          {(overviewQuery.data?.library || []).length === 0 ? (
            <p className={styles.siteDesc}>
              Nessuna serie in tracking. Apri un sito manga e premi <strong>Segui serie</strong> per salvare automaticamente il capitolo più alto letto (anche cross-sito).
            </p>
          ) : (
            (overviewQuery.data?.library || []).map((entry) => {
              const firstSiteSeries = entry.site_series[0];
              const resumeUrl = entry.last_read?.url || entry.progress?.url || firstSiteSeries?.url || '';
              const isLinked = Boolean(entry.series.al_id || entry.series.mu_id || entry.series.md_id);
              return (
                <div key={entry.series.id} className={styles.itemRow} style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                  <div className={styles.libraryRowHeader}>
                    <div className={styles.itemMeta}>
                      <strong>{entry.series.title}</strong>
                      <div className={styles.itemSub}>
                        {entry.progress || entry.last_read ? (
                          <span className={`${styles.pill} ${styles.pillGreen}`}>
                            Ultimo cap. letto: {entry.last_read?.chapter_text || entry.progress?.chapter_text || entry.progress?.chapter_num}
                            {` (img #${(entry.last_read?.img_index ?? entry.progress?.img_index ?? 0) + 1})`}
                          </span>
                        ) : (
                          <span className={styles.pill}>In attesa primo capitolo letto</span>
                        )}{' '}
                        {isLinked ? (
                          <span className={styles.pill}>Unificata ({entry.series.id})</span>
                        ) : null}{' '}
                        · Siti: {entry.site_series.map((ss) => ss.site_id).join(', ') || '—'}
                      </div>
                    </div>

                    <div className={styles.rowActions}>
                      {resumeUrl ? (
                        <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(resumeUrl)}>
                          <BookOpen size={14} />
                          <span>Continua</span>
                        </button>
                      ) : null}
                      {firstSiteSeries ? (
                        <button
                          type="button"
                          className="sc-btn-secondary"
                          onClick={() => void handleSearchCanonical(firstSiteSeries.id, entry.series.title)}
                        >
                          <Link2 size={14} />
                          <span>Collega API</span>
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="sc-btn-secondary"
                        onClick={async () => {
                          await scenaClient.trackMangaSeries({ series_id: entry.series.id, tracked: false });
                          queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
                        }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>

                  {firstSiteSeries && linkingSiteSeriesId === firstSiteSeries.id ? (
                    <div className={styles.matchBox}>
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
                </div>
              );
            })
          )}

          <h3 style={{ margin: '14px 0 4px' }}>
            Segnalibri Capitoli Globali Multi-Sito ({overviewQuery.data?.chapter_bookmarks.length || 0})
          </h3>
          {(overviewQuery.data?.chapter_bookmarks || []).length === 0 ? (
            <p className={styles.siteDesc}>
              Nessun capitolo salvato. Mentre leggi su Comix.to, AsuraScans o MangaUnion premi <strong>Salva capitolo</strong> per raccoglierli tutti qui.
            </p>
          ) : (
            (overviewQuery.data?.chapter_bookmarks || []).map((bm) => (
              <div key={bm.id} className={styles.itemRow}>
                <div className={styles.itemMeta}>
                  <strong>{bm.title}</strong>
                  <span className={styles.itemSub}>
                    {bm.site_name} · Cap. {bm.chapter_text}{bm.reading_mode === 'paged' && bm.page_num ? ` · Pag. ${bm.page_num}${bm.total_pages ? `/${bm.total_pages}` : ''}` : ` · Img #${bm.img_index + 1}`}{bm.scroll_ratio && bm.scroll_ratio > 0.02 ? ` (${Math.round(bm.scroll_ratio * 100)}%)` : ''}
                  </span>
                </div>
                <div className={styles.rowActions}>
                  <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(bm.url)}>
                    <BookOpen size={14} />
                    <span>Apri</span>
                  </button>
                  <button
                    type="button"
                    className="sc-btn-secondary"
                    onClick={async () => {
                      await scenaClient.removeMangaChapterBookmark(bm.id);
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
