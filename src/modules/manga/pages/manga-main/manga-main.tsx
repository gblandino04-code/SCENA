import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  ArrowRight,
  Bookmark,
  BookOpen,
  Clock,
  ExternalLink,
  Globe,
  Link2,
  RefreshCw,
  Star,
  Trash2,
  X,
} from 'lucide-react';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IMangaMetadataMatch, IMangaSiteEntry } from '@/shared/types/scena.types';
import styles from './manga-main.module.css';

type MangaTab = 'sites' | 'library' | 'history';

interface ICapMangaPlugin {
  openMangaReader?: (opts: {
    url: string;
    trackerScript?: string;
    adblockEnabled?: boolean;
    allowedHosts?: string[];
  }) => Promise<{ ok?: boolean; error?: string }>;
  addListener?: (eventName: string, cb: (data: Record<string, unknown>) => void) => Promise<{ remove: () => void }>;
}

function getAndroidMangaBridge(): ICapMangaPlugin | undefined {
  return (window as unknown as {
    Capacitor?: { Plugins?: { ScenaBridge?: ICapMangaPlugin } };
  }).Capacitor?.Plugins?.ScenaBridge;
}

export function MangaPage() {
  const queryClient = useQueryClient();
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

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const isElectron = Boolean(window.scena?.manga?.open);

  const overviewQuery = useQuery({
    queryKey: ['manga', 'overview'],
    queryFn: () => scenaClient.getMangaOverview(),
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

  // Listener eventi reader Android WebView nativo
  useEffect(() => {
    const cap = getAndroidMangaBridge();
    if (!cap?.addListener) return;
    let active = true;
    const removers: Array<{ remove: () => void }> = [];

    cap.addListener('mangaReaderEvent', async (data) => {
      if (!active) return;
      try {
        const parsed = JSON.parse(String(data?.payload || '{}'));
        if (parsed && parsed.url) {
          await scenaClient.reportMangaEvent(parsed);
          queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
        }
      } catch { }
    }).then((h) => removers.push(h)).catch(() => { });

    cap.addListener('mangaBookmarkRequest', async (data) => {
      if (!active) return;
      const u = String(data?.url || '');
      const t = String(data?.title || '');
      if (u) {
        await scenaClient.saveMangaChapterBookmark({ url: u, title: t }).catch(() => { });
        queryClient.invalidateQueries({ queryKey: ['manga', 'overview'] });
      }
    }).then((h) => removers.push(h)).catch(() => { });

    return () => {
      active = false;
      for (const r of removers) {
        try { r.remove(); } catch { }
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
              const resumeUrl = entry.progress?.url || firstSiteSeries?.url || '';
              const isLinked = Boolean(entry.series.al_id || entry.series.mu_id || entry.series.md_id);
              return (
                <div key={entry.series.id} className={styles.itemRow} style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                    <div className={styles.itemMeta}>
                      <strong>{entry.series.title}</strong>
                      <div className={styles.itemSub}>
                        {entry.progress ? (
                          <span className={`${styles.pill} ${styles.pillGreen}`}>
                            Cap. più alto letto: {entry.progress.chapter_text || entry.progress.chapter_num} (img #{entry.progress.img_index + 1})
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
                    {bm.site_name} · Cap. {bm.chapter_text} · Immagine #{bm.img_index + 1}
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
                    {h.site_name} · Avanzamento {Math.round((h.ratio || 0) * 100)}% (img #{h.img_index + 1}) ·{' '}
                    {new Date(h.visited_at).toLocaleString('it-IT')}
                  </span>
                </div>
                <button type="button" className="sc-btn-primary" onClick={() => void openUrlInBrowser(h.url)}>
                  <BookOpen size={14} />
                  <span>Riprendi</span>
                </button>
              </div>
            ))
          )}
        </div>
      ) : null}
    </div>
  );
}
