import type { AnthemTotals, SubmissionResponse } from './types'

export function formatCents(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`
}

/** A submission is "interesting" (worth reviewing) unless it's settled —
 *  i.e. matched to an Approved Anthem claim with no flags — or it has been
 *  manually resolved, or deprecated (superseded by a follow-up submission). */
export function isInterestingSubmission(
  s: Pick<SubmissionResponse, 'anthem_claim_status' | 'flags' | 'superseded_by' | 'resolved_at'>,
): boolean {
  if (s.resolved_at || s.superseded_by) return false
  return s.anthem_claim_status !== 'Approved' || s.flags.length > 0
}

/** Mask a personal name for demos. When `redact`, each whitespace-separated token
 *  becomes `***` (e.g. "Jordan Rivera" → "*** ***"); otherwise the value is unchanged. */
export function maskName(value: string | null | undefined, redact: boolean): string {
  if (!value) return value ?? ''
  if (!redact) return value
  return value.trim().split(/\s+/).map(() => '***').join(' ')
}

/** JS mirror of the backend `matching.normalize()` so provider lookups key
 *  identically: lowercase, collapse whitespace, strip non-alphanumerics. */
export const normalizeProvider = (s: string) =>
  s.toLowerCase().trim().replace(/\s+/g, ' ').replace(/[^a-z0-9 ]/g, '')

export function formatDate(dateStr: string | null | undefined): string {
  if (!dateStr) return '—'
  const d = dateStr.includes('T') ? new Date(dateStr) : new Date(dateStr + 'T00:00:00')
  return d.toLocaleDateString()
}

export function formatDateRange(start: string, end?: string | null): string {
  if (!end || end === start) return formatDate(start)
  return `${formatDate(start)} – ${formatDate(end)}`
}

export function statusBadgeClass(status: string | null | undefined): string {
  if (status === 'Approved') return 'bg-green-100 text-green-700'
  if (status === 'Denied' || status === 'Missing Info') return 'bg-red-100 text-red-700'
  if (status === 'Partial') return 'bg-orange-100 text-orange-800'
  return 'bg-amber-100 text-amber-700'
}

export function statusBreakdown(totals: AnthemTotals | null | undefined): string | undefined {
  if (!totals || totals.claim_count <= 1) return undefined
  const parts: string[] = []
  if (totals.approved_count > 0) parts.push(`${totals.approved_count} Approved`)
  if (totals.pending_count > 0) parts.push(`${totals.pending_count} Pending`)
  if (totals.denied_count > 0) parts.push(`${totals.denied_count} Denied`)
  if (totals.missing_info_count > 0) parts.push(`${totals.missing_info_count} Missing Info`)
  return parts.join(', ')
}

export const SEVERITY_COLORS: Record<string, string> = {
  red: 'bg-red-100 text-red-800 border-red-300',
  yellow: 'bg-amber-100 text-amber-800 border-amber-300',
  info: 'bg-blue-100 text-blue-800 border-blue-300',
}

export function computeExpected(
  billedCents: number,
  deductibleRemainingCents: number,
  oopRemainingCents: number,
  coinsurancePct: number,
): number {
  const deductibleApplied = Math.min(billedCents, Math.max(0, deductibleRemainingCents))
  const afterDeductible = billedCents - deductibleApplied
  const memberOop = Math.min(
    deductibleApplied + Math.round(afterDeductible * coinsurancePct),
    Math.max(0, oopRemainingCents),
  )
  return billedCents - memberOop
}

export const FLAG_LABELS: Record<string, string> = {
  MISSING: 'Missing',
  STALE_PENDING: 'Stale Pending',
  DENIED: 'Denied',
  NEEDS_REFILE: 'Needs Re-file',
  UNDERPAID: 'Underpaid',
  BILLED_MISMATCH: 'Billed Mismatch',
  OVERPAID: 'Overpaid',
  UNSUBMITTED: 'Unsubmitted',
  APPROVED_ZERO_PAID: 'Zero Paid',
  VANISHED: 'Vanished',
}
