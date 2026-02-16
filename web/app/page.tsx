"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  type CityFacetItem,
  type JobSearchResult,
  type JobSortOption,
  type JobsStatsResponse,
  type MinistryFacetItem,
  type SourceTypeFacetItem,
  createSavedSearch,
  fetchCityFacets,
  fetchJobs,
  fetchJobsStats,
  fetchMinistryFacets,
  fetchSourceTypeFacets,
} from "@/lib/api";
import { useSupabaseSession } from "@/lib/auth";
import { getSupabaseClient } from "@/lib/supabase";

const PAGE_SIZE = 20;

type FilterState = {
  q: string;
  city: string;
  ministry: string;
  sourceType: string;
  minExperience: string;
  maxExperience: string;
  deadlineFrom: string;
  deadlineTo: string;
  includeExpired: boolean;
  hideBasicListings: boolean;
  sort: JobSortOption;
  page: number;
};

const INITIAL_FILTERS: FilterState = {
  q: "",
  city: "",
  ministry: "",
  sourceType: "",
  minExperience: "",
  maxExperience: "",
  deadlineFrom: "",
  deadlineTo: "",
  includeExpired: false,
  hideBasicListings: false,
  sort: "newest",
  page: 1,
};

function parseOptionalInt(value: string): number | undefined {
  if (!value.trim()) {
    return undefined;
  }
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed) || parsed < 0) {
    return undefined;
  }
  return parsed;
}

function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  return fallback;
}

function formatDate(dateValue: string | null): string {
  if (!dateValue) {
    return "N/A";
  }
  const parsed = new Date(dateValue);
  if (Number.isNaN(parsed.getTime())) {
    return dateValue;
  }
  return parsed.toLocaleDateString();
}

function normalizeLabel(label: string): string {
  return label
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function statusBadge(job: JobSearchResult): { label: string; className: string } {
  const normalized = (job.status || "unknown").toLowerCase();
  if (normalized === "expired") {
    return {
      label: "Expired",
      className: "border border-red-200 bg-red-50 text-red-700",
    };
  }
  if (normalized === "active") {
    return {
      label: job.deadline ? `Deadline: ${formatDate(job.deadline)}` : "Active",
      className: "border border-mint/30 bg-mint/10 text-mint",
    };
  }
  return {
    label: "Deadline unknown",
    className: "border border-amber/40 bg-amber/10 text-amber",
  };
}

function compactObject<T extends Record<string, unknown>>(value: T): T {
  const nextValue = { ...value };
  for (const [key, item] of Object.entries(nextValue)) {
    if (item === undefined || item === "") {
      delete nextValue[key as keyof T];
    }
  }
  return nextValue;
}

export default function SearchPage() {
  const [filters, setFilters] = useState<FilterState>(INITIAL_FILTERS);

  const [cities, setCities] = useState<CityFacetItem[]>([]);
  const [ministries, setMinistries] = useState<MinistryFacetItem[]>([]);
  const [sourceTypes, setSourceTypes] = useState<SourceTypeFacetItem[]>([]);
  const [stats, setStats] = useState<JobsStatsResponse | null>(null);
  const [metaLoading, setMetaLoading] = useState<boolean>(true);
  const [metaError, setMetaError] = useState<string | null>(null);

  const [results, setResults] = useState<JobSearchResult[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [searchLoading, setSearchLoading] = useState<boolean>(false);
  const [searchError, setSearchError] = useState<string | null>(null);

  const { session, loading: authLoading, isConfigured: authConfigured } = useSupabaseSession();
  const [email, setEmail] = useState<string>("");
  const [authMessage, setAuthMessage] = useState<string | null>(null);
  const [authSubmitting, setAuthSubmitting] = useState<boolean>(false);

  const [saveMessage, setSaveMessage] = useState<string | null>(null);
  const [saveSubmitting, setSaveSubmitting] = useState<boolean>(false);

  const activeRequestRef = useRef<number>(0);

  const totalPages = useMemo(() => Math.max(1, Math.ceil(total / PAGE_SIZE)), [total]);

  useEffect(() => {
    let cancelled = false;

    async function loadMetadata() {
      setMetaLoading(true);
      setMetaError(null);

      try {
        const [cityFacetRes, ministryFacetRes, sourceTypeFacetRes, statsRes] = await Promise.all([
          fetchCityFacets(),
          fetchMinistryFacets(),
          fetchSourceTypeFacets(),
          fetchJobsStats(),
        ]);

        if (cancelled) {
          return;
        }

        setCities(cityFacetRes.results);
        setMinistries(ministryFacetRes.results);
        setSourceTypes(sourceTypeFacetRes.results);
        setStats(statsRes);
      } catch (error: unknown) {
        if (!cancelled) {
          setMetaError(getErrorMessage(error, "Unable to load filters and stats."));
        }
      } finally {
        if (!cancelled) {
          setMetaLoading(false);
        }
      }
    }

    void loadMetadata();

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const debounceHandle = window.setTimeout(() => {
      const requestId = activeRequestRef.current + 1;
      activeRequestRef.current = requestId;

      async function loadSearch() {
        setSearchLoading(true);
        setSearchError(null);

        try {
          const response = await fetchJobs({
            q: filters.q || undefined,
            city: filters.city || undefined,
            ministry: filters.ministry || undefined,
            source_type: filters.sourceType || undefined,
            min_experience: parseOptionalInt(filters.minExperience),
            max_experience: parseOptionalInt(filters.maxExperience),
            deadline_from: filters.deadlineFrom || undefined,
            deadline_to: filters.deadlineTo || undefined,
            include_expired: filters.includeExpired,
            include_minimal: !filters.hideBasicListings,
            page: filters.page,
            page_size: PAGE_SIZE,
            sort: filters.sort,
          });

          if (activeRequestRef.current !== requestId) {
            return;
          }

          setResults(response.results);
          setTotal(response.total);
        } catch (error: unknown) {
          if (activeRequestRef.current !== requestId) {
            return;
          }

          setResults([]);
          setTotal(0);
          setSearchError(getErrorMessage(error, "Unable to load search results."));
        } finally {
          if (activeRequestRef.current === requestId) {
            setSearchLoading(false);
          }
        }
      }

      void loadSearch();
    }, 300);

    return () => {
      window.clearTimeout(debounceHandle);
    };
  }, [filters]);

  function updateFilter<K extends keyof Omit<FilterState, "page">>(key: K, value: FilterState[K]): void {
    setFilters((previous) => ({
      ...previous,
      [key]: value,
      page: 1,
    }));
  }

  function goToPage(nextPage: number): void {
    if (nextPage < 1 || nextPage > totalPages || nextPage === filters.page) {
      return;
    }

    setFilters((previous) => ({
      ...previous,
      page: nextPage,
    }));
  }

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
      const { error } = await supabase.auth.signInWithOtp({
        email: email.trim(),
        options: {
          emailRedirectTo: window.location.origin,
        },
      });
      if (error) {
        throw error;
      }
      setAuthMessage("Magic link sent. Check your email inbox.");
    } catch (error: unknown) {
      setAuthMessage(getErrorMessage(error, "Unable to send magic link."));
    } finally {
      setAuthSubmitting(false);
    }
  }

  async function handleLogout() {
    const supabase = getSupabaseClient();
    if (!supabase) {
      return;
    }

    setAuthSubmitting(true);
    setAuthMessage(null);
    try {
      const { error } = await supabase.auth.signOut();
      if (error) {
        throw error;
      }
      setAuthMessage("Logged out.");
    } catch (error: unknown) {
      setAuthMessage(getErrorMessage(error, "Unable to log out."));
    } finally {
      setAuthSubmitting(false);
    }
  }

  async function handleSaveSearch() {
    if (!session?.access_token) {
      setSaveMessage("Login is required to save searches.");
      return;
    }

    const name = window.prompt("Saved search name:", "My Job Search");
    if (!name || !name.trim()) {
      return;
    }

    const payload = compactObject({
      q: filters.q,
      city: filters.city,
      ministry: filters.ministry,
      source_type: filters.sourceType,
      min_experience: parseOptionalInt(filters.minExperience),
      max_experience: parseOptionalInt(filters.maxExperience),
      deadline_from: filters.deadlineFrom,
      deadline_to: filters.deadlineTo,
      include_expired: filters.includeExpired,
      include_minimal: !filters.hideBasicListings,
      sort: filters.sort,
      page_size: PAGE_SIZE,
    });

    setSaveSubmitting(true);
    setSaveMessage(null);
    try {
      await createSavedSearch(session.access_token, {
        name: name.trim(),
        filters: payload,
      });
      setSaveMessage("Search saved.");
    } catch (error: unknown) {
      setSaveMessage(getErrorMessage(error, "Unable to save search."));
    } finally {
      setSaveSubmitting(false);
    }
  }

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <p className="font-mono text-xs uppercase tracking-[0.24em] text-ink/60">Account</p>
            {!authConfigured ? (
              <p className="mt-2 text-sm text-amber">
                Set `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` to enable login.
              </p>
            ) : authLoading ? (
              <p className="mt-2 text-sm text-ink/70">Checking session...</p>
            ) : session ? (
              <p className="mt-2 text-sm text-ink/80">Signed in as {session.user.email ?? session.user.id}</p>
            ) : (
              <p className="mt-2 text-sm text-ink/70">Sign in with a magic link to save searches.</p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {session ? (
              <>
                <Link
                  href="/saved-searches"
                  className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint"
                >
                  My Saved Searches
                </Link>
                <button
                  type="button"
                  onClick={handleLogout}
                  disabled={authSubmitting}
                  className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint disabled:opacity-50"
                >
                  Logout
                </button>
              </>
            ) : (
              <>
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
              </>
            )}
          </div>
        </div>
        {authMessage ? <p className="mt-3 text-sm text-ink/70">{authMessage}</p> : null}
      </section>

      <section className="grid gap-4 sm:grid-cols-3">
        <div className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft">
          <p className="font-mono text-xs uppercase tracking-widest text-ink/50">Total Jobs</p>
          <p className="mt-2 text-2xl font-semibold text-ink">{stats?.total_jobs ?? "--"}</p>
        </div>
        <div className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft">
          <p className="font-mono text-xs uppercase tracking-widest text-ink/50">Active Jobs</p>
          <p className="mt-2 text-2xl font-semibold text-mint">{stats?.active_jobs ?? "--"}</p>
        </div>
        <div className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft">
          <p className="font-mono text-xs uppercase tracking-widest text-ink/50">Expiring (7 Days)</p>
          <p className="mt-2 text-2xl font-semibold text-amber">{stats?.expiring_in_7_days ?? "--"}</p>
        </div>
      </section>

      {metaError ? (
        <div className="rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-700">{metaError}</div>
      ) : null}

      <section className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft sm:p-6">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Search</span>
            <input
              type="text"
              value={filters.q}
              onChange={(event) => updateFilter("q", event.target.value)}
              placeholder="e.g. assistant director"
              className="rounded-lg border border-ink/20 px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">City</span>
            <select
              value={filters.city}
              onChange={(event) => updateFilter("city", event.target.value)}
              disabled={metaLoading}
              className="rounded-lg border border-ink/20 bg-white px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20 disabled:cursor-not-allowed disabled:bg-mist"
            >
              <option value="">All Cities</option>
              {cities.map((item) => (
                <option key={item.city} value={item.city}>
                  {item.city} ({item.count})
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Ministry</span>
            <select
              value={filters.ministry}
              onChange={(event) => updateFilter("ministry", event.target.value)}
              disabled={metaLoading}
              className="rounded-lg border border-ink/20 bg-white px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20 disabled:cursor-not-allowed disabled:bg-mist"
            >
              <option value="">All Ministries</option>
              {ministries.map((item) => (
                <option key={item.ministry_department} value={item.ministry_department}>
                  {item.ministry_department} ({item.count})
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Source Type</span>
            <select
              value={filters.sourceType}
              onChange={(event) => updateFilter("sourceType", event.target.value)}
              disabled={metaLoading}
              className="rounded-lg border border-ink/20 bg-white px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20 disabled:cursor-not-allowed disabled:bg-mist"
            >
              <option value="">All Source Types</option>
              {sourceTypes.map((item) => (
                <option key={item.source_type} value={item.source_type}>
                  {normalizeLabel(item.source_type)} ({item.count})
                </option>
              ))}
            </select>
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Min Experience (years)</span>
            <input
              type="number"
              min={0}
              value={filters.minExperience}
              onChange={(event) => updateFilter("minExperience", event.target.value)}
              placeholder="0"
              className="rounded-lg border border-ink/20 px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Max Experience (years)</span>
            <input
              type="number"
              min={0}
              value={filters.maxExperience}
              onChange={(event) => updateFilter("maxExperience", event.target.value)}
              placeholder="10"
              className="rounded-lg border border-ink/20 px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Deadline From</span>
            <input
              type="date"
              value={filters.deadlineFrom}
              onChange={(event) => updateFilter("deadlineFrom", event.target.value)}
              className="rounded-lg border border-ink/20 px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Deadline To</span>
            <input
              type="date"
              value={filters.deadlineTo}
              onChange={(event) => updateFilter("deadlineTo", event.target.value)}
              className="rounded-lg border border-ink/20 px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            />
          </label>

          <label className="flex flex-col gap-2 text-sm">
            <span className="font-medium text-ink/80">Sort</span>
            <select
              value={filters.sort}
              onChange={(event) => updateFilter("sort", event.target.value as JobSortOption)}
              className="rounded-lg border border-ink/20 bg-white px-3 py-2 outline-none transition focus:border-mint focus:ring-2 focus:ring-mint/20"
            >
              <option value="newest">Newest</option>
              <option value="deadline_asc">Deadline (Earliest First)</option>
              <option value="deadline_desc">Deadline (Latest First)</option>
            </select>
          </label>

          <label className="flex items-center gap-2 text-sm sm:col-span-2 lg:col-span-4">
            <input
              type="checkbox"
              checked={filters.includeExpired}
              onChange={(event) => updateFilter("includeExpired", event.target.checked)}
              className="h-4 w-4 rounded border-ink/30 text-mint focus:ring-mint/40"
            />
            <span className="font-medium text-ink/80">Include expired jobs</span>
          </label>
          <label className="flex items-center gap-2 text-sm sm:col-span-2 lg:col-span-4">
            <input
              type="checkbox"
              checked={filters.hideBasicListings}
              onChange={(event) => updateFilter("hideBasicListings", event.target.checked)}
              className="h-4 w-4 rounded border-ink/30 text-mint focus:ring-mint/40"
            />
            <span className="font-medium text-ink/80">Hide basic listings</span>
          </label>
        </div>
      </section>

      <section className="rounded-2xl border border-ink/10 bg-white p-4 shadow-soft sm:p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Results</h2>
          <div className="flex items-center gap-2">
            <p className="font-mono text-xs uppercase tracking-widest text-ink/60">{total} jobs found</p>
            <button
              type="button"
              onClick={handleSaveSearch}
              disabled={!session?.access_token || saveSubmitting}
              className="rounded-lg border border-ink/20 px-3 py-2 text-xs font-medium uppercase tracking-wider transition hover:border-mint hover:text-mint disabled:cursor-not-allowed disabled:opacity-50"
            >
              Save This Search
            </button>
          </div>
        </div>

        {saveMessage ? <p className="mb-3 text-sm text-ink/70">{saveMessage}</p> : null}

        {searchError ? (
          <div className="rounded-xl border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-700">{searchError}</div>
        ) : null}

        {searchLoading ? (
          <div className="rounded-xl border border-ink/10 bg-mist px-4 py-8 text-center text-sm text-ink/70">
            Loading jobs...
          </div>
        ) : null}

        {!searchLoading && !searchError && results.length === 0 ? (
          <div className="rounded-xl border border-ink/10 bg-mist px-4 py-8 text-center text-sm text-ink/70">
            No jobs match your current filters.
          </div>
        ) : null}

        {!searchLoading && !searchError && results.length > 0 ? (
          <div className="space-y-3">
            {results.map((job) => {
              const badge = statusBadge(job);
              return (
                <article key={job.source_link} className="rounded-xl border border-ink/10 bg-mist/60 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-base font-semibold text-ink">{job.title || "Unknown Title"}</h3>
                    <div className="flex flex-wrap items-center gap-2">
                      {job.is_minimal ? (
                        <span className="rounded-full border border-amber/30 bg-amber/10 px-2.5 py-1 text-xs font-medium text-amber">
                          Basic listing (details coming)
                        </span>
                      ) : null}
                      <span className={`rounded-full px-2.5 py-1 text-xs font-medium ${badge.className}`}>
                        {badge.label}
                      </span>
                    </div>
                  </div>
                  <div className="mt-2 grid gap-2 text-sm text-ink/75 sm:grid-cols-2 lg:grid-cols-3">
                    <p>
                      <span className="font-medium text-ink">Ministry:</span> {job.ministry_department || "N/A"}
                    </p>
                    <p>
                      <span className="font-medium text-ink">City:</span> {job.city || "N/A"}
                    </p>
                    <p>
                      <span className="font-medium text-ink">Deadline:</span> {formatDate(job.deadline)}
                    </p>
                    <p>
                      <span className="font-medium text-ink">Experience:</span>{" "}
                      {job.experience_years !== null ? `${job.experience_years} years` : "N/A"}
                    </p>
                    <p>
                      <span className="font-medium text-ink">Source Type:</span> {normalizeLabel(job.source_type)}
                    </p>
                    <p>
                      <a
                        href={job.source_link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="font-medium text-mint underline decoration-mint/40 underline-offset-4 transition hover:text-ink"
                      >
                        View Source
                      </a>
                    </p>
                  </div>
                </article>
              );
            })}
          </div>
        ) : null}

        <div className="mt-6 flex items-center justify-between rounded-xl border border-ink/10 bg-white px-4 py-3">
          <button
            type="button"
            onClick={() => goToPage(filters.page - 1)}
            disabled={filters.page <= 1 || searchLoading}
            className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint disabled:cursor-not-allowed disabled:opacity-40"
          >
            Previous
          </button>
          <p className="font-mono text-xs uppercase tracking-widest text-ink/60">
            Page {filters.page} of {totalPages}
          </p>
          <button
            type="button"
            onClick={() => goToPage(filters.page + 1)}
            disabled={filters.page >= totalPages || searchLoading}
            className="rounded-lg border border-ink/20 px-3 py-2 text-sm transition hover:border-mint hover:text-mint disabled:cursor-not-allowed disabled:opacity-40"
          >
            Next
          </button>
        </div>
      </section>
    </div>
  );
}
