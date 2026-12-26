import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'
import { useRedact } from '../context/RedactContext'
import SortableTh from '../components/SortableTh'
import { compareNullable, type SortDir } from '../utils'

type AliasSortKey = 'canonical_name' | 'anthem_name'

export default function Settings() {
  const qc = useQueryClient()
  const { redact, toggle } = useRedact()
  const { data: aliases, isLoading } = useQuery({ queryKey: ['aliases'], queryFn: api.providers.aliases })
  const [aliasSortKey, setAliasSortKey] = useState<AliasSortKey>('canonical_name')
  const [aliasSortDir, setAliasSortDir] = useState<SortDir>('asc')
  const handleAliasSort = (key: AliasSortKey) => {
    if (aliasSortKey === key) setAliasSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    else { setAliasSortKey(key); setAliasSortDir('asc') }
  }
  const sortedAliases = [...(aliases ?? [])].sort((a, b) =>
    compareNullable(a[aliasSortKey], b[aliasSortKey], aliasSortDir)
  )
  const deleteMutation = useMutation({
    mutationFn: (id: number) => api.providers.deleteAlias(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['aliases'] }),
  })

  const { data: planConfig } = useQuery({ queryKey: ['planConfig'], queryFn: api.planConfig.get })
  const { data: anthropicKey } = useQuery({ queryKey: ['anthropicKey'], queryFn: api.settings.anthropicKeyStatus })
  const { data: geminiKey } = useQuery({ queryKey: ['geminiKey'], queryFn: api.settings.geminiKeyStatus })
  // Unsaved edits live in `draft`; null means "show whatever the server has".
  const [draft, setDraft] = useState<{ inPct: number; oonPct: number } | null>(null)
  const inPct = draft?.inPct ?? planConfig?.in_network_coinsurance_pct ?? 10
  const oonPct = draft?.oonPct ?? planConfig?.out_of_network_coinsurance_pct ?? 30
  const configDirty = draft !== null

  const configMutation = useMutation({
    mutationFn: () => api.planConfig.update({ in_network_coinsurance_pct: inPct, out_of_network_coinsurance_pct: oonPct }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['planConfig'] }); setDraft(null) },
  })

  return (
    <div className="max-w-2xl">
      <h1 className="text-2xl font-bold text-gray-900 mb-6">Settings</h1>
      <div className="bg-white border rounded-lg p-6 shadow-sm mb-6">
        <h2 className="font-semibold text-gray-900 mb-1">Privacy</h2>
        <p className="text-sm text-gray-500 mb-4">Hide patient names (shown as <code className="bg-gray-100 px-1 rounded">*** ***</code>) for screen sharing and demos. Provider names and amounts are unaffected, and your data is never changed.</p>
        <label className="flex items-center gap-2 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={redact}
            onChange={toggle}
            className="rounded border-gray-300 text-blue-600 focus:ring-2 focus:ring-blue-500"
          />
          <span className="text-sm text-gray-700">Hide patient names</span>
        </label>
      </div>
      <div className="bg-white border rounded-lg p-6 shadow-sm mb-6">
        <h2 className="font-semibold text-gray-900 mb-1">Provider Aliases</h2>
        <p className="text-sm text-gray-500 mb-4">Learned from confirmed matches. Used for automatic matching.</p>
        {isLoading ? <div className="text-gray-500 text-sm">Loading…</div> : !aliases?.length ? (
          <div className="text-gray-400 text-sm">No aliases yet.</div>
        ) : (
          <table className="w-full text-sm">
            <thead className="border-b">
              <tr className="text-xs text-gray-400 uppercase">
                <SortableTh label="Your Name" sortKey="canonical_name" activeKey={aliasSortKey} dir={aliasSortDir} onSort={handleAliasSort} className="text-left pb-2 text-xs text-gray-400 uppercase font-semibold" />
                <SortableTh label="Anthem Name" sortKey="anthem_name" activeKey={aliasSortKey} dir={aliasSortDir} onSort={handleAliasSort} className="text-left pb-2 text-xs text-gray-400 uppercase font-semibold" />
                <th className="pb-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-50">
              {sortedAliases.map((a) => (
                <tr key={a.id}>
                  <td className="py-2 text-gray-700">{a.canonical_name}</td>
                  <td className="py-2 text-gray-500">{a.anthem_name}</td>
                  <td className="py-2 text-right">
                    <button onClick={() => deleteMutation.mutate(a.id)} className="text-xs text-red-600 hover:underline">Remove</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <div className="bg-white border rounded-lg p-6 shadow-sm mb-6">
        <h2 className="font-semibold text-gray-900 mb-1">Plan Configuration</h2>
        <p className="text-sm text-gray-500 mb-4">Coinsurance percentages for your plan.</p>
        <div className="space-y-3">
          <div className="flex items-center justify-between">
            <label className="text-sm text-gray-700">In-Network Coinsurance</label>
            <div className="flex items-center gap-1">
              <input type="number" min={0} max={100} value={inPct}
                onChange={e => setDraft({ inPct: Number(e.target.value), oonPct })}
                className="w-16 border rounded px-2 py-1 text-sm text-right" />
              <span className="text-sm text-gray-500">%</span>
            </div>
          </div>
          <div className="flex items-center justify-between">
            <label className="text-sm text-gray-700">Out-of-Network Coinsurance</label>
            <div className="flex items-center gap-1">
              <input type="number" min={0} max={100} value={oonPct}
                onChange={e => setDraft({ inPct, oonPct: Number(e.target.value) })}
                className="w-16 border rounded px-2 py-1 text-sm text-right" />
              <span className="text-sm text-gray-500">%</span>
            </div>
          </div>
          {configDirty && (
            <button onClick={() => configMutation.mutate()}
              disabled={configMutation.isPending}
              className="mt-2 px-4 py-1.5 bg-blue-600 text-white text-sm rounded hover:bg-blue-700 disabled:opacity-50">
              {configMutation.isPending ? 'Saving...' : 'Save'}
            </button>
          )}
        </div>
      </div>
      <div className="bg-white border rounded-lg p-6 shadow-sm mb-6">
        <h2 className="font-semibold text-gray-900 mb-1">PDF Auto-Fill API Keys</h2>
        <p className="text-sm text-gray-500 mb-4">Used for PDF auto-fill on new submissions (Gemini or Anthropic).</p>
        <div className="space-y-4">
          <div>
            <div className="flex items-center justify-between text-sm">
              <span className="text-gray-700 font-medium">Gemini API Key</span>
              {geminiKey?.configured ? (
                <span className="text-green-700 font-medium">✓ Configured</span>
              ) : (
                <span className="text-gray-500 font-medium">● Not configured</span>
              )}
            </div>
            <p className="text-xs text-gray-400 mt-1">
              Set it in the terminal: <code className="bg-gray-100 px-1 rounded">backend/.venv/bin/python deploy/store_credentials.py --gemini</code>
            </p>
          </div>
          <div className="pt-3 border-t border-gray-100">
            <div className="flex items-center justify-between text-sm">
              <span className="text-gray-700 font-medium">Anthropic API Key</span>
              {anthropicKey?.configured ? (
                <span className="text-green-700 font-medium">✓ Configured</span>
              ) : (
                <span className="text-gray-500 font-medium">● Not configured</span>
              )}
            </div>
            <p className="text-xs text-gray-400 mt-1">
              Set it in the terminal: <code className="bg-gray-100 px-1 rounded">backend/.venv/bin/python deploy/store_credentials.py --anthropic</code>
            </p>
          </div>
        </div>
      </div>
      <div className="bg-white border rounded-lg p-6 shadow-sm">
        <h2 className="font-semibold text-gray-900 mb-1">Alert Thresholds</h2>
        <p className="text-sm text-gray-500 mb-3">Edit <code className="bg-gray-100 px-1 rounded text-xs">backend/app/config.py</code> to change these.</p>
        <dl className="space-y-2 text-sm">
          {[['MISSING after', '30 days'], ['STALE_PENDING after', '30 days'], ['VANISHED', 'gone from latest export'], ['UNDERPAID / OVERPAID', 'any allowed mismatch ($0 tolerance)'], ['Totals drift', '$50']].map(([label, value]) => (
            <div key={label} className="flex justify-between">
              <dt className="text-gray-500">{label}</dt>
              <dd className="font-medium text-gray-900">{value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  )
}
