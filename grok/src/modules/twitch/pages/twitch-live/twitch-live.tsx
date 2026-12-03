import { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  ArrowLeft,
  Bookmark,
  Check,
  Clock,
  Copy,
  ExternalLink,
  Film,
  Heart,
  LogIn,
  LogOut,
  RefreshCw,
  Search,
  Settings,
  Star,
  Tv,
  Users,
  X,
} from 'lucide-react';
import { TwixySettingsModal } from '../../components/TwixySettingsModal';
import { useNavigate } from 'react-router-dom';
import { useBookmarkMutations, useBookmarks } from '@/modules/bookmarks';
import { buildPlayerUrl } from '@/modules/player';
import { scenaClient } from '@/shared/api-client/scenaClient';
import { ErrorCard } from '@/shared/components/ErrorCard';
import { MediaCard } from '@/shared/components/MediaCard';
import { SkeletonGrid } from '@/shared/components/SkeletonGrid';
import { WatchHistorySection } from '@/shared/components/WatchHistorySection';
import { useWatchHistory } from '@/shared/hooks/useWatchHistory';
import { useAppShellStore } from '@/shared/store/appShell.store';
import type {
  ITwitchCategory,
  ITwitchDeviceStart,
  ITwitchStreamCard,
  ITwitchVod,
  IWatchHistoryItem,
} from '@/shared/types/scena.types';
import { formatDuration, formatViewers } from '@/shared/utils/format';
import { twitchKeys } from '../../hooks/twitchKeys';
import {
  useTwitchAuthStatus,
  useTwitchCategories,
  useTwitchFavorites,
  useTwitchFollowed,
  useTwitchHome,
  useTwitchMutations,
  useTwitchSearch,
} from '../../hooks/useTwitch';
import { type TwitchPrimaryTab, useTwitchUiStore } from '../../stores/twitch.store';
import styles from './twitch-live.module.css';

const PRIMARY_TABS: Array<{ id: TwitchPrimaryTab; label: string }> = [
  { id: 'followed', label: 'Seguiti' },
  { id: 'favorites', label: 'Preferiti' },
  { id: 'categories', label: 'Categorie' },
  { id: 'saved_vods', label: 'VOD salvati' },
  { id: 'history', label: 'Cronologia' },
];

export function TwitchPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const committedSearch = useAppShellStore((s) => s.committedSearch);
  const clearSearch = useAppShellStore((s) => s.clearSearch);

  const primaryTab = useTwitchUiStore((s) => s.primaryTab);
  const selectedCategory = useTwitchUiStore((s) => s.selectedCategory);
  const categorySearch = useTwitchUiStore((s) => s.categorySearch);
  const statusFilter = useTwitchUiStore((s) => s.statusFilter);
  const sortBy = useTwitchUiStore((s) => s.sortBy);

  const setPrimaryTab = useTwitchUiStore((s) => s.setPrimaryTab);
  const setSelectedCategory = useTwitchUiStore((s) => s.setSelectedCategory);
  const setCategorySearch = useTwitchUiStore((s) => s.setCategorySearch);
  const setStatusFilter = useTwitchUiStore((s) => s.setStatusFilter);
  const setSortBy = useTwitchUiStore((s) => s.setSortBy);

  // Auth & Twixy settings modal state
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [twixySettingsOpen, setTwixySettingsOpen] = useState(false);
  const [vodModalChannel, setVodModalChannel] = useState<ITwitchStreamCard | null>(null);
  const [vodModalItems, setVodModalItems] = useState<ITwitchVod[]>([]);
  const [vodModalLoading, setVodModalLoading] = useState(false);
  const [vodModalError, setVodModalError] = useState('');
  const [deviceFlow, setDeviceFlow] = useState<ITwitchDeviceStart | null>(null);
  const [authLoading, setAuthLoading] = useState(false);
  const [authError, setAuthError] = useState('');
  const [copiedCode, setCopiedCode] = useState(false);
  const [manualToken, setManualToken] = useState('');

  const authQuery = useTwitchAuthStatus();
  const isAuthenticated = Boolean(authQuery.data?.authenticated);
  const authUser = authQuery.data?.user;

  const isGlobalChannelSearching = Boolean(committedSearch);
  const followedQuery = useTwitchFollowed(!isGlobalChannelSearching && primaryTab === 'followed');
  const favoritesQuery = useTwitchFavorites(true);
  const categoriesQuery = useTwitchCategories(
    categorySearch,
    !isGlobalChannelSearching && primaryTab === 'categories' && !selectedCategory
  );
  const categoryStreamsQuery = useTwitchHome(
    selectedCategory,
    !isGlobalChannelSearching && primaryTab === 'categories' && Boolean(selectedCategory)
  );
  const searchQuery = useTwitchSearch(committedSearch);

  const { toggleFavorite, logout, loginWithToken } = useTwitchMutations();
  const { data: bookmarksData } = useBookmarks();
  const { data: twitchHistoryData } = useWatchHistory('twitch');
  const { upsert, remove } = useBookmarkMutations();

  const savedBookmarkIds = useMemo(
    () => new Set((bookmarksData?.items || []).map((b) => b.id)),
    [bookmarksData?.items]
  );
  const savedTwitchVods = useMemo(
    () =>
      (bookmarksData?.items || []).filter(
        (b) => b.source === 'twitch' && Boolean(b.extra?.vodId)
      ),
    [bookmarksData?.items]
  );
  const favoriteLogins = useMemo(
    () => new Set((favoritesQuery.data?.favorites || []).map((f) => f.toLowerCase())),
    [favoritesQuery.data?.favorites]
  );

  // Device OAuth polling loop
  useEffect(() => {
    if (!authModalOpen || !deviceFlow?.device_code) return;
    const intervalMs = Math.max(4000, (deviceFlow.interval || 5) * 1000);
    const timer = window.setInterval(async () => {
      try {
        const res = await scenaClient.pollTwitchDeviceAuth(deviceFlow.device_code);
        if (res.status === 'authorized') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthModalOpen(false);
          queryClient.invalidateQueries({ queryKey: twitchKeys.authStatus() });
          queryClient.invalidateQueries({ queryKey: twitchKeys.followed() });
        } else if (res.status === 'expired') {
          window.clearInterval(timer);
          setDeviceFlow(null);
          setAuthError('Codice scaduto. Avvia di nuovo la procedura di accesso.');
        }
      } catch {
        // Continua polling fino alla scadenza
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [authModalOpen, deviceFlow, queryClient]);

  const handleOpenAuthModal = async () => {
    setAuthModalOpen(true);
    setAuthError('');
    setCopiedCode(false);
    setAuthLoading(true);
    try {
      const flow = await scenaClient.startTwitchDeviceAuth();
      setDeviceFlow(flow);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Impossibile avviare il login Twitch.');
    } finally {
      setAuthLoading(false);
    }
  };

  const handleCopyAndActivate = async () => {
    if (!deviceFlow) return;
    try {
      await window.scena?.copyText(deviceFlow.user_code);
      setCopiedCode(true);
      window.setTimeout(() => setCopiedCode(false), 2500);
    } catch {}
    const targetUri = deviceFlow.verification_uri || 'https://www.twitch.tv/activate';
    if (window.scena?.openExternal) {
      await window.scena.openExternal(targetUri);
    } else {
      window.open(targetUri, '_blank', 'noopener,noreferrer');
    }
  };

  const handleManualTokenSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const tok = manualToken.trim();
    if (!tok) return;
    setAuthError('');
    loginWithToken.mutate(tok, {
      onSuccess: () => {
        setManualToken('');
        setDeviceFlow(null);
        setAuthModalOpen(false);
      },
      onError: (err) => {
        setAuthError(err instanceof Error ? err.message : 'Token OAuth non valido.');
      },
    });
  };

  const handleOpenStream = (stream: ITwitchStreamCard) => {
    navigate(
      buildPlayerUrl({
        source: 'twitch',
        mediaId: stream.login,
        title: stream.title || stream.display_name,
        subtitle: `${stream.display_name}${stream.game ? ` · ${stream.game}` : ''}`,
        coverUrl: stream.thumbnail_url || stream.avatar_url,
      })
    );
  };

  const handleOpenChannelVods = (stream: ITwitchStreamCard) => {
    setVodModalChannel(stream);
    setVodModalItems([]);
    setVodModalError('');
    setVodModalLoading(true);
    scenaClient
      .getTwitchVods(stream.login)
      .then((res) => setVodModalItems(res.vods || []))
      .catch((err) => setVodModalError(err instanceof Error ? err.message : 'Impossibile caricare i VOD.'))
      .finally(() => setVodModalLoading(false));
  };

  const handleToggleBookmark = (stream: ITwitchStreamCard) => {
    const id = `twitch:${stream.login}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: stream.login,
        title: stream.display_name,
        aspect: '16:9',
        cover_url: stream.thumbnail_url || stream.avatar_url,
        category: 'saved',
      });
    }
  };

  const handleToggleVodBookmark = (vod: ITwitchVod, channelLogin: string) => {
    const id = `twitch:vod:${vod.id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: channelLogin,
        title: vod.title,
        aspect: '16:9',
        cover_url: vod.thumbnail_url,
        duration_sec: vod.duration,
        category: 'saved',
        extra: {
          vodId: vod.id,
          channel: channelLogin,
          displayName: vod.display_name,
          game: vod.game,
          createdAt: vod.created_at,
          subOnly: vod.sub_only,
          kind: 'vod',
        },
      });
    }
  };

  const handleToggleHistoryVodBookmark = (item: IWatchHistoryItem) => {
    if (!item.vod_id) return;
    const id = `twitch:vod:${item.vod_id}`;
    if (savedBookmarkIds.has(id)) {
      remove.mutate(id);
    } else {
      upsert.mutate({
        id,
        source: 'twitch',
        media_id: item.media_id,
        title: item.title,
        aspect: '16:9',
        cover_url: item.cover_url,
        progress_sec: item.progress_sec,
        duration_sec: item.duration_sec,
        category: 'saved',
        extra: {
          vodId: item.vod_id,
          channel: item.channel || item.media_id,
          displayName: item.subtitle || item.media_id,
          kind: 'vod',
        },
      });
    }
  };

  const applyStreamFilters = (rawList: ITwitchStreamCard[]): ITwitchStreamCard[] => {
    let list = [...rawList];
    if (statusFilter === 'live') {
      list = list.filter((s) => s.is_live);
    }
    if (sortBy === 'name') {
      list.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      list.sort((a, b) => Number(b.is_live) - Number(a.is_live) || b.viewers - a.viewers);
    }
    return list;
  };

  const categoriesList: ITwitchCategory[] = useMemo(() => {
    const cats = [...(categoriesQuery.data?.categories || [])];
    if (sortBy === 'name') {
      cats.sort((a, b) => a.display_name.localeCompare(b.display_name, 'it'));
    } else {
      cats.sort((a, b) => b.viewers - a.viewers);
    }
    return cats;
  }, [categoriesQuery.data?.categories, sortBy]);

  const activeStreams: ITwitchStreamCard[] = useMemo(() => {
    if (isGlobalChannelSearching) {
      return applyStreamFilters(searchQuery.data?.streams || []);
    }
    if (primaryTab === 'followed') {
      return applyStreamFilters(followedQuery.data?.streams || []);
    }
    if (primaryTab === 'favorites') {
      return applyStreamFilters(favoritesQuery.data?.streams || []);
    }
    if (primaryTab === 'categories' && selectedCategory) {
      return applyStreamFilters(categoryStreamsQuery.data?.streams || []);
    }
    return [];
  }, [
    isGlobalChannelSearching,
    searchQuery.data?.streams,
    primaryTab,
    followedQuery.data?.streams,
    favoritesQuery.data?.streams,
    selectedCategory,
    categoryStreamsQuery.data?.streams,
    statusFilter,
    sortBy,
  ]);

  const renderStreamGrid = (streams: ITwitchStreamCard[]) => (
    <div className={styles.streamsGrid}>
      {streams.map((st) => {
        const isFav = favoriteLogins.has(st.login.toLowerCase());
        return (
          <div key={st.login} className={styles.streamCardWrap}>
            <button
              type="button"
              className={`${styles.favStarBtn} ${isFav ? styles.favStarBtnActive : ''}`}
              onClick={() => toggleFavorite.mutate(st.login)}
              title={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
              aria-label={isFav ? 'Rimuovi dai Preferiti Twitch' : 'Aggiungi ai Preferiti Twitch'}
            >
              <Star size={14} fill={isFav ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className={styles.vodQuickBtn}
              onClick={() => handleOpenChannelVods(st)}
              title={`Guarda i VOD di ${st.display_name}`}
              aria-label={`Apri VOD di ${st.display_name}`}
            >
              <Film size={12} />
              VOD
            </button>
            <MediaCard
              title={st.title || st.display_name}
              subtitle={st.display_name}
              meta={`${st.game || 'Twitch'}${st.is_live ? ` · ${formatViewers(st.viewers)} spettatori` : ' · Offline'}`}
              thumbnailUrl={st.thumbnail_url || st.avatar_url}
              badgeText={st.is_live ? `LIVE · ${formatViewers(st.viewers)}` : 'OFFLINE'}
              isLive={st.is_live}
              isBookmarked={savedBookmarkIds.has(`twitch:${st.login}`)}
              onOpen={() => handleOpenStream(st)}
              onToggleBookmark={() => handleToggleBookmark(st)}
            />
          </div>
        );
      })}
    </div>
  );

  return (
    <div className={styles.page}>
      {/* Top Header Twitch: Tabs [Seguiti | Preferiti | Categorie] + Login OAuth */}
      <div className={styles.topHeader}>
        <div className={styles.titleAndTabs}>
          <h1>{isGlobalChannelSearching ? `Twitch · «${committedSearch}»` : 'Twitch'}</h1>

          {isGlobalChannelSearching ? (
            <button type="button" className="sc-btn-link" onClick={clearSearch}>
              Torna a Twitch
            </button>
          ) : (
            <div className={styles.primaryTabs} role="tablist" aria-label="Sezioni Twitch">
              {PRIMARY_TABS.map((tab) => {
                const count =
                  tab.id === 'followed' && followedQuery.data?.streams
                    ? followedQuery.data.streams.length
                    : tab.id === 'favorites' && favoritesQuery.data?.favorites
                      ? favoritesQuery.data.favorites.length
                      : tab.id === 'saved_vods'
                        ? savedTwitchVods.length
                        : tab.id === 'history'
                          ? twitchHistoryData?.items?.length || 0
                          : null;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={primaryTab === tab.id}
                    className={`${styles.primaryTabBtn} ${primaryTab === tab.id ? styles.primaryTabBtnActive : ''}`}
                    onClick={() => setPrimaryTab(tab.id)}
                  >
                    {tab.id === 'followed' ? <Heart size={14} /> : null}
                    {tab.id === 'favorites' ? <Star size={14} /> : null}
                    {tab.id === 'categories' ? <Tv size={14} /> : null}
                    {tab.id === 'saved_vods' ? <Bookmark size={14} /> : null}
                    {tab.id === 'history' ? <Clock size={14} /> : null}
                    <span>{tab.label}</span>
                    {count !== null && count > 0 ? <span className={styles.tabCount}>{count}</span> : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className={styles.authArea}>
          <button
            type="button"
            className="sc-btn-secondary"
            onClick={() => setTwixySettingsOpen(true)}
            title="Impostazioni Twixy (Proxy Ad-Free, Qualità, Chat & Emote)"
          >
            <Settings size={14} />
            Twixy
          </button>
          {isAuthenticated && authUser ? (
            <div className={styles.userPill}>
              {authUser.avatar_url ? (
                <img className={styles.userAvatar} src={authUser.avatar_url} alt={authUser.display_name} />
              ) : null}
              <span className={styles.userName}>{authUser.display_name || authUser.login}</span>
              <button
                type="button"
                className={styles.logoutBtn}
                onClick={() => logout.mutate()}
                title="Disconnetti account Twitch"
                aria-label="Disconnetti account Twitch"
              >
                <LogOut size={14} />
              </button>
            </div>
          ) : (
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          )}
        </div>
      </div>

      {/* Barra Filtri & Ricerca Categorie */}
      {!isGlobalChannelSearching && primaryTab !== 'saved_vods' && primaryTab !== 'history' ? (
        <div className={styles.toolbar}>
          {primaryTab === 'categories' && !selectedCategory ? (
            <div className={styles.catSearchBox}>
              <Search size={15} className={styles.catSearchIcon} />
              <input
                type="search"
                className={styles.catSearchInput}
                value={categorySearch}
                onChange={(e) => setCategorySearch(e.target.value)}
                placeholder="Cerca tra tutte le categorie live (es. Just Chatting, VALORANT, Minecraft, IRL…)"
                aria-label="Cerca categorie live Twitch"
              />
              {categorySearch ? (
                <button
                  type="button"
                  className={styles.clearCatBtn}
                  onClick={() => setCategorySearch('')}
                  aria-label="Pulisci ricerca categorie"
                >
                  <X size={14} />
                </button>
              ) : null}
            </div>
          ) : (
            <div className={styles.leftContext}>
              {primaryTab === 'categories' && selectedCategory ? (
                <button
                  type="button"
                  className="sc-btn-secondary"
                  onClick={() => setSelectedCategory('')}
                >
                  <ArrowLeft size={14} />
                  Tutte le categorie · <strong>{selectedCategory}</strong>
                </button>
              ) : (
                <span className={styles.contextHint}>
                  {primaryTab === 'followed'
                    ? 'Canali che segui attualmente in diretta'
                    : 'I tuoi streamer preferiti salvati (live e offline)'}
                </span>
              )}
            </div>
          )}

          <div className={styles.filterControls}>
            {(primaryTab !== 'categories' || Boolean(selectedCategory)) ? (
              <div className={styles.filterPills}>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'all' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('all')}
                >
                  Tutti
                </button>
                <button
                  type="button"
                  className={`${styles.filterChip} ${statusFilter === 'live' ? styles.filterChipActive : ''}`}
                  onClick={() => setStatusFilter('live')}
                >
                  Solo Live
                </button>
              </div>
            ) : null}

            <select
              className={styles.sortSelect}
              aria-label="Ordina risultati"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as 'viewers' | 'name')}
            >
              <option value="viewers">Ordina: Spettatori ↓</option>
              <option value="name">Ordina: Nome A–Z</option>
            </select>

            <button
              type="button"
              className="sc-btn-secondary"
              onClick={() => {
                if (primaryTab === 'followed') followedQuery.refetch();
                else if (primaryTab === 'favorites') favoritesQuery.refetch();
                else if (selectedCategory) categoryStreamsQuery.refetch();
                else categoriesQuery.refetch();
              }}
              aria-label="Aggiorna Twitch"
            >
              <RefreshCw size={14} />
            </button>
          </div>
        </div>
      ) : null}

      {/* Contenuto Principale */}
      {isGlobalChannelSearching ? (
        searchQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : searchQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Errore ricerca Twitch"
            detail={searchQuery.error instanceof Error ? searchQuery.error.message : 'Servizio non disponibile.'}
            primaryLabel="Riprova"
            onPrimary={() => searchQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessun canale trovato per «${committedSearch}»`}
            detail="Prova a cercare un altro streamer oppure esplora le categorie live."
            primaryLabel="Pulisci ricerca"
            onPrimary={clearSearch}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'followed' ? (
        !isAuthenticated && !authQuery.isLoading ? (
          <div className={`ft-card ${styles.authCallout}`}>
            <Users size={24} className={styles.calloutIcon} />
            <h2>Connetti il tuo account Twitch</h2>
            <p>
              Effettua il login con Twitch OAuth per visualizzare subito tutte le dirette dei canali che segui ordinate per spettatori.
            </p>
            <button type="button" className="sc-btn-primary" onClick={handleOpenAuthModal}>
              <LogIn size={15} />
              Accedi con Twitch
            </button>
          </div>
        ) : followedQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : followedQuery.error ? (
          <ErrorCard
            variant="offline"
            title="Impossibile caricare i canali seguiti"
            detail={followedQuery.error instanceof Error ? followedQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => followedQuery.refetch()}
            secondaryLabel="Riconnetti Twitch"
            onSecondary={handleOpenAuthModal}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale seguito è in diretta ora"
            detail="Esplora le Categorie live per trovare nuovi stream oppure aggiungi canali ai tuoi Preferiti."
            primaryLabel="Vai alle Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : primaryTab === 'saved_vods' ? (
        savedTwitchVods.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun VOD salvato"
            detail="Apri i VOD di qualsiasi canale Twitch e clicca sull'icona segnalibro per salvarli qui e riprenderli quando vuoi."
            primaryLabel="Torna ai canali"
            onPrimary={() => setPrimaryTab('followed')}
          />
        ) : (
          <div className={styles.streamsGrid}>
            {savedTwitchVods.map((bm) => {
              const vodId = String(bm.extra?.vodId || '');
              const channel = String(bm.extra?.channel || bm.media_id || '');
              const displayName = String(bm.extra?.displayName || channel);
              const game = String(bm.extra?.game || '');
              return (
                <MediaCard
                  key={bm.id}
                  title={bm.title}
                  subtitle={game ? `${displayName} · ${game}` : displayName}
                  meta={
                    bm.progress_sec > 5
                      ? `Riprendi da ${formatDuration(bm.progress_sec)}${bm.duration_sec > 0 ? ` / ${formatDuration(bm.duration_sec)}` : ''}`
                      : String(bm.extra?.createdAt || 'VOD salvato')
                  }
                  thumbnailUrl={bm.cover_url}
                  badgeText={bm.duration_sec > 0 ? `VOD · ${formatDuration(bm.duration_sec)}` : 'VOD'}
                  isBookmarked
                  onToggleBookmark={() => remove.mutate(bm.id)}
                  onOpen={() =>
                    navigate(
                      buildPlayerUrl({
                        source: 'twitch',
                        mediaId: channel,
                        vodId,
                        title: bm.title,
                        subtitle: `${displayName} · VOD Twitch`,
                        coverUrl: bm.cover_url,
                        startPosSec: bm.progress_sec > 5 ? bm.progress_sec : undefined,
                      })
                    )
                  }
                />
              );
            })}
          </div>
        )
      ) : primaryTab === 'history' ? (
        <WatchHistorySection
          source="twitch"
          title="Cronologia Twitch (Live e VOD)"
          aspect="16:9"
          emptyDetail="Le dirette e i VOD Twitch che guarderai appariranno qui automaticamente."
          savedVodIds={savedBookmarkIds}
          onToggleSaveVod={handleToggleHistoryVodBookmark}
        />
      ) : primaryTab === 'favorites' ? (
        favoritesQuery.isLoading ? (
          <SkeletonGrid variant="video" count={8} />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title="Nessun canale nei Preferiti Twitch"
            detail="Clicca sull'icona stella (★) su qualsiasi scheda streamer per aggiungerlo ai Preferiti e monitorarne lo stato live."
            primaryLabel="Esplora Categorie"
            onPrimary={() => setPrimaryTab('categories')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : selectedCategory ? (
        categoryStreamsQuery.isLoading ? (
          <SkeletonGrid variant="video" count={12} />
        ) : categoryStreamsQuery.error ? (
          <ErrorCard
            variant="offline"
            title={`Errore caricamento ${selectedCategory}`}
            detail={categoryStreamsQuery.error instanceof Error ? categoryStreamsQuery.error.message : 'Errore Twitch.'}
            primaryLabel="Riprova"
            onPrimary={() => categoryStreamsQuery.refetch()}
          />
        ) : activeStreams.length === 0 ? (
          <ErrorCard
            variant="empty"
            title={`Nessuna live attiva in ${selectedCategory}`}
            detail="Torna all'elenco completo delle categorie ordinate per spettatori."
            primaryLabel="Tutte le categorie"
            onPrimary={() => setSelectedCategory('')}
          />
        ) : (
          renderStreamGrid(activeStreams)
        )
      ) : categoriesQuery.isLoading ? (
        <SkeletonGrid variant="poster" count={16} />
      ) : categoriesQuery.error ? (
        <ErrorCard
          variant="offline"
          title="Impossibile caricare le categorie Twitch"
          detail={categoriesQuery.error instanceof Error ? categoriesQuery.error.message : 'Connessione assente.'}
          primaryLabel="Riprova"
          onPrimary={() => categoriesQuery.refetch()}
        />
      ) : categoriesList.length === 0 ? (
        <ErrorCard
          variant="empty"
          title={categorySearch ? `Nessuna categoria trovata per «${categorySearch}»` : 'Nessuna categoria disponibile'}
          detail="Prova con un altro termine di ricerca."
          primaryLabel="Mostra tutte le categorie"
          onPrimary={() => setCategorySearch('')}
        />
      ) : (
        <div className={styles.categoriesGrid}>
          {categoriesList.map((cat) => (
            <button
              key={cat.id || cat.name}
              type="button"
              className={styles.categoryCard}
              onClick={() => setSelectedCategory(cat.name)}
            >
              <div className={styles.categoryArtWrap}>
                {cat.box_art_url ? (
                  <img
                    className={styles.categoryArt}
                    src={cat.box_art_url}
                    alt={cat.display_name}
                    loading="lazy"
                    decoding="async"
                  />
                ) : (
                  <div className={styles.categoryFallback}>{cat.display_name}</div>
                )}
                {cat.viewers > 0 ? (
                  <span className={styles.categoryViewersBadge}>
                    {formatViewers(cat.viewers)} spettatori
                  </span>
                ) : null}
              </div>
              <span className={styles.categoryTitle} title={cat.display_name}>
                {cat.display_name}
              </span>
            </button>
          ))}
        </div>
      )}

      {/* Modale Login OAuth Twitch (Device Code Flow + Token diretto) */}
      {authModalOpen ? (
        <div className={styles.modalBackdrop} onClick={() => setAuthModalOpen(false)} role="presentation">
          <div
            className={`ft-card ${styles.authModal}`}
            role="dialog"
            aria-modal="true"
            aria-label="Accedi con Twitch"
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>Accedi con Twitch</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setAuthModalOpen(false)}
                aria-label="Chiudi"
              >
                <X size={16} />
              </button>
            </div>

            {authLoading ? (
              <p className={styles.modalDesc}>Generazione codice dispositivo Twitch in corso…</p>
            ) : deviceFlow ? (
              <div className={styles.deviceBox}>
                <p className={styles.modalDesc}>
                  1. Copia il codice qui sotto e inseriscilo su <strong>twitch.tv/activate</strong> per autorizzare SCENA:
                </p>

                <div className={styles.codeDisplay}>
                  <code className={styles.deviceCodeText}>{deviceFlow.user_code}</code>
                  <button type="button" className="sc-btn-secondary" onClick={handleCopyAndActivate}>
                    {copiedCode ? <Check size={14} /> : <Copy size={14} />}
                    {copiedCode ? 'Copiato!' : 'Copia'}
                  </button>
                </div>

                <button type="button" className="sc-btn-primary" onClick={handleCopyAndActivate}>
                  <ExternalLink size={15} />
                  Copia codice e apri Twitch Activate
                </button>

                <p className={styles.pollingHint}>
                  In attesa di conferma dal browser… L&apos;accesso si completerà automaticamente.
                </p>
              </div>
            ) : null}

            <form className={styles.tokenForm} onSubmit={handleManualTokenSubmit}>
              <label className={styles.tokenLabel} htmlFor="twitch-oauth-token-input">
                Oppure incolla direttamente un token OAuth Twitch:
              </label>
              <div className={styles.tokenRow}>
                <input
                  id="twitch-oauth-token-input"
                  type="password"
                  className={styles.tokenInput}
                  value={manualToken}
                  onChange={(e) => setManualToken(e.target.value)}
                  placeholder="Token OAuth Twitch…"
                />
                <button type="submit" className="sc-btn-secondary" disabled={loginWithToken.isPending}>
                  Connetti
                </button>
              </div>
            </form>

            {authError ? <p className={styles.authErrorText}>{authError}</p> : null}
          </div>
        </div>
      ) : null}
      {vodModalChannel ? (
        <div className={styles.modalBackdrop} onClick={() => setVodModalChannel(null)} role="presentation">
          <div
            className={`ft-card ${styles.vodModalCard}`}
            role="dialog"
            aria-modal="true"
            aria-label={`VOD di ${vodModalChannel.display_name}`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <h2>VOD di {vodModalChannel.display_name}</h2>
              <button
                type="button"
                className={styles.closeModalBtn}
                onClick={() => setVodModalChannel(null)}
                aria-label="Chiudi VOD"
              >
                <X size={16} />
              </button>
            </div>
            {vodModalLoading ? (
              <p className={styles.contextHint}>Caricamento VOD di {vodModalChannel.display_name}…</p>
            ) : vodModalError ? (
              <p className={styles.authErrorText}>{vodModalError}</p>
            ) : vodModalItems.length === 0 ? (
              <p className={styles.contextHint}>Nessun VOD pubblico trovato per questo canale.</p>
            ) : (
              <div className={styles.vodModalGrid}>
                {vodModalItems.map((vod) => (
                  <MediaCard
                    key={vod.id}
                    title={vod.title}
                    subtitle={vod.game || vod.display_name}
                    meta={`${vod.created_at}${vod.sub_only ? ' · Solo abbonati' : ''}`}
                    thumbnailUrl={vod.thumbnail_url}
                    badgeText={formatDuration(vod.duration)}
                    isBookmarked={savedBookmarkIds.has(`twitch:vod:${vod.id}`)}
                    onToggleBookmark={() => handleToggleVodBookmark(vod, vodModalChannel.login)}
                    onOpen={() => {
                      const ch = vodModalChannel.login;
                      setVodModalChannel(null);
                      navigate(
                        buildPlayerUrl({
                          source: 'twitch',
                          mediaId: ch,
                          vodId: vod.id,
                          title: vod.title,
                          subtitle: `${vod.display_name} · VOD Twitch`,
                          coverUrl: vod.thumbnail_url,
                        })
                      );
                    }}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      ) : null}

      <TwixySettingsModal open={twixySettingsOpen} onClose={() => setTwixySettingsOpen(false)} />
    </div>
  );
}
