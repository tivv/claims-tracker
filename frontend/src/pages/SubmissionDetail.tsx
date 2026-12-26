import { useState } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import AlertBadge from '../components/Alert'
import LinkClaimsModal from '../components/LinkClaimsModal'
import Modal from '../components/Modal'
import NetworkHeuristicBadge from '../components/NetworkHeuristicBadge'
import { SubmissionModal } from './Submissions'
import { formatCents, formatDate, formatDateRange, maskName, statusBadgeClass, statusBreakdown } from '../utils'
import { useRedact } from '../context/RedactContext'
import { useYear } from '../context/YearContext'
import type { SubmissionResponse } from '../types'

function DiffTag({ diff, matchTolerance = 0 }: { diff: number; matchTolerance?: number }) {
  if (Math.abs(diff) <= matchTolerance) {
    return <span className="ml-1.5 text-xs font-medium text-green-700">✓ Matches</span>
  }
  const color = diff < 0 ? 'text-amber-700' : 'text-blue-700'
  return (
    <span className={`ml-1.5 text-xs font-medium ${color}`}>
      ({diff > 0 ? '+' : ''}{formatCents(diff)})
    </span>
  )
}

export default function SubmissionDetail() {
  const { id } = useParams<{ id: string }>()
  const { redact } = useRedact()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [editing, setEditing] = useState(false)
  const [editingSubmission, setEditingSubmission] = useState(false)
  const [notes, setNotes] = useState('')
  const [deprecating, setDeprecating] = useState(false)
  const [linking, setLinking] = useState(false)

  const { data: sub, isLoading } = useQuery({
    queryKey: ['submission', id],
    queryFn: () => api.submissions.get(id!),
    enabled: !!id,
  })

  const invalidateAll = () => {
    qc.invalidateQueries({ queryKey: ['submission', id] })
    qc.invalidateQueries({ queryKey: ['submissions'] })
    qc.invalidateQueries({ queryKey: ['dashboard'] })
    qc.invalidateQueries({ queryKey: ['suggestions'] })
    qc.invalidateQueries({ queryKey: ['anthem-claims'] })
    qc.invalidateQueries({ queryKey: ['totals'] })
  }

  const deleteMutation = useMutation({
    mutationFn: () => api.submissions.delete(id!),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['submissions'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      navigate('/submissions')
    },
  })

  const unlinkOneMutation = useMutation({
    mutationFn: (claimNumber: string) => api.matches.deleteOne(id!, claimNumber),
    onSuccess: invalidateAll,
  })

  const updateMutation = useMutation({
    mutationFn: () => api.submissions.update(id!, { notes }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['submission', id] }); setEditing(false) },
  })

  const unsupersedeMutation = useMutation({
    mutationFn: () => api.submissions.unsupersede(id!),
    onSuccess: invalidateAll,
  })

  const resolveMutation = useMutation({
    mutationFn: () => api.submissions.resolve(id!),
    onSuccess: invalidateAll,
  })

  const unresolveMutation = useMutation({
    mutationFn: () => api.submissions.unresolve(id!),
    onSuccess: invalidateAll,
  })

  if (isLoading) return <div className="text-gray-500">Loading…</div>
  if (!sub) return <div className="text-red-600">Submission not found</div>

  const totals = sub.anthem_totals
  const breakdown = statusBreakdown(totals)

  return (
    <div>
      <div className="flex items-center gap-4 mb-6">
        <Link to="/submissions" className="text-blue-600 text-sm hover:underline">← Back</Link>
        <h1 className="text-2xl font-bold text-gray-900 flex-1">
          {sub.provider_name} — {formatDateRange(sub.service_date, sub.service_date_end)}
        </h1>
        <div className="flex gap-2">
          <button onClick={() => setEditingSubmission(true)}
            className="px-3 py-1.5 text-sm border border-gray-300 rounded hover:bg-gray-50">Edit</button>
          {!sub.resolved_at && !sub.superseded_by && (
            <>
              <button onClick={() => resolveMutation.mutate()} disabled={resolveMutation.isPending}
                className="px-3 py-1.5 text-sm border border-gray-300 rounded hover:bg-gray-50 disabled:opacity-50">Resolve</button>
              <button onClick={() => setDeprecating(true)}
                className="px-3 py-1.5 text-sm border border-gray-300 rounded hover:bg-gray-50">Deprecate</button>
            </>
          )}
          <button onClick={() => { if (window.confirm('Delete this submission?')) deleteMutation.mutate() }}
            className="px-3 py-1.5 text-sm bg-red-600 text-white rounded hover:bg-red-700">Delete</button>
        </div>
      </div>
      {sub.resolved_at && (
        <div className="mb-6 flex items-center justify-between gap-4 bg-gray-100 border border-gray-200 rounded-lg px-4 py-3 text-sm">
          <div className="text-gray-700">
            Resolved {formatDate(sub.resolved_at)} — no further action needed. It raises no
            alerts, and will reopen automatically if Anthem's data gives it a new flag.
          </div>
          <button onClick={() => unresolveMutation.mutate()} disabled={unresolveMutation.isPending}
            className="shrink-0 px-3 py-1.5 text-sm border border-gray-300 rounded bg-white hover:bg-gray-50 disabled:opacity-50">Undo</button>
        </div>
      )}
      {sub.superseded_by && (
        <div className="mb-6 flex items-center justify-between gap-4 bg-gray-100 border border-gray-200 rounded-lg px-4 py-3 text-sm">
          <div className="text-gray-700">
            Deprecated — superseded by{' '}
            <Link to={`/submissions/${sub.superseded_by.id}`} className="text-blue-600 font-medium hover:underline">
              {sub.superseded_by.provider_name} — {formatDate(sub.superseded_by.submitted_date ?? sub.superseded_by.service_date)}
            </Link>
          </div>
          <button onClick={() => unsupersedeMutation.mutate()}
            className="shrink-0 px-3 py-1.5 text-sm border border-gray-300 rounded bg-white hover:bg-gray-50">Undo</button>
        </div>
      )}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border rounded-lg p-6 shadow-sm self-start">
          <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide mb-4">My Submission</h2>
          <dl className="space-y-3 text-sm">
            {([
              ['Member', maskName(sub.member_name, redact)],
              ['Provider', sub.provider_name],
              ['Service Date', formatDateRange(sub.service_date, sub.service_date_end)],
              ['Submitted', formatDate(sub.submitted_date)],
              ['Method', sub.submission_method],
              ['Billed', formatCents(sub.amount_billed)],
              ['Expected Allowed', formatCents(sub.expected_reimbursement)],
              ['Network', sub.network_treatment === 'in_network_exception' ? 'In-Network Exception' : 'Out-of-Network'],
            ] as [string, string][]).map(([label, value]) => (
              <div key={label} className="flex justify-between">
                <dt className="text-gray-500">{label}</dt>
                <dd className="font-medium text-gray-900">{value}</dd>
              </div>
            ))}
          </dl>
          {sub.flags.length > 0 && (
            <div className="mt-4 pt-4 border-t flex gap-2 flex-wrap">
              {sub.flags.map((f, i) => <AlertBadge key={i} flag={f.flag} severity={f.severity} />)}
            </div>
          )}
          {sub.supersedes && sub.supersedes.length > 0 && (
            <div className="mt-4 pt-4 border-t text-sm">
              <span className="text-gray-500">Supersedes: </span>
              {sub.supersedes.map((s, i) => (
                <span key={s.id}>
                  {i > 0 && ', '}
                  <Link to={`/submissions/${s.id}`} className="text-blue-600 hover:underline">
                    {s.provider_name} — {formatDate(s.submitted_date ?? s.service_date)}
                  </Link>
                </span>
              ))}
            </div>
          )}
          <div className="mt-4 pt-4 border-t">
            {editing ? (
              <div className="space-y-2">
                <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={3}
                  className="w-full border rounded px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
                <div className="flex gap-2">
                  <button onClick={() => updateMutation.mutate()} className="px-3 py-1.5 bg-blue-600 text-white rounded text-sm">Save</button>
                  <button onClick={() => setEditing(false)} className="px-3 py-1.5 text-gray-600 text-sm">Cancel</button>
                </div>
              </div>
            ) : (
              <div className="flex items-start justify-between gap-2">
                <p className="text-sm text-gray-600 flex-1">{sub.notes || <span className="text-gray-400 italic">No notes</span>}</p>
                <button onClick={() => { setNotes(sub.notes ?? ''); setEditing(true) }} className="text-xs text-blue-600 hover:underline shrink-0">Edit</button>
              </div>
            )}
          </div>
          {sub.pdf_path && (
            <div className="mt-4 pt-4 border-t">
              <a href={api.submissions.pdfUrl(sub.id)} target="_blank" rel="noreferrer" className="text-sm text-blue-600 hover:underline">Download PDF →</a>
            </div>
          )}
        </div>

        <div className="bg-white border rounded-lg p-6 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-semibold text-gray-500 uppercase tracking-wide">
                Anthem {sub.anthem_claim_count === 1 ? 'Claim' : `Claims (${sub.anthem_claim_count})`}
              </h2>
              {sub.anthem_claim_status && (
                <span
                  title={breakdown}
                  className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${statusBadgeClass(sub.anthem_claim_status)}`}
                >
                  {sub.anthem_claim_status}
                </span>
              )}
            </div>
            <button
              onClick={() => setLinking(true)}
              className="px-3 py-1 text-xs font-medium border border-blue-300 text-blue-700 rounded hover:bg-blue-50"
            >
              + Link Claims
            </button>
          </div>

          {sub.matched_claims.length === 0 ? (
            <div className="text-gray-400 text-sm py-8 text-center">
              Not matched yet.
              <div className="mt-2 flex items-center justify-center gap-4">
                <button onClick={() => setLinking(true)} className="text-blue-600 hover:underline text-sm">
                  Link manually
                </button>
                <Link to="/matches" className="text-blue-600 hover:underline text-sm">
                  Review suggestions →
                </Link>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              {totals && (
                <div className="bg-gray-50 border rounded-lg p-4 space-y-2 text-sm">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide">
                      Reconciliation Totals {totals.approved_count > 0 && totals.approved_count < totals.claim_count ? '(Approved Only)' : ''}
                    </span>
                    {breakdown && <span className="text-xs text-gray-500">{breakdown}</span>}
                  </div>
                  <div className="flex justify-between">
                    <span className="text-gray-600">Billed</span>
                    <span className="font-medium text-gray-900">
                      {formatCents(totals.billed)}
                      {totals.approved_count > 0 && (
                        <DiffTag diff={totals.billed - sub.amount_billed} matchTolerance={100} />
                      )}
                    </span>
                  </div>
                  {totals.all_billed !== totals.billed && (
                    <div className="flex justify-between text-xs text-gray-500">
                      <span>All Linked Billed (incl. non-Approved)</span>
                      <span>{formatCents(totals.all_billed)}</span>
                    </div>
                  )}
                  <div className="flex justify-between">
                    <span className="text-gray-600">Allowed</span>
                    <span className="font-medium text-gray-900">
                      {formatCents(totals.allowed)}
                      {totals.approved_count > 0 && (
                        <DiffTag diff={totals.allowed - sub.expected_reimbursement} />
                      )}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-gray-600">Plan Paid</span>
                    <span className="font-medium text-gray-900">{formatCents(totals.plan_paid)}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 pt-2 border-t text-xs text-gray-600">
                    <div>
                      <span className="text-gray-400 block">Deductible</span>
                      <span className="font-medium text-gray-900">{formatCents(totals.deductible)}</span>
                    </div>
                    <div>
                      <span className="text-gray-400 block">Coinsurance</span>
                      <span className="font-medium text-gray-900">{formatCents(totals.coinsurance)}</span>
                    </div>
                    <div>
                      <span className="text-gray-400 block">Your Cost</span>
                      <span className="font-medium text-gray-900">{formatCents(totals.your_cost)}</span>
                    </div>
                  </div>
                </div>
              )}

              <div className="space-y-3">
                {sub.matched_claims.map((claim) => (
                  <div key={claim.claim_number} className="border rounded-lg p-4 text-sm space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <Link
                          to={`/anthem-claims/${encodeURIComponent(claim.claim_number)}`}
                          className="font-mono font-medium text-blue-600 hover:underline truncate"
                        >
                          {claim.claim_number}
                        </Link>
                        <span className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${statusBadgeClass(claim.status)}`}>
                          {claim.status}
                        </span>
                        <NetworkHeuristicBadge claim={claim} />
                      </div>
                      <button
                        onClick={() => unlinkOneMutation.mutate(claim.claim_number)}
                        disabled={unlinkOneMutation.isPending}
                        className="text-xs text-gray-400 hover:text-red-600 disabled:opacity-50 shrink-0"
                      >
                        Unlink
                      </button>
                    </div>
                    <div className="text-xs text-gray-500">
                      {claim.provider_name} · Service {formatDate(claim.service_date)}
                      {claim.received_date ? ` · Received ${formatDate(claim.received_date)}` : ''}
                      {claim.processed_date ? ` · Processed ${formatDate(claim.processed_date)}` : ''}
                    </div>
                    <div className="grid grid-cols-6 gap-2 pt-1 text-xs">
                      <div>
                        <span className="text-gray-400 block">Billed</span>
                        <span className="font-medium text-gray-900">{formatCents(claim.billed)}</span>
                      </div>
                      <div>
                        <span className="text-gray-400 block">Allowed</span>
                        <span className="font-medium text-gray-900">{formatCents(claim.allowed)}</span>
                      </div>
                      <div>
                        <span className="text-gray-400 block">Plan Paid</span>
                        <span className="font-medium text-gray-900">{formatCents(claim.plan_paid)}</span>
                      </div>
                      <div>
                        <span className="text-gray-400 block">Deductible</span>
                        <span className="text-gray-700">{formatCents(claim.deductible)}</span>
                      </div>
                      <div>
                        <span className="text-gray-400 block">Coinsurance</span>
                        <span className="text-gray-700">{formatCents(claim.coinsurance)}</span>
                      </div>
                      <div>
                        <span className="text-gray-400 block">Your Cost</span>
                        <span className="text-gray-700">{formatCents(claim.your_cost)}</span>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>

      {editingSubmission && (
        <SubmissionModal initial={sub} onClose={() => setEditingSubmission(false)} />
      )}
      {linking && (
        <LinkClaimsModal submission={sub} onClose={() => setLinking(false)} />
      )}
      {deprecating && (
        <DeprecateModal submission={sub} onClose={() => setDeprecating(false)} onDone={invalidateAll} />
      )}
    </div>
  )
}

function DeprecateModal({ submission, onClose, onDone }: {
  submission: SubmissionResponse
  onClose: () => void
  onDone: () => void
}) {
  const { year } = useYear()
  const { redact } = useRedact()

  const { data, isLoading } = useQuery({
    queryKey: ['submissions', { member: submission.member_name, year }],
    queryFn: () => api.submissions.list({ member: submission.member_name, year: String(year) }),
  })

  const supersedeMutation = useMutation({
    mutationFn: (successorId: string) => api.submissions.supersede(submission.id, successorId),
    onSuccess: () => { onDone(); onClose() },
  })

  const candidates = (data ?? []).filter((s) => s.id !== submission.id)

  return (
    <Modal title="Deprecate submission" onClose={onClose}>
      <p className="text-sm text-gray-600 mb-4">
        Pick the submission that follows this one up. This submission will be marked deprecated
        and will stop raising alerts.
      </p>
      {isLoading ? (
        <div className="text-gray-500 text-sm">Loading…</div>
      ) : candidates.length === 0 ? (
        <div className="text-gray-400 text-sm">
          No other submissions for {maskName(submission.member_name, redact)} to point to.
        </div>
      ) : (
        <div className="space-y-2">
          {candidates.map((c) => (
            <button
              key={c.id}
              onClick={() => supersedeMutation.mutate(c.id)}
              disabled={supersedeMutation.isPending}
              className="w-full text-left border rounded px-3 py-2 text-sm hover:bg-gray-50 disabled:opacity-50"
            >
              <div className="font-medium text-gray-900">{c.provider_name}</div>
              <div className="text-gray-500">
                Service {formatDateRange(c.service_date, c.service_date_end)} · Submitted {formatDate(c.submitted_date)} · {formatCents(c.amount_billed)}
              </div>
            </button>
          ))}
        </div>
      )}
      {supersedeMutation.isError && (
        <div className="mt-3 text-sm text-red-600">Failed to deprecate. Please try again.</div>
      )}
    </Modal>
  )
}
