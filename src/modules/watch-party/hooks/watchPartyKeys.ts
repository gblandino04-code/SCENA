export const watchPartyKeys = {
  all: ['watch-party'] as const,
  state: () => [...watchPartyKeys.all, 'state'] as const,
} as const;
