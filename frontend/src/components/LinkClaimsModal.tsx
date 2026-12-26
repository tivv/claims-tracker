import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import type { SubmissionResponse } from '../types'
import Modal from './Modal'
import { formatCents, formatDate, statusBadgeClass } from '../utils'

export default function LinkClaimsModal({
  submission,
  onClose,
}: {
  submission: SubmissionResponse
  onClose: () => void
}) {
  const qc = useQueryClient()
  const [search, setSearch] = useState('')
  const [allDates, setAllDates] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [error, setError] = useState<string | null>(null)

  const { data: candidates, isLoading } = useQuery({
    queryKey: ['candidate-claims', submission.id, { allDates, q: search }],
    queryFn: () =>
      api.submissions.candidateClaims(submission.id, {
        all_dates: allDates,
        q: search.trim() || undefined,
      }),
  })

  const linkMutation = useMutation({
    mutationFn: () =>
      api.matches.createBatch(submission.id, [...selected], 'manual'),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['submission', submission.id] })
      qc.invalidateQueries({ queryKey: ['submissions'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['suggestions'] })
      qc.invalidateQueries({ queryKey: ['anthem-claims'] })
      qc.invalidateQueries({ queryKey: ['totals'] })
      onClose()
    },
    onError: (e: Error) => setError(e.message),
  })

  const toggle = (claimNumber: string) => {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(claimNumber)) next.delete(claimNumber)
      else next.add(claimNumber)
      return next
    })
  }

  const preview = useMemo(() => {
    const existingApprovedBilled = submission.anthem_totals?.billed ?? 0
    const existingApprovedAllowed = submission.anthem_totals?.allowed ?? 0
    const existingAllBilled = submission.anthem_totals?.all_billed ?? 0

    let addedApprovedBilled = 0
    let addedApprovedAllowed = 0
    let addedAllBilled = 0
    for (const c of candidates ?? []) {
      if (!selected.has(c.claim_number)) continue
      addedAllBilled += c.billed
      if (c.status === 'Approved') {
        addedApprovedBilled += c.billed
        addedApprovedAllowed += c.allowed
      }
    }

    const totalApprovedBilled = existingApprovedBilled + addedApprovedBilled
    const totalApprovedAllowed = existingApprovedAllowed + addedApprovedAllowed
    const totalAllBilled = existingAllBilled + addedAllBilled
    const billedDiff = totalApprovedBilled - submission.amount_billed
    const allowedDiff = totalApprovedAllowed - submission.expected_reimbursement
    const billedMatches = Math.abs(billedDiff) <= 100 && totalApprovedBilled > 0

    return {
      totalApprovedBilled,
      totalApprovedAllowed,
      totalAllBilled,
      billedDiff,
      allowedDiff,
      billedMatches,
    }
  }, [candidates, selected, submission])

  return (
    <Modal title="Link Anthem Claims" onClose={onClose}>
      <div className="space-y-3">
        <div className="flex items-center gap-3">
          <input
            type="text"
            placeholder="Filter by claim # or provider…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="flex-1 border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
          />
          <label className="flex items-center gap-1.5 text-xs text-gray-600 select-none shrink-0">
            <input
              type="checkbox"
              checked={allDates}
              onChange={(e) => setAllDates(e.target.checked)}
              className="rounded border-gray-300"
            />
            All dates in year
          </label>
        </div>

        {error && <div className="text-sm text-red-600">{error}</div>}

        <div className="max-h-72 overflow-y-auto divide-y border rounded">
          {isLoading ? (
            <div className="p-4 text-sm text-gray-500">Loading unmatched claims…</div>
          ) : !candidates || candidates.length === 0 ? (
            <div className="p-4 text-sm text-gray-400 text-center">
              No unmatched claims found{allDates ? '' : ' in this date window — try "All dates in year"'}.
            </div>
          ) : (
            candidates.map((c) => {
              const checked = selected.has(c.claim_number)
              return (
                <label
                  key={c.claim_number}
                  className={`flex items-start gap-3 p-3 cursor-pointer text-sm hover:bg-gray-50 ${checked ? 'bg-blue-50/60' : ''}`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggle(c.claim_number)}
                    className="mt-1 rounded border-gray-300"
                  />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="font-mono text-xs font-medium text-gray-900">{c.claim_number}</span>
                      <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${statusBadgeClass(c.status)}`}>
                        {c.status}
                      </span>
                      {c.match_hint && (
                        <span className="text-xs px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
                          {c.match_hint}
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-gray-600 mt-1 truncate">
                      {c.provider_name} · Service {formatDate(c.service_date)}
                      {c.received_date ? ` · Received ${formatDate(c.received_date)}` : ''}
                    </div>
                  </div>
                  <div className="text-right shrink-0 text-xs">
                    <div className="font-medium text-gray-900">Billed {formatCents(c.billed)}</div>
                    <div className="text-gray-500">Paid {formatCents(c.plan_paid)}</div>
                  </div>
                </label>
              )
            })
          )}
        </div>

        {/* Sticky live reconciliation summary */}
        <div className="bg-gray-50 border rounded p-3 text-xs space-y-1">
          <div className="flex justify-between items-center">
            <span className="text-gray-600">Approved Billed (Linked + Selected)</span>
            <span className="font-medium">
              {formatCents(preview.totalApprovedBilled)} / {formatCents(submission.amount_billed)}{' '}
              {preview.billedMatches ? (
                <span className="text-green-700 font-semibold">✓ Match</span>
              ) : (
                <span className="text-amber-700">
                  ({preview.billedDiff > 0 ? '+' : ''}{formatCents(preview.billedDiff)})
                </span>
              )}
            </span>
          </div>
          {preview.totalAllBilled !== preview.totalApprovedBilled && (
            <div className="flex justify-between text-gray-500">
              <span>All Claims Billed (incl. Pending/Denied)</span>
              <span>{formatCents(preview.totalAllBilled)}</span>
            </div>
          )}
          <div className="flex justify-between items-center">
            <span className="text-gray-600">Approved Allowed vs Expected</span>
            <span className="font-medium">
              {formatCents(preview.totalApprovedAllowed)} / {formatCents(submission.expected_reimbursement)}{' '}
              {preview.allowedDiff === 0 ? (
                <span className="text-green-700 font-semibold">✓</span>
              ) : (
                <span className="text-gray-500">
                  ({preview.allowedDiff > 0 ? '+' : ''}{formatCents(preview.allowedDiff)})
                </span>
              )}
            </span>
          </div>
        </div>

        <div className="flex justify-end gap-3 pt-1">
          <button onClick={onClose} className="px-4 py-2 text-sm text-gray-600 hover:text-gray-800">
            Cancel
          </button>
          <button
            onClick={() => linkMutation.mutate()}
            disabled={selected.size === 0 || linkMutation.isPending}
            className="px-4 py-2 bg-blue-600 text-white rounded text-sm font-medium hover:bg-blue-700 disabled:opacity-50"
          >
            {linkMutation.isPending ? 'Linking…' : `Link Selected (${selected.size})`}
          </button>
        </div>
      </div>
    </Modal>
  )
}
