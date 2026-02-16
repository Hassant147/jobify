"use client";

import { useEffect, useState } from "react";

import type { Session } from "@supabase/supabase-js";

import { getSupabaseClient } from "@/lib/supabase";

export function useSupabaseSession() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  useEffect(() => {
    const client = getSupabaseClient();
    if (!client) {
      setLoading(false);
      return;
    }

    let active = true;

    client.auth
      .getSession()
      .then(({ data }) => {
        if (active) {
          setSession(data.session ?? null);
        }
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });

    const {
      data: { subscription },
    } = client.auth.onAuthStateChange((_event, currentSession) => {
      if (active) {
        setSession(currentSession ?? null);
      }
    });

    return () => {
      active = false;
      subscription.unsubscribe();
    };
  }, []);

  return {
    session,
    loading,
    isConfigured: Boolean(getSupabaseClient()),
  };
}
