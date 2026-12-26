import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api'
import type { AnthemClaimResponse } from '../types'
import RedactedName from '../components/RedactedName'
import NetworkHeuristicBadge from '../components/NetworkHeuristicBadge'
import SortableTh from '../components/SortableTh'
import { compareNullable, formatCents, formatDate, maskName, networkHeuristicLabel, statusBadgeClass, type SortDir } from '../utils'
import { useYear } from '../context/YearContext'
import { useRedact } from '../context/RedactContext'

function uncoveredCents(c: AnthemClaimResponse): number {
  return c.billed - c.plan_paid - c.deductible - c.coinsurance
}

type ClaimSortKey =
  | 'patient'
  | 'provider'
  | 'service_date'
  | 'processed_date'
  | 'status'
  | 'processed_as'
  | 'billed'
  | 'allowed'
  | 'plan_paid'
  | 'deductible'
  | 'coinsurance'
  | 'uncovered'
  | 'your_cost'
  | 'matched'

export default function AnthemClaims() {
  const { year } = useYear()
  const { redact } = useRedact()
  const [filterMatched, setFilterMatched] = useState('all')
  const [filterStatus, setFilterStatus] = useState('')
  const [filterPatient, setFilterPatient] = useState('')
  const [filterProvider, setFilterProvider] = useState('')
  const [filterCost, setFilterCost] = useState('all')
  const [sortKey, setSortKey] = useState<ClaimSortKey>('service_date')
  const [sortDir, setSortDir] = useState<SortDir>('desc')

  const handleSort = (key: ClaimSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      const descDefault: ClaimSortKey[] = [
        'service_date', 'processed_date', 'billed', 'allowed', 'plan_paid',
        'deductible', 'coinsurance', 'uncovered', 'your_cost',
      ]
      setSortDir(descDefault.includes(key) ? 'desc' : 'asc')
    }
  }

  const params: Record<string, string> = { year: String(year) }
  if (filterMatched !== 'all') params.matched = filterMatched
  if (filterStatus) params.status = filterStatus

  const { data, isLoading } = useQuery({
    queryKey: ['anthem-claims', params],
    queryFn: () => api.anthemClaims.list(params),
  })

  const patients = [...new Set((data ?? []).map((c) => c.patient_name).filter(Boolean))].sort(
    (a, b) => a.localeCompare(b)
  )
  const providers = [...new Set((data ?? []).map((c) => c.provider_name).filter(Boolean))].sort(
    (a, b) => a.localeCompare(b)
  )

  const claims = [...(data ?? [])]
    .filter((c) => !filterPatient || c.patient_name === filterPatient)
    .filter((c) => !filterProvider || c.provider_name === filterProvider)
    .filter((c) => {
      if (filterCost === 'uncovered') return uncoveredCents(c) > 0
      if (filterCost === 'your_cost') return c.your_cost > 0
      if (filterCost === 'uncovered_or_your_cost') return uncoveredCents(c) > 0 || c.your_cost > 0
      return true
    })
    .sort((a, b) => {
      let cmp = 0
      switch (sortKey) {
        case 'patient': cmp = compareNullable(a.patient_name, b.patient_name, sortDir); break
        case 'provider': cmp = compareNullable(a.provider_name, b.provider_name, sortDir); break
        case 'service_date': cmp = compareNullable(a.service_date, b.service_date, sortDir); break
        case 'processed_date': cmp = compareNullable(a.processed_date, b.processed_date, sortDir); break
        case 'status': cmp = compareNullable(a.status, b.status, sortDir); break
        case 'processed_as': cmp = compareNullable(networkHeuristicLabel(a), networkHeuristicLabel(b), sortDir); break
        case 'billed': cmp = compareNullable(a.billed, b.billed, sortDir); break
        case 'allowed': cmp = compareNullable(a.allowed, b.allowed, sortDir); break
        case 'plan_paid': cmp = compareNullable(a.plan_paid, b.plan_paid, sortDir); break
        case 'deductible': cmp = compareNullable(a.deductible, b.deductible, sortDir); break
        case 'coinsurance': cmp = compareNullable(a.coinsurance, b.coinsurance, sortDir); break
        case 'uncovered': cmp = compareNullable(uncoveredCents(a), uncoveredCents(b), sortDir); break
        case 'your_cost': cmp = compareNullable(a.your_cost, b.your_cost, sortDir); break
        case 'matched': cmp = compareNullable(a.is_matched ? 1 : 0, b.is_matched ? 1 : 0, sortDir); break
      }
      if (cmp !== 0) return cmp
      return compareNullable(a.service_date, b.service_date, 'desc')
    })

  const totalDeductible = claims.reduce((s, c) => s + c.deductible, 0)
  const totalCoinsurance = claims.reduce((s, c) => s + c.coinsurance, 0)
  const totalUncovered = claims.reduce((s, c) => s + uncoveredCents(c), 0)
  const totalYourCost = claims.reduce((s, c) => s + c.your_cost, 0)

  const thCls = 'px-2.5 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wide whitespace-nowrap'

  return (
    <div>
      <h1 className="text-2xl font-bold text-gray-900 mb-6">Anthem Claims</h1>
      <div className="flex flex-wrap gap-3 mb-4">
        <select value={filterMatched} onChange={(e) => setFilterMatched(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="all">All</option>
          <option value="true">Matched</option>
          <option value="false">Unmatched</option>
        </select>
        <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="">All Statuses</option>
          <option value="Pending">Pending</option>
          <option value="Approved">Approved</option>
          <option value="Denied">Denied</option>
          <option value="Missing Info">Missing Info</option>
        </select>
        <select value={filterPatient} onChange={(e) => setFilterPatient(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="">All Patients</option>
          {patients.map((p) => (
            <option key={p} value={p}>{maskName(p, redact)}</option>
          ))}
        </select>
        <select value={filterProvider} onChange={(e) => setFilterProvider(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="">All Providers</option>
          {providers.map((p) => (
            <option key={p} value={p}>{p}</option>
          ))}
        </select>
        <select value={filterCost} onChange={(e) => setFilterCost(e.target.value)}
          className="border rounded px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500">
          <option value="all">All Costs</option>
          <option value="uncovered">Uncovered &gt; 0</option>
          <option value="your_cost">Your Cost &gt; 0</option>
          <option value="uncovered_or_your_cost">Uncovered or Your Cost &gt; 0</option>
        </select>
      </div>
      {isLoading ? <div className="text-gray-500">Loading…</div> : (
        <div className="bg-white border rounded-lg overflow-x-auto shadow-sm">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 border-b">
              <tr>
                <SortableTh label="Patient" sortKey="patient" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Provider" sortKey="provider" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Service Date" sortKey="service_date" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Processed" sortKey="processed_date" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Status" sortKey="status" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Processed As" sortKey="processed_as" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Billed" sortKey="billed" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Allowed" sortKey="allowed" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Plan Paid" sortKey="plan_paid" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Deductible" sortKey="deductible" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Coinsurance" sortKey="coinsurance" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Uncovered" sortKey="uncovered" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Your Cost" sortKey="your_cost" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
                <SortableTh label="Matched" sortKey="matched" activeKey={sortKey} dir={sortDir} onSort={handleSort} className={thCls} />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {claims.map((c) => (
                <tr key={c.claim_number} className="hover:bg-gray-50">
                  <td className="px-2.5 py-3 whitespace-nowrap">
                    <Link to={`/anthem-claims/${encodeURIComponent(c.claim_number)}`} className="font-medium text-blue-600 hover:underline"><RedactedName value={c.patient_name} /></Link>
                  </td>
                  <td className="px-2.5 py-3 text-gray-700 max-w-[180px] truncate" title={c.provider_name}>{c.provider_name}</td>
                  <td className="px-2.5 py-3 text-gray-500 whitespace-nowrap">{formatDate(c.service_date)}</td>
                  <td className="px-2.5 py-3 text-gray-500 whitespace-nowrap">{formatDate(c.processed_date)}</td>
                  <td className="px-2.5 py-3">
                    <span className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${statusBadgeClass(c.status)}`}>{c.status}</span>
                  </td>
                  <td className="px-2.5 py-3">
                    <NetworkHeuristicBadge claim={c} />
                  </td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.billed)}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.allowed)}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.plan_paid)}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.deductible)}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.coinsurance)}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(uncoveredCents(c))}</td>
                  <td className="px-2.5 py-3 whitespace-nowrap">{formatCents(c.your_cost)}</td>
                  <td className="px-2.5 py-3 text-center"><span className={c.is_matched ? 'text-green-600' : 'text-gray-300'}>✓</span></td>
                </tr>
              ))}
              {claims.length === 0 && (
                <tr><td colSpan={14} className="px-3 py-8 text-center text-gray-400">No claims imported yet</td></tr>
              )}
            </tbody>
            {claims.length > 0 && (
              <tfoot className="bg-gray-50 border-t-2 border-gray-200">
                <tr>
                  <td colSpan={9} className="px-2.5 py-3 text-xs font-semibold text-gray-500 uppercase tracking-wide">Totals ({claims.length})</td>
                  <td className="px-2.5 py-3 font-semibold whitespace-nowrap">{formatCents(totalDeductible)}</td>
                  <td className="px-2.5 py-3 font-semibold whitespace-nowrap">{formatCents(totalCoinsurance)}</td>
                  <td className="px-2.5 py-3 font-semibold whitespace-nowrap">{formatCents(totalUncovered)}</td>
                  <td className="px-2.5 py-3 font-semibold whitespace-nowrap">{formatCents(totalYourCost)}</td>
                  <td />
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
    </div>
  )
}
