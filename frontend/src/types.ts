export interface AlertOut {
  flag: string
  severity: 'red' | 'yellow' | 'info'
  details: Record<string, unknown>
}

export interface SubmissionRef {
  id: string
  provider_name: string
  service_date: string
  submitted_date: string | null
}

export type ClaimStatus = 'Pending' | 'Approved' | 'Denied' | 'Missing Info'
export type AggregateClaimStatus = ClaimStatus | 'Partial'

export interface MatchedClaim {
  claim_number: string
  claim_type: string
  patient_name: string
  service_date: string
  received_date: string | null
  processed_date: string | null
  status: ClaimStatus
  provider_name: string
  billed: number
  plan_discount: number
  allowed: number
  plan_paid: number
  additional_savings: number
  deductible: number
  coinsurance: number
  copay: number
  not_covered: number
  your_cost: number
  last_seen_at: string
  match_type: string
  matched_at: string
  inferred_network: 'in_network' | 'out_of_network' | null
  coinsurance_rate_pct: number | null
}

export interface AnthemTotals {
  claim_count: number
  approved_count: number
  pending_count: number
  denied_count: number
  missing_info_count: number
  billed: number
  plan_discount: number
  allowed: number
  plan_paid: number
  additional_savings: number
  deductible: number
  coinsurance: number
  copay: number
  not_covered: number
  your_cost: number
  all_billed: number
}

export interface SubmissionResponse {
  id: string
  member_name: string
  provider_name: string
  service_date: string
  service_date_end: string | null
  amount_billed: number
  expected_reimbursement: number
  network_treatment: 'in_network_exception' | 'out_of_network'
  submitted_date: string | null
  submission_method: 'portal' | 'email'
  pdf_path: string | null
  notes: string | null
  escalated_at: string | null
  resolved_at: string | null
  created_at: string
  updated_at: string
  matched_claims: MatchedClaim[]
  anthem_totals: AnthemTotals | null
  anthem_claim_count: number
  anthem_claim_status: AggregateClaimStatus | null
  anthem_allowed: number | null
  anthem_plan_paid: number | null
  superseded_by: SubmissionRef | null
  supersedes: SubmissionRef[]
  flags: AlertOut[]
}

export interface SubmissionCreate {
  member_name: string
  provider_name: string
  service_date: string
  service_date_end?: string | null
  amount_billed: number
  expected_reimbursement: number
  network_treatment: 'in_network_exception' | 'out_of_network'
  submitted_date?: string
  submission_method: 'portal' | 'email'
  notes?: string
}

export interface AnthemClaimResponse {
  claim_number: string
  claim_type: string
  patient_name: string
  service_date: string
  received_date: string | null
  processed_date: string | null
  status: 'Pending' | 'Approved' | 'Denied' | 'Missing Info'
  provider_name: string
  billed: number
  plan_discount: number
  allowed: number
  plan_paid: number
  additional_savings: number
  deductible: number
  coinsurance: number
  copay: number
  not_covered: number
  your_cost: number
  first_seen_at: string
  last_seen_at: string
  is_matched: boolean
  matched_submission_id: string | null
  inferred_network: 'in_network' | 'out_of_network' | null
  coinsurance_rate_pct: number | null
}

export interface CandidateClaim extends AnthemClaimResponse {
  match_hint: string | null
}

export interface MatchSuggestion {
  submission: SubmissionResponse
  candidates: AnthemClaimResponse[]
  recommended_claim_numbers: string[]
}

export interface IngestSummary {
  new: number
  updated: number
  auto_matched: number
  suggestions: number
}

export interface DashboardCounts {
  missing: number
  stale_pending: number
  denied: number
  needs_refile: number
  underpaid: number
  billed_mismatch: number
  processed_as_oon: number
  overpaid: number
  unsubmitted: number
  vanished: number
}

export interface DashboardAlert {
  submission_id: string
  flag: string
  severity: string
  details: Record<string, unknown>
}

export interface DashboardResponse {
  counts: DashboardCounts
  alerts: DashboardAlert[]
}

export interface PlanConfig {
  in_network_coinsurance_pct: number
  out_of_network_coinsurance_pct: number
}

export interface BenefitsSnapshotOut {
  deductible_limit: number
  deductible_spent: number
  oop_limit: number
  oop_spent: number
}

export interface CsvRollup {
  deductible_sum: number
  coinsurance_sum: number
  total_sum: number
}

export interface NetworkTotals {
  benefits: BenefitsSnapshotOut | null
  csv_rollup: CsvRollup
  deductible_diff: number
  oop_diff: number
  has_drift: boolean
}

export interface TotalsResponse {
  in_network: NetworkTotals
  out_of_network: NetworkTotals
}

export interface AutomationStatus {
  status: 'idle' | 'running' | 'complete' | 'failed'
  last_run_at: string | null
  summary: Record<string, unknown> | null
}

export interface EscalationDraft {
  message: string
}

export interface EscalationStatus {
  status: 'idle' | 'running' | 'complete' | 'failed'
  submission_id: string | null
  last_run_at: string | null
  summary: Record<string, unknown> | null
}

export interface ClaimFilingHandoff {
  stage:
    | 'draft_blocked'
    | 'resuming_draft'
    | 'deleting_draft'
    | 'handoff'
    | 'mismatch'
    | 'unexpected_lines'
    | 'filling'
    | 'fixing_locations'
    | 'filled'
  draft_summary?: string
  anthem_total_cents: number
  expected_total_cents: number | null
  llm_total_cents?: number
  anthem_line_count: number
  llm_line_count?: number
  added?: number
  total_to_add?: number
  fixed_locations?: number
  total_to_fix_locations?: number
  missing_locations?: number
  skipped?: string[]
  unexpected_lines?: string[]
  mismatch?: boolean
}

export interface ClaimFilingStatus {
  status: 'idle' | 'running' | 'complete' | 'failed'
  submission_id: string | null
  last_run_at: string | null
  summary: Record<string, unknown> | null
  handoff?: ClaimFilingHandoff | null
}

export interface ProviderAliasResponse {
  id: number
  canonical_name: string
  anthem_name: string
  confirmed_at: string
}

export interface ExtractionResult {
  configured: boolean
  error: string | null
  member_name: string | null
  provider_name: string | null
  first_service_date: string | null
  last_service_date: string | null
  amount_billed_cents: number | null
}

export interface AnthropicKeyStatus {
  configured: boolean
}
