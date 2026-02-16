"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  type SavedSearchItem,
  deleteSavedSearch,
  fetchSavedSearches,
} from "@/lib/api";
import { useSupabaseSession } from "@/lib/auth";
import { getSupabaseClient } from "@/lib/supabase";

function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  return fallback;
}

export default function SavedSearchesPage() {
  const { session, loading: authLoading, isConfigured: authConfigured } = useSupabaseSession();

  const [email, setEmail] = useState<string>("");
  const [authMessage, setAuthMessage] = useState<string | null>(null);
  const [authSubmitting, setAuthSubmitting] = useState<boolean>(false);

  const [items, setItems] = useState<SavedSearchItem[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      if (!session?.access_token) {
        setItems([]);
        return;
      }

      setLoading(true);
      setError(null);
      try {
        const response = await fetchSavedSearches(session.access_token);
        if (!cancelled) {
          setItems(response.results);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          setError(getErrorMessage(err, "Unable to load saved searches."));
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void load();

    return () => {
      cancelled = true;
    };
  }, [session?.access_token]);

  async function handleSendMagicLink() {
    const supabase = getSupabaseClient();
    if (!supabase) {
      setAuthMessage("Supabase auth is not configured in web/.env.local.");
      return;
    }

    if (!email.trim()) {
      setAuthMessage("Enter an email address first.");
      return;
    }

    setAuthSubmitting(true);
    setAuthMessage(null);
    try {
      const { error: signInError } = await supabase.auth.signInWithOtp({
        email: email.trim(),
        options: {
          emailRedirectTo: window.location.origin,
        },
      });
      if (signInError) {
        throw signInError;
      }
      setAuthMessage("Magic link sent. Check your inbox.");
    } catch (err: unknown) {
      setAuthMessage(getErrorMessage(err, "Unable to send magic link."));
    } finally {
      setAuthSubmitting(false);
    }
  }

  async function handleDelete(savedSearchId: string) {
    if (!session?.access_token) {
      return;
    }

    setDeletingId(savedSearchId);
    setError(null);
    try {
      await deleteSavedSearch(session.access_token, savedSearchId);
      setItems((previous) => previous.filter((item) => item.id !== savedSearchId));
    } catch (err: unknown) {
      setError(getErrorMessage(err, "Unable to delete saved search."));
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <section className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft sm:p-6">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">My Saved Searches</h2>
          <p className="mt-1 text-sm text-ink/70">Manage your stored filter sets.</p>
        </div>
        <Link
          href="/"
          className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint"
        >
          Back To Search
        </Link>
      </div>

      {!authConfigured ? (
        <p className="rounded-xl border border-amber/30 bg-amber/10 px-4 py-3 text-sm text-amber">
          Set `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` to enable login.
        </p>
      ) : null}

      {authLoading ? <p className="text-sm text-ink/70">Checking session...</p> : null}

      {!authLoading && !session ? (
        <div className="space-y-3 rounded-xl border border-ink/10 bg-mist/70 p-4">
          <p className="text-sm text-ink/75">Sign in with a magic link to see your saved searches.</p>
          <div className="flex flex-wrap gap-2">
            <input
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="you@example.com"
              className="rounded-lg border border-ink/20 px-3 py-2 text-sm outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
            <button
              type="button"
              onClick={handleSendMagicLink}
              disabled={!authConfigured || authSubmitting}
              className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint disabled:opacity-50"
            >
              Send Magic Link
            </button>
          </div>
          {authMessage ? <p className="text-sm text-ink/70">{authMessage}</p> : null}
        </div>
      ) : null}

      {session ? (
        <>
          {error ? (
            <div className="mb-3 rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div>
          ) : null}

          {loading ? <p className="text-sm text-ink/70">Loading saved searches...</p> : null}

          {!loading && items.length === 0 ? (
            <p className="rounded-xl border border-ink/10 bg-mist px-4 py-6 text-sm text-ink/70">
              You have no saved searches yet. Go back to the search page and click "Save This Search".
            </p>
          ) : null}

          {!loading && items.length > 0 ? (
            <div className="space-y-3">
              {items.map((item) => (
                <article key={item.id} className="rounded-xl border border-ink/10 bg-mist/60 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-base font-semibold text-ink">{item.name}</h3>
                      <p className="mt-1 font-mono text-xs uppercase tracking-wider text-ink/60">{item.id}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleDelete(item.id)}
                      disabled={deletingId === item.id}
                      className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-red-500 hover:text-red-600 disabled:opacity-50"
                    >
                      {deletingId === item.id ? "Deleting..." : "Delete"}
                    </button>
                  </div>

                  <pre className="mt-3 overflow-x-auto rounded-lg border border-ink/10 bg-white p-3 font-mono text-xs text-ink/80">
{JSON.stringify(item.query_json, null, 2)}
                  </pre>
                </article>
              ))}
            </div>
          ) : null}
        </>
      ) : null}
    </section>
  );
}
