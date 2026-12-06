import { useEffect } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { scenaClient } from '@/shared/api-client/scenaClient';
import type { IWatchPartySseMessage, IWatchPartyState, ScenaSource } from '@/shared/types/scena.types';
import { useWatchPartyUiStore } from '../stores/watchParty.store';
import { watchPartyKeys } from './watchPartyKeys';

type WatchPartyEventListener = (msg: IWatchPartySseMessage) => void;
const listeners = new Set<WatchPartyEventListener>();

export function subscribeWatchPartyRemoteEvent(listener: WatchPartyEventListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useWatchPartyState(enabled = true) {
  return useQuery({
    queryKey: watchPartyKeys.state(),
    queryFn: () => scenaClient.getWatchPartyState(),
    enabled,
    staleTime: 3_000,
    refetchInterval: 15_000,
  });
}

export function useWatchPartySseBridge(enabled: boolean) {
  const queryClient = useQueryClient();
  const setSyncStatusText = useWatchPartyUiStore((s) => s.setSyncStatusText);

  useEffect(() => {
    if (!enabled || !scenaClient.isConfigured()) return;

    const unsubscribe = scenaClient.subscribeWatchPartyEvents((msg) => {
      if (msg.state) {
        queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), msg.state);
      }
      const evName = msg.event?.event;
      if (evName === 'connected') {
        setSyncStatusText('In sync');
      } else if (evName === 'disconnected') {
        setSyncStatusText('Riconnessione…');
      } else if (evName === 'media' || evName === 'seek' || evName === 'sync') {
        setSyncStatusText('Sincronizzazione…');
        window.setTimeout(() => setSyncStatusText('In sync'), 1200);
      }

      for (const fn of listeners) {
        try {
          fn(msg);
        } catch {
          // Non bloccare gli altri listener
        }
      }
    });

    return unsubscribe;
  }, [enabled, queryClient, setSyncStatusText]);
}

export function useWatchPartyActions() {
  const queryClient = useQueryClient();

  const updateCache = (state: IWatchPartyState) => {
    queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), state);
  };

  const createRoom = useMutation({
    mutationFn: (arg: string | { nickname: string; roomMode?: 'open' | 'private' }) => {
      if (typeof arg === 'string') {
        return scenaClient.createWatchPartyRoom(arg);
      }
      return scenaClient.createWatchPartyRoom(arg.nickname, arg.roomMode || 'open');
    },
    onSuccess: updateCache,
  });

  const approveKnock = useMutation({
    mutationFn: (knockId: string) => scenaClient.approveWatchPartyKnock(knockId),
    onSuccess: updateCache,
  });

  const rejectKnock = useMutation({
    mutationFn: (knockId: string) => scenaClient.rejectWatchPartyKnock(knockId),
    onSuccess: updateCache,
  });

  const regenerateShortCode = useMutation({
    mutationFn: () => scenaClient.regenerateWatchPartyShortCode(),
    onSuccess: updateCache,
  });

  const joinRoom = useMutation({
    mutationFn: (vars: { invite: string; nickname: string }) =>
      scenaClient.joinWatchPartyRoom(vars.invite, vars.nickname),
    onSuccess: updateCache,
  });

  const leaveRoom = useMutation({
    mutationFn: () => scenaClient.leaveWatchPartyRoom(),
    onMutate: () => {
      const prev = queryClient.getQueryData<IWatchPartyState>(watchPartyKeys.state());
      if (prev) {
        queryClient.setQueryData<IWatchPartyState>(watchPartyKeys.state(), {
          ...prev,
          status: 'disconnected',
          connected: false,
          is_leader: false,
          room_code: '',
          invite_token: '',
          topic: '',
          peers: [],
          leader_disconnected: false,
        });
      }
      window.scena?.setWatchPartyActive?.(false).catch(() => {});
    },
    onSuccess: (st) => {
      updateCache({
        ...st,
        status: 'disconnected',
        connected: false,
        room_code: '',
        invite_token: '',
      });
      window.scena?.setWatchPartyActive?.(false).catch(() => {});
    },
  });

  const reconnectRoom = useMutation({
    mutationFn: () => scenaClient.reconnectWatchParty(),
    onSuccess: updateCache,
  });

  const requestSync = useMutation({
    mutationFn: () => scenaClient.requestWatchPartySync(),
    onSuccess: updateCache,
  });

  const sendMedia = useMutation({
    mutationFn: (payload: {
      source: ScenaSource;
      media_id: string;
      title: string;
      pos_ms: number;
      paused: boolean;
      extra?: Record<string, unknown>;
    }) => scenaClient.sendWatchPartyMedia(payload),
    onSuccess: updateCache,
  });

  const sendControl = useMutation({
    mutationFn: (payload: { action: 'play' | 'pause' | 'seek' | 'sync'; pos_ms: number; paused: boolean }) =>
      scenaClient.sendWatchPartyControl(payload),
    onSuccess: updateCache,
  });

  const sendChat = useMutation({
    mutationFn: (text: string) => scenaClient.sendWatchPartyChat(text),
    onSuccess: updateCache,
  });

  return {
    createRoom,
    joinRoom,
    leaveRoom,
    reconnectRoom,
    requestSync,
    sendMedia,
    sendControl,
    sendChat,
    approveKnock,
    rejectKnock,
    regenerateShortCode,
  };
}
