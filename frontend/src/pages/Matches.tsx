import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import type { AnthemClaimResponse, MatchSuggestion } from '../types'
import RedactedName from '../components/RedactedName'
import { formatCents, formatDate, formatDateRange, statusBadgeClass } from '../utils'

function ClaimSummaryBody({ claim }: { claim: AnthemClaimResponse }) {
  return (
    <div className="text-sm space-y-1 flex-1 min-w-0">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="font-medium text-gray-900">{claim.provider_name}</span>
        <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${statusBadgeClass(claim.status)}`}>
          {claim.status}
        </span>
      </div>
      <div className="text-gray-500 text-xs">
        <span className="font-mono">{claim.claim_number}</span> · Service {formatDate(claim.service_date)}
        {claim.received_date ? ` · Received ${formatDate(claim.received_date)}` : ''}
      </div>
      <div className="flex gap-4 text-xs text-gray-600">
        <span>Billed: {formatCents(claim.billed)}</span>
        <span>Plan Paid: {formatCents(claim.plan_paid)}</span>
      </div>
    </div>
  )
}

function SuggestionCard({ suggestion }: { suggestion: MatchSuggestion }) {
  const qc = useQueryClient()
  const { submission, candidates, recommended_claim_numbers } = suggestion
  const isSimpleSingle = candidates.length === 1 && submission.anthem_claim_count === 0

  const [selected, setSelected] = useState<Set<string>>(() => new Set(recommended_claim_numbers))

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['suggestions'] })
    qc.invalidateQueries({ queryKey: ['submissions'] })
    qc.invalidateQueries({ queryKey: ['submission', submission.id] })
    qc.invalidateQueries({ queryKey: ['dashboard'] })
    qc.invalidateQueries({ queryKey: ['anthem-claims'] })
    qc.invalidateQueries({ queryKey: ['totals'] })
  }

  const singleMutation = useMutation({
    mutationFn: (claimNumber: string) =>
      api.matches.create(submission.id, claimNumber, 'confirmed'),
    onSuccess: invalidate,
  })

  const batchMutation = useMutation({
    mutationFn: () =>
      api.matches.createBatch(submission.id, [...selected], 'confirmed'),
    onSuccess: invalidate,
  })

  const toggle = (claimNumber: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(claimNumber)) next.delete(claimNumber)
      else next.add(claimNumber)
      return next
    })
  }

  const subtotal = useMemo(() => {
    const existingApprovedBilled = submission.anthem_totals?.billed ?? 0
    let selectedBilled = 0
    for (const c of candidates) {
      if (selected.has(c.claim_number)) {
        selectedBilled += c.billed
      }
    }
    const combined = existingApprovedBilled + selectedBilled
    const diff = combined - submission.amount_billed
    return { combined, diff, exact: Math.abs(diff) <= 100 && combined > 0 }
  }, [candidates, selected, submission])

  return (
    <div className="bg-white border rounded-lg shadow-sm overflow-hidden">
      <div className="grid grid-cols-1 md:grid-cols-2 divide-y md:divide-y-0 md:divide-x">
        <div className="p-5">
          <div className="text-xs font-semibold text-gray-400 uppercase mb-3">My Submission</div>
          <div className="text-sm space-y-1">
            <Link to={`/submissions/${submission.id}`} className="font-medium text-blue-600 hover:underline">
              {submission.provider_name}
            </Link>
            <div className="text-gray-500">
              <RedactedName value={submission.member_name} /> · {formatDateRange(submission.service_date, submission.service_date_end)}
            </div>
            <div className="text-gray-600">
              Billed: {formatCents(submission.amount_billed)} · Expected: {formatCents(submission.expected_reimbursement)}
            </div>
            {submission.anthem_claim_count > 0 && submission.anthem_totals && (
              <div className="mt-3 pt-2 border-t text-xs text-gray-500">
                Already linked: <span className="font-medium text-gray-700">{submission.anthem_claim_count} claim{submission.anthem_claim_count === 1 ? '' : 's'}</span>{' '}
                ({formatCents(submission.anthem_totals.billed)} approved billed · {formatCents(submission.anthem_totals.plan_paid)} paid)
              </div>
            )}
          </div>
        </div>
        <div className="p-5">
          <div className="text-xs font-semibold text-gray-400 uppercase mb-3">
            {candidates.length === 1 ? 'Anthem Claim' : `${candidates.length} Candidates — Select one or more`}
          </div>
          {isSimpleSingle ? (
            <div>
              <div className="bg-gray-50 border rounded p-3">
                <ClaimSummaryBody claim={candidates[0]} />
              </div>
              <button
                onClick={() => singleMutation.mutate(candidates[0].claim_number)}
                disabled={singleMutation.isPending}
                className="mt-2 w-full py-1.5 bg-green-600 text-white rounded text-xs font-medium hover:bg-green-700 disabled:opacity-50"
              >
                {singleMutation.isPending ? 'Confirming…' : 'Confirm Match'}
              </button>
            </div>
          ) : (
            <div className="space-y-2">
              {candidates.map((c) => {
                const checked = selected.has(c.claim_number)
                return (
                  <label
                    key={c.claim_number}
                    className={`flex items-start gap-3 border rounded p-3 cursor-pointer ${checked ? 'bg-green-50/70 border-green-300' : 'bg-gray-50 hover:bg-gray-100/70'}`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggle(c.claim_number)}
                      className="mt-1 rounded border-gray-300"
                    />
                    <ClaimSummaryBody claim={c} />
                  </label>
                )
              })}
              <div className="pt-2 flex items-center justify-between gap-3 text-xs">
                <div className="text-gray-600">
                  Total Billed: <span className="font-medium text-gray-900">{formatCents(subtotal.combined)}</span> / {formatCents(submission.amount_billed)}
                  {subtotal.exact ? (
                    <span className="ml-1.5 text-green-700 font-semibold">✓ Match</span>
                  ) : selected.size > 0 ? (
                    <span className="ml-1.5 text-amber-700">
                      ({subtotal.diff > 0 ? '+' : ''}{formatCents(subtotal.diff)})
                    </span>
                  ) : null}
                </div>
                <button
                  onClick={() => batchMutation.mutate()}
                  disabled={selected.size === 0 || batchMutation.isPending}
                  className="px-3 py-1.5 bg-green-600 text-white rounded text-xs font-medium hover:bg-green-700 disabled:opacity-50 shrink-0"
                >
                  {batchMutation.isPending ? 'Confirming…' : `Confirm Selected (${selected.size})`}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

export default function Matches() {
  const { data, isLoading } = useQuery({ queryKey: ['suggestions'], queryFn: api.matches.suggestions })

  if (isLoading) return <div className="text-gray-500">Loading…</div>
  const suggestions = data ?? []
  return (
    <div>
      <h1 className="text-2xl font-bold text-gray-900 mb-6">Match Review</h1>
      {suggestions.length === 0 ? (
        <div className="text-center py-12 text-gray-400">No pending matches to review</div>
      ) : (
        <div className="space-y-6">
          {suggestions.map((s) => (
            <SuggestionCard
              key={`${s.submission.id}:${s.candidates.map((c) => c.claim_number).join(',')}`}
              suggestion={s}
            />
          ))}
        </div>
      )}
    </div>
  )
}
