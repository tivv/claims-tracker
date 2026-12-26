import type { SortDir } from '../utils'

export default function SortableTh<K extends string>({
  label,
  sortKey,
  activeKey,
  dir,
  onSort,
  className = 'px-3 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wide whitespace-nowrap',
}: {
  label: string
  sortKey: K
  activeKey: K
  dir: SortDir
  onSort: (key: K) => void
  className?: string
}) {
  const active = activeKey === sortKey
  return (
    <th
      onClick={() => onSort(sortKey)}
      className={`${className} cursor-pointer select-none hover:text-gray-800 transition-colors`}
    >
      <span className="inline-flex items-center gap-1">
        {label}
        <span className={active ? 'text-blue-600' : 'text-gray-300'}>
          {active ? (dir === 'asc' ? '▲' : '▼') : '↕'}
        </span>
      </span>
    </th>
  )
}
