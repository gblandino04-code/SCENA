import { buildPlayerUrl } from '@/modules/player';
import type { IStoreOverview, IWatchPartyMedia, ScenaSource } from '@/shared/types/scena.types';
import { getSourceLabel } from '@/shared/utils/format';

export interface WatchPartyMediaCheck {
  status: 'ready' | 'missing_module' | 'upgrade_core';
  source: string;
  moduleName: string;
  title: string;
  reason: string;
  canInstallFromCatalog: boolean;
  playerUrl: string;
}

export function buildWatchPartyPlayerUrl(media: IWatchPartyMedia): string {
  const source = String(media.source || '') as ScenaSource;
  const mediaId = String(media.media_id || '');
  const extra = (media.extra || {}) as Record<string, unknown>;
  return buildPlayerUrl({
    source,
    mediaId,
    title: String(media.title || mediaId),
    slug: extra.slug ? String(extra.slug) : undefined,
    seasonNumber: extra.seasonNumber ? Number(extra.seasonNumber) : undefined,
    episodeId: extra.episodeId ? Number(extra.episodeId) : undefined,
    episodeNumber: extra.episodeNumber ? Number(extra.episodeNumber) : undefined,
    lang: extra.lang ? String(extra.lang) : undefined,
    sportType: extra.sportType ? Number(extra.sportType) : undefined,
    sportStreamIndex:
      extra.sportStreamIndex !== undefined ? Number(extra.sportStreamIndex) : undefined,
    vodId: extra.vodId ? String(extra.vodId) : undefined,
    coverUrl: extra.coverUrl ? String(extra.coverUrl) : undefined,
    startPosSec: Math.floor(Number(media.pos_ms || 0) / 1000),
    startPaused: Boolean(media.paused),
  });
}

export function checkWatchPartyMediaAccess(
  media: IWatchPartyMedia,
  overview: IStoreOverview | null | undefined,
): WatchPartyMediaCheck {
  const source = String(media.source || '').trim().toLowerCase();
  const title = String(media.title || media.media_id || source);
  const playerUrl = buildWatchPartyPlayerUrl(media);
  const localProto = Number(overview?.watchparty_protocol ?? 1);
  const remoteProto = Number(media.watchparty_protocol ?? 1);

  const installedMod = overview?.installed?.find((m) => m.id === source);
  const catalogMod = [...(overview?.discover || []), ...(overview?.updates || [])].find((c) => c.id === source);
  const moduleName = installedMod?.name || catalogMod?.name || getSourceLabel(source as ScenaSource);

  if (remoteProto > localProto) {
    return {
      status: 'upgrade_core',
      source,
      moduleName,
      title,
      reason: `Il Leader sta usando una versione più recente di SCENA (protocollo Watch Party v${remoteProto}). Aggiorna SCENA per guardare insieme.`,
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  if (installedMod) {
    return {
      status: 'ready',
      source,
      moduleName,
      title,
      reason: '',
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  if (catalogMod && !catalogMod.core_compatible) {
    return {
      status: 'upgrade_core',
      source,
      moduleName,
      title,
      reason:
        catalogMod.core_requirement_message ||
        `Aggiorna SCENA per installare il modulo ${moduleName}.`,
      canInstallFromCatalog: false,
      playerUrl,
    };
  }

  return {
    status: 'missing_module',
    source,
    moduleName,
    title,
    reason: `Installa il modulo ${moduleName} per guardare`,
    canInstallFromCatalog: Boolean(catalogMod),
    playerUrl,
  };
}
