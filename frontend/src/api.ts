import type {
  AnthemClaimResponse, AnthropicKeyStatus, AutomationStatus, CandidateClaim, ClaimFilingStatus,
  DashboardResponse,
  EscalationDraft, EscalationStatus, ExtractionResult, IngestSummary, MatchSuggestion,
  PlanConfig, ProviderAliasResponse, SubmissionCreate, SubmissionResponse, TotalsResponse,
} from './types'

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`/api${path}`, init)
  if (!resp.ok) {
    const text = await resp.text()
    throw new Error(`${resp.status}: ${text}`)
  }
  if (resp.status === 204) return undefined as T
  return resp.json()
}

export const api = {
  submissions: {
    list: (params?: Record<string, string>) => {
      const qs = params ? '?' + new URLSearchParams(params) : ''
      return req<SubmissionResponse[]>(`/submissions${qs}`)
    },
    get: (id: string) => req<SubmissionResponse>(`/submissions/${id}`),
    create: (body: SubmissionCreate) =>
      req<SubmissionResponse>('/submissions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }),
    update: (id: string, body: Partial<SubmissionCreate>) =>
      req<SubmissionResponse>(`/submissions/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }),
    delete: (id: string) => req<void>(`/submissions/${id}`, { method: 'DELETE' }),
    supersede: (id: string, supersededById: string) =>
      req<SubmissionResponse>(`/submissions/${id}/supersede`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ superseded_by_id: supersededById }),
      }),
    unsupersede: (id: string) =>
      req<SubmissionResponse>(`/submissions/${id}/supersede`, { method: 'DELETE' }),
    resolve: (id: string) =>
      req<SubmissionResponse>(`/submissions/${id}/resolve`, { method: 'POST' }),
    unresolve: (id: string) =>
      req<SubmissionResponse>(`/submissions/${id}/resolve`, { method: 'DELETE' }),
    uploadPdf: (id: string, file: File) => {
      const fd = new FormData()
      fd.append('file', file)
      return req<void>(`/submissions/${id}/pdf`, { method: 'POST', body: fd })
    },
    pdfUrl: (id: string) => `/api/submissions/${id}/pdf`,
    extract: (file: File) => {
      const fd = new FormData()
      fd.append('file', file)
      return req<ExtractionResult>('/submissions/extract', { method: 'POST', body: fd })
    },
    candidateClaims: (id: string, params?: { all_dates?: boolean; q?: string }) => {
      const qs = new URLSearchParams()
      if (params?.all_dates) qs.set('all_dates', 'true')
      if (params?.q) qs.set('q', params.q)
      const suffix = qs.toString() ? `?${qs.toString()}` : ''
      return req<CandidateClaim[]>(`/submissions/${id}/candidate-claims${suffix}`)
    },
  },
  anthemClaims: {
    list: (params?: Record<string, string>) => {
      const qs = params ? '?' + new URLSearchParams(params) : ''
      return req<AnthemClaimResponse[]>(`/anthem-claims${qs}`)
    },
    get: (claimNumber: string) => req<AnthemClaimResponse>(`/anthem-claims/${claimNumber}`),
  },
  matches: {
    suggestions: () => req<MatchSuggestion[]>('/matches/suggestions'),
    create: (submission_id: string, anthem_claim_number: string, match_type: string) =>
      req<unknown>('/matches', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ submission_id, anthem_claim_number, match_type }),
      }),
    createBatch: (
      submission_id: string,
      anthem_claim_numbers: string[],
      match_type: 'confirmed' | 'manual',
    ) =>
      req<{ submission_id: string; anthem_claim_numbers: string[] }>('/matches/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ submission_id, anthem_claim_numbers, match_type }),
      }),
    deleteOne: (submissionId: string, claimNumber: string) =>
      req<void>(`/matches/${submissionId}/${encodeURIComponent(claimNumber)}`, { method: 'DELETE' }),
    delete: (submissionId: string) =>
      req<void>(`/matches/${submissionId}`, { method: 'DELETE' }),
  },
  ingest: {
    uploadCsv: (file: File) => {
      const fd = new FormData()
      fd.append('file', file)
      return req<IngestSummary>('/ingest/claims-csv', { method: 'POST', body: fd })
    },
  },
  dashboard: {
    get: (year?: number) => {
      const qs = year ? `?year=${year}` : ''
      return req<DashboardResponse>(`/dashboard${qs}`)
    },
  },
  totals: {
    get: (year?: number) => {
      const qs = year ? `?year=${year}` : ''
      return req<TotalsResponse>(`/totals${qs}`)
    },
  },
  automation: {
    status: () => req<AutomationStatus>('/automation/status'),
    run: () =>
      req<{ detail: string }>('/automation/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }),
  },
  escalations: {
    draft: (id: string) =>
      req<EscalationDraft>(`/submissions/${id}/escalate/draft`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }),
    run: (id: string, message: string) =>
      req<{ detail: string }>(`/submissions/${id}/escalate/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message }),
      }),
    status: () => req<EscalationStatus>('/escalations/status'),
  },
  claimFiling: {
    run: (id: string) =>
      req<{ detail: string }>(`/submissions/${id}/file-with-anthem/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }),
    status: () => req<ClaimFilingStatus>('/claim-filing/status'),
    fillLines: () =>
      req<{ detail: string; line_count: number; total_cents: number }>('/claim-filing/fill-lines', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }),
    draftAction: (action: 'continue_draft' | 'delete_draft') =>
      req<{ detail: string }>('/claim-filing/draft-action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action }),
      }),
    cancel: () =>
      req<{ detail: string }>('/claim-filing/cancel', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      }),
  },
  providers: {
    aliases: () => req<ProviderAliasResponse[]>('/providers/aliases'),
    deleteAlias: (id: number) => req<void>(`/providers/aliases/${id}`, { method: 'DELETE' }),
    networkDefaults: () => req<Record<string, string>>('/providers/network-defaults'),
  },
  planConfig: {
    get: () => req<PlanConfig>('/settings/plan-config'),
    update: (body: PlanConfig) =>
      req<PlanConfig>('/settings/plan-config', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }),
  },
  settings: {
    anthropicKeyStatus: () => req<AnthropicKeyStatus>('/settings/anthropic-key'),
    geminiKeyStatus: () => req<AnthropicKeyStatus>('/settings/gemini-key'),
  },
}
