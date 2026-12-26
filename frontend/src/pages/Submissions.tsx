import { useState, useMemo } from 'react'
import { Link } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import type { BenefitsSnapshotOut, ExtractionResult, SubmissionCreate, SubmissionResponse } from '../types'
import Modal from '../components/Modal'
import EscalationModal from '../components/EscalationModal'
import ClaimFilingPanel from '../components/ClaimFilingPanel'
import FileWithAnthemModal from '../components/FileWithAnthemModal'
import AlertBadge from '../components/Alert'
import RedactedName from '../components/RedactedName'
import SortableTh from '../components/SortableTh'
import {
  compareNullable, formatCents, formatDate,
  isInterestingSubmission, normalizeProvider, statusBadgeClass, statusBreakdown,
  type SortDir,
} from '../utils'
import { useYear } from '../context/YearContext'
import { useRedact } from '../context/RedactContext'

function RemainingBar({ benefits, label }: { benefits: BenefitsSnapshotOut | null; label: string }) {
  if (!benefits) return null
  const dedRemaining = benefits.deductible_limit - benefits.deductible_spent
  const oopRemaining = benefits.oop_limit - benefits.oop_spent
  return (
    <div className="text-xs text-gray-500">
      <span className="font-medium text-gray-600">{label}:</span>
      {' '}Ded remaining <span className="font-medium text-gray-800">{formatCents(dedRemaining)}</span>
      {' · '}OOP remaining <span className="font-medium text-gray-800">{formatCents(oopRemaining)}</span>
    </div>
  )
}

export function SubmissionModal({ onClose, initial, memberNames = [], providerNames = [] }: {
  onClose: () => void
  initial?: SubmissionResponse
  memberNames?: string[]
  providerNames?: string[]
}) {
  const qc = useQueryClient()
  const { year } = useYear()
  const { redact } = useRedact()
  const isEdit = !!initial

  const { data: totals } = useQuery({ queryKey: ['totals', year], queryFn: () => api.totals.get(year) })
  const { data: networkDefaults } = useQuery({
    queryKey: ['providerNetworkDefaults'],
    queryFn: api.providers.networkDefaults,
    enabled: !isEdit,
  })
  const [step, setStep] = useState<1 | 2>(1)
  const [createdId, setCreatedId] = useState<string | null>(null)
  const [extracting, setExtracting] = useState(false)
  const [extractNote, setExtractNote] = useState<string | null>(null)
  const [expectedDirty, setExpectedDirty] = useState(false)
  const [networkDirty, setNetworkDirty] = useState(false)
  const [skipUpload, setSkipUpload] = useState(false)

  const [form, setForm] = useState({
    member_name: initial?.member_name ?? '',
    provider_name: initial?.provider_name ?? '',
    service_date: initial?.service_date ?? '',
    service_date_end: initial?.service_date_end ?? '',
    amount_billed: initial ? String(initial.amount_billed / 100) : '',
    expected_reimbursement: initial ? String(initial.expected_reimbursement / 100) : '',
    network_treatment: (initial?.network_treatment ?? 'in_network_exception') as SubmissionCreate['network_treatment'],
    submitted_date: initial?.submitted_date ?? '',
    submission_method: (initial?.submission_method ?? 'portal') as SubmissionCreate['submission_method'],
    notes: initial?.notes ?? '',
  })
  const [pdfFile, setPdfFile] = useState<File | null>(null)
  const [error, setError] = useState<string | null>(null)

  // Network defaults to the provider's most recently used value (network is a
  // near-constant property of a provider). Skips edits and any manual override.
  const providerNetwork = !isEdit && !networkDirty
    ? (networkDefaults?.[normalizeProvider(form.provider_name)] as SubmissionCreate['network_treatment'] | undefined)
    : undefined
  const networkTreatment = providerNetwork ?? form.network_treatment

  // Expected Allowed defaults to 100% of billed until the user types over it
  // (or we're editing an existing submission).
  const autoExpected = useMemo(() => {
    if (isEdit) return null
    const billed = Math.round((parseFloat(form.amount_billed) || 0) * 100)
    if (!billed) return null
    return (billed / 100).toFixed(2)
  }, [form.amount_billed, isEdit])
  const expectedReimbursement = !expectedDirty && autoExpected !== null ? autoExpected : form.expected_reimbursement

  const mutation = useMutation({
    mutationFn: async () => {
      const dollars = {
        amount_billed: Math.round((parseFloat(form.amount_billed) || 0) * 100),
        expected_reimbursement: Math.round((parseFloat(expectedReimbursement) || 0) * 100),
      }
      if (isEdit) {
        return api.submissions.update(initial!.id, {
          ...form,
          service_date_end: form.service_date_end || null,
          submitted_date: form.submitted_date || undefined,
          network_treatment: networkTreatment,
          ...dollars,
        })
      } else {
        const body: SubmissionCreate = {
          member_name: form.member_name,
          provider_name: form.provider_name,
          service_date: form.service_date,
          ...(form.service_date_end ? { service_date_end: form.service_date_end } : {}),
          network_treatment: networkTreatment,
          submission_method: form.submission_method,
          notes: form.notes,
          ...(skipUpload ? { submitted_date: form.submitted_date || new Date().toISOString().slice(0, 10) } : {}),
          ...dollars,
        }
        const sub = await api.submissions.create(body)
        if (pdfFile) await api.submissions.uploadPdf(sub.id, pdfFile)
        return sub
      }
    },
    onSuccess: (result) => {
      qc.invalidateQueries({ queryKey: ['submissions'] })
      qc.invalidateQueries({ queryKey: ['submission', result.id] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['suggestions'] })
      qc.invalidateQueries({ queryKey: ['totals'] })
      qc.invalidateQueries({ queryKey: ['providerNetworkDefaults'] })
      if (isEdit || skipUpload) { onClose(); return }
      // Step 2 mounts ClaimFilingPanel, which drives Anthem's wizard for us.
      setCreatedId(result.id)
      setStep(2)
    },
    onError: (e: Error) => setError(e.message),
  })

  const confirmMutation = useMutation({
    mutationFn: () => api.submissions.update(createdId!, { submitted_date: new Date().toISOString().slice(0, 10) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['submissions'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      onClose()
    },
  })

  const abandonMutation = useMutation({
    mutationFn: async () => {
      await api.claimFiling.cancel().catch(() => {})
      await api.submissions.delete(createdId!)
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['submissions'] })
      qc.invalidateQueries({ queryKey: ['dashboard'] })
      qc.invalidateQueries({ queryKey: ['totals'] })
      onClose()
    },
  })

  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setForm((prev) => ({ ...prev, [k]: e.target.value }))

  if (step === 2) {
    return (
      <Modal title="Submit to Anthem" onClose={onClose}>
        <div className="space-y-4">
          <div className="text-sm text-green-700">{'✓'} Submission saved locally.</div>
          <ClaimFilingPanel submissionId={createdId!} />
          <p className="text-sm text-gray-600">
            Once you've submitted the claim in that window, confirm it below.
          </p>
          <div className="flex items-center justify-between gap-3 pt-2">
            <button
              onClick={() => abandonMutation.mutate()}
              disabled={abandonMutation.isPending || confirmMutation.isPending}
              className="px-3 py-2 text-sm text-red-600 hover:text-red-800 disabled:opacity-50"
            >
              {abandonMutation.isPending ? 'Deleting…' : 'Abandon & delete'}
            </button>
            <div className="flex gap-3">
              <button onClick={onClose} className="px-4 py-2 text-sm text-gray-600 hover:text-gray-800">Do it later</button>
              <button onClick={() => confirmMutation.mutate()} disabled={confirmMutation.isPending || abandonMutation.isPending}
                className="px-4 py-2 bg-blue-600 text-white rounded text-sm font-medium hover:bg-blue-700 disabled:opacity-50">
                {confirmMutation.isPending ? 'Saving…' : "I've submitted to Anthem"}
              </button>
            </div>
          </div>
        </div>
      </Modal>
    )
  }

  return (
    <Modal title={isEdit ? 'Edit Submission' : 'Add Submission'} onClose={onClose}>
      <div className="space-y-3">
        {error && <div className="text-red-600 text-sm">{error}</div>}
        {(['member_name', 'provider_name'] as const).map((key) => (
          <div key={key}>
            <label className="block text-sm font-medium text-gray-700 mb-1 capitalize">{key.replace(/_/g, ' ')}</label>
            <input
              type="text"
              value={form[key]}
              onChange={set(key)}
              list={key === 'member_name' ? 'member-options' : 'provider-options'}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
          </div>
        ))}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Service Date</label>
            <input type="date" value={form.service_date} onChange={set('service_date')}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">End Service Date <span className="text-gray-400 font-normal">(optional)</span></label>
            <input type="date" value={form.service_date_end} min={form.service_date || undefined} onChange={set('service_date_end')}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>
        </div>
        {(isEdit || skipUpload) && (
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Submitted Date</label>
            <input type="date" value={form.submitted_date} onChange={set('submitted_date')}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>
        )}
        <datalist id="member-options">
          {!redact && memberNames.map((n) => <option key={n} value={n} />)}
        </datalist>
        <datalist id="provider-options">
          {providerNames.map((n) => <option key={n} value={n} />)}
        </datalist>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Billed ($)</label>
            <input type="number" step="0.01" value={form.amount_billed}
              onChange={(e) => setForm((p) => ({ ...p, amount_billed: e.target.value }))}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Expected Allowed ($)</label>
            <input type="number" step="0.01" value={expectedReimbursement}
              onChange={(e) => { setExpectedDirty(true); setForm((p) => ({ ...p, expected_reimbursement: e.target.value })) }}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500" />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Network</label>
            <select value={networkTreatment}
              onChange={(e) => { setNetworkDirty(true); setForm((p) => ({ ...p, network_treatment: e.target.value as SubmissionCreate['network_treatment'] })) }}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="in_network_exception">In-Network Exception</option>
              <option value="out_of_network">Out-of-Network</option>
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Method</label>
            <select value={form.submission_method} onChange={set('submission_method')}
              className="w-full border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="portal">Portal</option>
              <option value="email">Email</option>
            </select>
          </div>
        </div>
        {!isEdit && (
          <>
            <label className="flex items-center gap-2 text-sm text-gray-700 select-none">
              <input
                type="checkbox"
                checked={skipUpload}
                onChange={(e) => {
                  const checked = e.target.checked
                  setSkipUpload(checked)
                  if (checked && !form.submitted_date) {
                    setForm((p) => ({ ...p, submitted_date: new Date().toISOString().slice(0, 10) }))
                  }
                }}
                className="rounded border-gray-300 focus:ring-2 focus:ring-blue-500"
              />
              Already submitted (skip upload)
            </label>
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">
                PDF ({skipUpload ? 'optional' : 'required'})
              </label>
              <div className="flex items-center gap-3">
                <input type="file" accept=".pdf" onChange={(e) => setPdfFile(e.target.files?.[0] ?? null)} className="text-sm" />
                <button
                  type="button"
                  disabled={!pdfFile || extracting}
                  onClick={async () => {
                    if (!pdfFile) return
                    setExtracting(true)
                    setExtractNote(null)
                    try {
                      const r: ExtractionResult = await api.submissions.extract(pdfFile)
                      if (!r.configured) { setExtractNote('PDF auto-fill unavailable (no API key configured).'); return }
                      if (r.error) { setExtractNote("Couldn’t read the PDF — please enter fields manually."); return }
                      setForm((p) => ({
                        ...p,
                        member_name: r.member_name ?? p.member_name,
                        provider_name: r.provider_name ?? p.provider_name,
                        service_date: r.first_service_date ?? p.service_date,
                        service_date_end: r.last_service_date ?? p.service_date_end,
                        amount_billed: r.amount_billed_cents != null ? String(r.amount_billed_cents / 100) : p.amount_billed,
                      }))
                    } catch {
                      setExtractNote("Couldn’t read the PDF — please enter fields manually.")
                    } finally {
                      setExtracting(false)
                    }
                  }}
                  className="px-3 py-1 text-sm border rounded text-blue-700 border-blue-300 hover:bg-blue-50 disabled:opacity-50">
                  {extracting ? 'Reading…' : 'Extract from PDF'}
                </button>
              </div>
              {extractNote && <div className="text-xs text-amber-700 mt-1">{extractNote}</div>}
              {!pdfFile && (
                <div className="text-xs text-gray-500 mt-1">
                  {skipUpload
                    ? 'Optionally attach the claim PDF to keep on file or extract fields.'
                    : "Attach the claim PDF — it's uploaded to Anthem for you."}
                </div>
              )}
            </div>
          </>
        )}
        {totals && (
          <div className="pt-2 pb-1 space-y-1 border-t">
            <RemainingBar benefits={totals.in_network.benefits} label="In-Network" />
            <RemainingBar benefits={totals.out_of_network.benefits} label="Out-of-Network" />
          </div>
        )}
        <div className="flex justify-end gap-3 pt-2">
          <button onClick={onClose} className="px-4 py-2 text-sm text-gray-600 hover:text-gray-800">Cancel</button>
          <button onClick={() => mutation.mutate()}
            disabled={mutation.isPending || (!isEdit && !skipUpload && !pdfFile)}
            className="px-4 py-2 bg-blue-600 text-white rounded text-sm font-medium hover:bg-blue-700 disabled:opacity-50">
            {mutation.isPending ? 'Saving…' : isEdit ? 'Save Changes' : 'Add Submission'}
          </button>
        </div>
      </div>
    </Modal>
  )
}

type SubSortKey =
  | 'member'
  | 'provider'
  | 'service_date'
  | 'billed'
  | 'expected'
  | 'submitted'
  | 'match'
  | 'status'
  | 'plan_paid'
  | 'flags'

export default function Submissions() {
  const { year } = useYear()
  const [showAdd, setShowAdd] = useState(false)
  const [editing, setEditing] = useState<SubmissionResponse | null>(null)
  const [escalating, setEscalating] = useState<SubmissionResponse | null>(null)
  const [filing, setFiling] = useState<SubmissionResponse | null>(null)
  const [filterMember, setFilterMember] = useState('')
  const [filterStatus, setFilterStatus] = useState('all')
  const [filterProvider, setFilterProvider] = useState('')
  const [hideSettled, setHideSettled] = useState(true)
  const [sortKey, setSortKey] = useState<SubSortKey>('service_date')
  const [sortDir, setSortDir] = useState<SortDir>('desc')

  const handleSort = (key: SubSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(key === 'service_date' || key === 'submitted' || key === 'billed' || key === 'expected' || key === 'plan_paid' || key === 'flags' ? 'desc' : 'asc')
    }
  }

  const params: Record<string, string> = { year: String(year) }
  if (filterMember) params.member = filterMember
  if (filterStatus !== 'all') params.status = filterStatus

  const { data, isLoading } = useQuery({
    queryKey: ['submissions', params],
    queryFn: () => api.submissions.list(params),
  })

  const memberNames = [...new Set((data ?? []).map((s) => s.member_name))].sort()
  const providerNames = [...new Set((data ?? []).map((s) => s.provider_name))].sort()
  const submissions = (data ?? [])
    .filter((s) => !filterProvider || s.provider_name === filterProvider)
    .filter((s) => !hideSettled || isInterestingSubmission(s))
    .sort((a, b) => {
      switch (sortKey) {
        case 'member': return compareNullable(a.member_name, b.member_name, sortDir)
        case 'provider': return compareNullable(a.provider_name, b.provider_name, sortDir)
        case 'service_date': return compareNullable(a.service_date, b.service_date, sortDir)
        case 'billed': return compareNullable(a.amount_billed, b.amount_billed, sortDir)
        case 'expected': return compareNullable(a.expected_reimbursement, b.expected_reimbursement, sortDir)
        case 'submitted': return compareNullable(a.submitted_date, b.submitted_date, sortDir)
        case 'match': return compareNullable(a.anthem_claim_count, b.anthem_claim_count, sortDir)
        case 'status': return compareNullable(a.anthem_claim_status, b.anthem_claim_status, sortDir)
        case 'plan_paid': return compareNullable(a.anthem_plan_paid, b.anthem_plan_paid, sortDir)
        case 'flags': return compareNullable(a.flags.length, b.flags.length, sortDir)
      }
    })

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold text-gray-900">Submissions</h1>
        <button onClick={() => setShowAdd(true)}
          className="px-4 py-2 bg-blue-600 text-white rounded text-sm font-medium hover:bg-blue-700">
          Add Submission
        </button>
      </div>
      <div className="flex gap-3 mb-4">
        <input placeholder="Filter by member…" value={filterMember} onChange={(e) => setFilterMember(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm w-48 focus:outline-none focus:ring-2 focus:ring-blue-500" />
        <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="all">All</option>
          <option value="matched">Matched</option>
          <option value="unmatched">Unmatched</option>
        </select>
        <select value={filterProvider} onChange={(e) => setFilterProvider(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="">All Providers</option>
          {providerNames.map((p) => (
            <option key={p} value={p}>{p}</option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm text-gray-700 select-none">
          <input type="checkbox" checked={hideSettled} onChange={(e) => setHideSettled(e.target.checked)}
            className="rounded border-gray-300 focus:ring-2 focus:ring-blue-500" />
          Hide resolved submissions
        </label>
      </div>
      {isLoading ? <div className="text-gray-500">Loading…</div> : (
        <div className="bg-white border rounded-lg overflow-x-auto shadow-sm">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <SortableTh label="Member" sortKey="member" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Provider" sortKey="provider" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Service Date" sortKey="service_date" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Billed" sortKey="billed" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Exp. Allowed" sortKey="expected" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Submitted" sortKey="submitted" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Match" sortKey="match" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Anthem Status" sortKey="status" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Plan Paid" sortKey="plan_paid" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <SortableTh label="Flags" sortKey="flags" activeKey={sortKey} dir={sortDir} onSort={handleSort} />
                <th className="px-3 py-3"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {submissions.map((sub) => (
                <tr key={sub.id} className="hover:bg-gray-50">
                  <td className="px-3 py-3">
                    <Link to={`/submissions/${sub.id}`} className="font-medium text-blue-600 hover:underline"><RedactedName value={sub.member_name} /></Link>
                  </td>
                  <td className="px-3 py-3 text-gray-700">{sub.provider_name}</td>
                  <td className="px-3 py-3 text-gray-500 whitespace-nowrap">
                    <div>{formatDate(sub.service_date)}</div>
                    {sub.service_date_end && sub.service_date_end !== sub.service_date && (
                      <div className="text-xs text-gray-400">– {formatDate(sub.service_date_end)}</div>
                    )}
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap">{formatCents(sub.amount_billed)}</td>
                  <td className="px-3 py-3 whitespace-nowrap">{formatCents(sub.expected_reimbursement)}</td>
                  <td className="px-3 py-3 text-gray-500 whitespace-nowrap">{formatDate(sub.submitted_date)}</td>
                  <td className="px-3 py-3">
                    <span className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${sub.anthem_claim_count > 0 ? 'bg-green-100 text-green-700' : 'bg-gray-100 text-gray-500'}`}>
                      {sub.anthem_claim_count === 0
                        ? 'Unmatched'
                        : sub.anthem_claim_count === 1
                        ? 'Matched'
                        : `Matched (${sub.anthem_claim_count})`}
                    </span>
                  </td>
                  <td className="px-3 py-3">
                    {sub.anthem_claim_status ? (
                      <span
                        title={statusBreakdown(sub.anthem_totals)}
                        className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${statusBadgeClass(sub.anthem_claim_status)}`}
                      >
                        {sub.anthem_claim_status}
                      </span>
                    ) : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap">
                    {sub.anthem_plan_paid != null ? (
                      <div>
                        <div>{formatCents(sub.anthem_plan_paid)}</div>
                        {sub.anthem_allowed != null && sub.anthem_allowed !== sub.anthem_plan_paid && (
                          <div className="text-xs text-gray-400">Allow {formatCents(sub.anthem_allowed)}</div>
                        )}
                      </div>
                    ) : <span className="text-gray-300">—</span>}
                  </td>
                  <td className="px-3 py-3">
                    <div className="flex gap-1 flex-wrap">
                      {sub.flags.map((f, i) => <AlertBadge key={i} flag={f.flag} severity={f.severity} />)}
                      {sub.escalated_at && (
                        <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-purple-100 text-purple-700">Escalated</span>
                      )}
                      {sub.resolved_at && (
                        <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-gray-200 text-gray-600">Resolved</span>
                      )}
                      {sub.superseded_by && (
                        <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-gray-200 text-gray-600">Deprecated</span>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap">
                    <div className="flex gap-3">
                      {sub.pdf_path && !sub.submitted_date && (
                        <button
                          onClick={() => setFiling(sub)}
                          className="text-xs text-gray-400 hover:text-blue-600 transition-colors"
                        >
                          File with Anthem
                        </button>
                      )}
                      <button
                        onClick={() => setEscalating(sub)}
                        className="text-xs text-gray-400 hover:text-amber-600 transition-colors"
                      >
                        Escalate
                      </button>
                      <button
                        onClick={() => setEditing(sub)}
                        className="text-xs text-gray-400 hover:text-blue-600 transition-colors"
                      >
                        Edit
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {submissions.length === 0 && (
                <tr><td colSpan={11} className="px-3 py-8 text-center text-gray-400">No submissions</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}
      {showAdd && (
        <SubmissionModal
          onClose={() => setShowAdd(false)}
          memberNames={memberNames}
          providerNames={providerNames}
        />
      )}
      {editing && (
        <SubmissionModal
          onClose={() => setEditing(null)}
          initial={editing}
          memberNames={memberNames}
          providerNames={providerNames}
        />
      )}
      {escalating && (
        <EscalationModal
          submission={escalating}
          onClose={() => setEscalating(null)}
        />
      )}
      {filing && (
        <FileWithAnthemModal
          submission={filing}
          onClose={() => setFiling(null)}
        />
      )}
    </div>
  )
}
