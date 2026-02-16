export type JobSortOption = "deadline_asc" | "deadline_desc" | "newest";

export interface JobSearchParams {
  q?: string;
  city?: string;
  ministry?: string;
  source_type?: string;
  min_experience?: number;
  max_experience?: number;
  deadline_from?: string;
  deadline_to?: string;
  include_expired?: boolean;
  include_minimal?: boolean;
  page?: number;
  page_size?: number;
  sort?: JobSortOption;
}

export interface JobSearchResult {
  title: string | null;
  ministry_department: string | null;
  bps_scale: string | null;
  city: string | null;
  deadline: string | null;
  education_required: string | null;
  experience_years: number | null;
  source_link: string;
  source_type: string;
  raw_text: string | null;
  language: string | null;
  status: string;
  is_minimal: boolean;
  extraction_error: boolean;
  raw_source: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface JobSearchResponse {
  page: number;
  page_size: number;
  total: number;
  results: JobSearchResult[];
}

export interface CityFacetItem {
  city: string;
  count: number;
}

export interface MinistryFacetItem {
  ministry_department: string;
  count: number;
}

export interface SourceTypeFacetItem {
  source_type: string;
  count: number;
}

export interface CityFacetResponse {
  results: CityFacetItem[];
}

export interface MinistryFacetResponse {
  results: MinistryFacetItem[];
}

export interface SourceTypeFacetResponse {
  results: SourceTypeFacetItem[];
}

export interface JobsStatsResponse {
  total_jobs: number;
  active_jobs: number;
  expired_jobs: number;
  unknown_jobs: number;
  expiring_in_7_days: number;
}

export interface SavedSearchItem {
  id: string;
  user_id: string;
  name: string;
  query_json: Record<string, unknown>;
  created_at: string | null;
  updated_at: string | null;
}

export interface SavedSearchListResponse {
  results: SavedSearchItem[];
}

export interface SavedSearchCreateRequest {
  name: string;
  filters: Record<string, unknown>;
}

const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/$/, "");

function buildQueryString(params: Record<string, string | number | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") {
      continue;
    }
    query.set(key, String(value));
  }
  const encoded = query.toString();
  return encoded ? `?${encoded}` : "";
}

function extractErrorMessage(payload: unknown, fallback: string): string {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
  }
  return fallback;
}

async function request<T>(
  path: string,
  params?: Record<string, string | number | undefined>,
  options?: {
    method?: "GET" | "POST" | "DELETE";
    token?: string;
    body?: unknown;
  },
): Promise<T> {
  const url = `${API_BASE_URL}${path}${params ? buildQueryString(params) : ""}`;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options?.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }
  if (options?.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(url, {
    method: options?.method ?? "GET",
    headers,
    body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
    cache: "no-store",
  });

  if (!response.ok) {
    let payload: unknown = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    const message = extractErrorMessage(payload, `API request failed (${response.status})`);
    throw new Error(message);
  }

  return (await response.json()) as T;
}

export async function fetchJobs(params: JobSearchParams): Promise<JobSearchResponse> {
  return request<JobSearchResponse>("/jobs/search", {
    q: params.q,
    city: params.city,
    ministry: params.ministry,
    source_type: params.source_type,
    min_experience: params.min_experience,
    max_experience: params.max_experience,
    deadline_from: params.deadline_from,
    deadline_to: params.deadline_to,
    include_expired: params.include_expired ? "true" : undefined,
    include_minimal: params.include_minimal === false ? "false" : undefined,
    page: params.page,
    page_size: params.page_size,
    sort: params.sort,
  });
}

export async function fetchCityFacets(): Promise<CityFacetResponse> {
  return request<CityFacetResponse>("/jobs/facets/cities");
}

export async function fetchMinistryFacets(): Promise<MinistryFacetResponse> {
  return request<MinistryFacetResponse>("/jobs/facets/ministries");
}

export async function fetchSourceTypeFacets(): Promise<SourceTypeFacetResponse> {
  return request<SourceTypeFacetResponse>("/jobs/facets/source-types");
}

export async function fetchJobsStats(): Promise<JobsStatsResponse> {
  return request<JobsStatsResponse>("/jobs/stats");
}

export async function createSavedSearch(token: string, payload: SavedSearchCreateRequest): Promise<SavedSearchItem> {
  return request<SavedSearchItem>("/saved-searches", undefined, {
    method: "POST",
    token,
    body: payload,
  });
}

export async function fetchSavedSearches(token: string): Promise<SavedSearchListResponse> {
  return request<SavedSearchListResponse>("/saved-searches", undefined, {
    method: "GET",
    token,
  });
}

export async function deleteSavedSearch(token: string, savedSearchId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/saved-searches/${savedSearchId}`, undefined, {
    method: "DELETE",
    token,
  });
}
