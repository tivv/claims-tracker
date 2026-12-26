import { networkHeuristicLabel, type HeuristicClaim } from '../utils'

export default function NetworkHeuristicBadge({ claim }: { claim: HeuristicClaim }) {
  const label = networkHeuristicLabel(claim)
  if (!label) return <span className="text-gray-300">—</span>

  let cls = 'bg-gray-100 text-gray-600'
  let title = 'Inferred from claim cost-share'
  if (claim.inferred_network === 'in_network') {
    cls = 'bg-emerald-100 text-emerald-800'
    title = `Coinsurance / (Allowed - Deductible) = ${claim.coinsurance_rate_pct}% (matches In-Network rate)`
  } else if (claim.inferred_network === 'out_of_network') {
    cls = 'bg-rose-100 text-rose-800'
    title = `Coinsurance / (Allowed - Deductible) = ${claim.coinsurance_rate_pct}% (matches Out-of-Network rate)`
  } else if (claim.coinsurance_rate_pct != null) {
    cls = 'bg-blue-50 text-blue-700'
    title = `Coinsurance / (Allowed - Deductible) = ${claim.coinsurance_rate_pct}% (likely hit OOP max mid-claim)`
  } else if (label === '100% Paid') {
    cls = 'bg-green-50 text-green-700'
    title = 'Plan paid 100% of allowed amount ($0 deductible, $0 coinsurance)'
  }

  return (
    <span
      title={title}
      className={`text-xs font-medium px-2 py-0.5 rounded-full whitespace-nowrap ${cls}`}
    >
      {label}
    </span>
  )
}
