// Solid.js OAuth state

import { createSignal, onSettled } from "solid-js";

import { oauthSession, type OAuthSession } from "./session";

export function useOAuthSession() {
  const [session, setSession] = createSignal<OAuthSession | null>(oauthSession.current);
  const [loading, setLoading] = createSignal(!oauthSession.loaded);

  onSettled(() => {
    const unsubscribe = oauthSession.subscribe((next) => {
      setSession(next);
      setLoading(false);
    });

    if (!oauthSession.loaded) {
      void oauthSession.load().finally(() => {
        setLoading(false);
      });
    } else {
      setSession(oauthSession.current);
      setLoading(false);
    }

    return unsubscribe;
  });

  const refresh = async (): Promise<OAuthSession | null | undefined> => {
    setLoading(true);
    try {
      return await oauthSession.load({ force: true });
    } finally {
      setLoading(false);
    }
  };

  return {
    session,
    loading,
    refresh,
    logout: oauthSession.logout,
  };
}
