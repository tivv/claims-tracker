import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '../api'

export const ANTHEM_URL = 'https://membersecure.anthem.com/member/claims/submission/questionnaire'

function fmtCents(cents: number | null | undefined): string {
  if (cents == null) return '—'
  return '$' + (cents / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

/**
 * Starts the Anthem claim-filing automation for a submission and reports on it.
 *
 * The script drives Anthem's wizard only as far as the upload step, so the copy
 * here is the sole warning that the user still has to finish the job in the
 * browser window — there is no notification or on-page banner behind it.
 */
export default function ClaimFilingPanel({ submissionId }: { submissionId: string }) {
  const qc = useQueryClient()
  const [started, setStarted] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [fillError, setFillError] = useState<string | null>(null)

  const fillLines = useMutation({
    mutationFn: () => api.claimFiling.fillLines(),
    onMutate: () => setFillError(null),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['claim-filing-status'] }),
    onError: (e: Error) => setFillError(e.message),
  })

  const draftAction = useMutation({
    mutationFn: (action: 'continue_draft' | 'delete_draft') => api.claimFiling.draftAction(action),
    onMutate: () => setFillError(null),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['claim-filing-status'] }),
    onError: (e: Error) => setFillError(e.message),
  })

  const cancelAndRestart = useMutation({
    mutationFn: async (restart: boolean) => {
      await api.claimFiling.cancel()
      if (restart) {
        setBusy(false)
        run.mutate()
      } else {
        setStarted(false)
        qc.invalidateQueries({ queryKey: ['claim-filing-status'] })
      }
    },
    onError: (e: Error) => setError(e.message),
  })

  const run = useMutation({
    mutationFn: () => api.claimFiling.run(submissionId),
    onSuccess: async (r) => {
      if (r.detail?.toLowerCase().includes('already running')) {
        const cur = await api.claimFiling.status().catch(() => null)
        if (cur?.status === 'running' && cur.submission_id === submissionId) {
          setStarted(true)
          qc.invalidateQueries({ queryKey: ['claim-filing-status'] })
          return
        }
        setBusy(true)
        return
      }
      setStarted(true)
      qc.invalidateQueries({ queryKey: ['claim-filing-status'] })
    },
    onError: (e: Error) => setError(e.message),
  })

  // Kick the run off as soon as the panel mounts.
  useEffect(() => {
    run.mutate()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const { data: status } = useQuery({
    queryKey: ['claim-filing-status'],
    queryFn: api.claimFiling.status,
    enabled: started,
    refetchInterval: (q) => {
      const data = q.state.data
      if (data?.status !== 'running') return false
      return data.handoff?.stage === 'filling' || data.handoff?.stage === 'fixing_locations' ? 1_500 : 3_000
    },
  })

  const handoff = status?.status === 'running' ? status.handoff : null

  const summary = status?.summary as Record<string, string> | null | undefined
  const terminal = status?.status === 'complete' || status?.status === 'failed'

  if (busy) {
    return (
      <div className="p-3 bg-amber-50 border border-amber-200 rounded text-sm text-amber-800 space-y-2">
        <p>
          Another automation is running, so Anthem's wizard wasn't started. Your submission is
          saved — use <span className="font-medium">File with Anthem</span> on its row once the
          other run finishes, or{' '}
          <a href={ANTHEM_URL} target="_blank" rel="noreferrer" className="underline">
            file it manually
          </a>
          .
        </p>
        <button
          type="button"
          disabled={cancelAndRestart.isPending}
          onClick={() => cancelAndRestart.mutate(true)}
          className="px-3 py-1.5 bg-amber-600 text-white rounded text-xs font-medium hover:bg-amber-700 disabled:opacity-50"
        >
          {cancelAndRestart.isPending ? 'Cancelling…' : 'Cancel running automation & start this one'}
        </button>
      </div>
    )
  }

  if (error) {
    return (
      <div className="p-3 bg-red-50 border border-red-200 rounded text-sm text-red-700">
        Couldn't start the Anthem wizard: {error}. Your submission is saved —{' '}
        <a href={ANTHEM_URL} target="_blank" rel="noreferrer" className="underline">
          file it manually
        </a>
        .
      </div>
    )
  }

  return (
    <div className="space-y-3">
      <div className="p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-900">
        <p>
          A browser window is opening. It signs in to Anthem, picks the patient, uploads your
          PDF and waits for Anthem to process it — then stops on{' '}
          <span className="font-medium">Claim details</span>.
        </p>
        <p className="mt-2 font-medium">
          Check what Anthem read off your PDF — provider NPI, tax ID, ZIP, diagnosis and
          procedure codes, amounts — fix anything wrong, then finish the remaining steps and
          click Submit in that window. Nothing is filed with Anthem until you do.
        </p>
        <p className="mt-2 text-blue-800">
          The window closes on its own after 15 minutes — close it yourself when you're done.
        </p>
      </div>

      <div className="flex items-center justify-between text-sm text-gray-700">
        <div>
          Status:{' '}
          <span
            className={`font-medium ${
              status?.status === 'complete'
                ? 'text-green-600'
                : status?.status === 'failed'
                  ? 'text-red-600'
                  : status?.status === 'running'
                    ? 'text-blue-600'
                    : 'text-gray-600'
            }`}
          >
            {status?.status ?? 'starting'}
          </span>
        </div>
        {status?.status === 'running' && (
          <button
            type="button"
            disabled={cancelAndRestart.isPending}
            onClick={() => cancelAndRestart.mutate(false)}
            className="text-xs text-red-600 hover:underline disabled:opacity-50"
          >
            {cancelAndRestart.isPending ? 'Cancelling…' : 'Cancel automation'}
          </button>
        )}
      </div>

      {handoff?.stage === 'draft_blocked' && (
        <div className="p-3 bg-amber-50 border border-amber-300 rounded text-sm text-amber-900 space-y-2">
          <p className="font-medium">
            Anthem has an unfinished draft blocking new submissions.
          </p>
          {handoff.draft_summary && (
            <p className="text-xs text-amber-800 bg-amber-100/70 rounded px-2 py-1">
              {handoff.draft_summary}
            </p>
          )}
          {fillError && <p className="text-xs text-red-700">{fillError}</p>}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={draftAction.isPending}
              onClick={() => draftAction.mutate('continue_draft')}
              className="px-3 py-1.5 bg-blue-600 text-white rounded text-xs font-medium hover:bg-blue-700 disabled:opacity-50"
            >
              Continue existing draft
            </button>
            <button
              type="button"
              disabled={draftAction.isPending}
              onClick={() => draftAction.mutate('delete_draft')}
              className="px-3 py-1.5 bg-amber-600 text-white rounded text-xs font-medium hover:bg-amber-700 disabled:opacity-50"
            >
              Delete draft &amp; start fresh
            </button>
          </div>
        </div>
      )}

      {handoff?.stage === 'resuming_draft' && (
        <div className="p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-900">
          Opening existing Anthem draft…
        </div>
      )}

      {handoff?.stage === 'deleting_draft' && (
        <div className="p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-900">
          Deleting draft and restarting Anthem wizard…
        </div>
      )}

      {handoff?.stage === 'handoff' && (
        <div className="p-3 bg-green-50 border border-green-200 rounded text-sm text-green-900 space-y-2">
          <div className="flex items-center justify-between gap-2">
            <span>
              Totals match: Anthem extracted{' '}
              <span className="font-medium">{fmtCents(handoff.anthem_total_cents)}</span> across{' '}
              {handoff.anthem_line_count} line{handoff.anthem_line_count === 1 ? '' : 's'}.
            </span>
            <button
              type="button"
              disabled={fillLines.isPending}
              onClick={() => fillLines.mutate()}
              className="px-2.5 py-1 border border-green-300 bg-white text-green-800 rounded text-xs font-medium hover:bg-green-100 disabled:opacity-50 shrink-0"
            >
              {fillLines.isPending ? 'Extracting…' : 'Sync lines with LLM'}
            </button>
          </div>
          {fillError && <p className="text-xs text-red-700">{fillError}</p>}
        </div>
      )}

      {handoff?.stage === 'mismatch' && (
        <div className="p-3 bg-amber-50 border border-amber-300 rounded text-sm text-amber-900 space-y-2">
          {handoff.mismatch && (
            <p>
              <span className="font-medium">Total mismatch:</span> Anthem extracted{' '}
              <span className="font-medium">{fmtCents(handoff.anthem_total_cents)}</span> ({handoff.anthem_line_count}{' '}
              line{handoff.anthem_line_count === 1 ? '' : 's'}), but this submission is{' '}
              <span className="font-medium">{fmtCents(handoff.expected_total_cents)}</span>.
            </p>
          )}
          {(handoff.missing_locations ?? 0) > 0 && (
            <p>
              <span className="font-medium">Missing service location:</span>{' '}
              {handoff.missing_locations} line{handoff.missing_locations === 1 ? '' : 's'} in Anthem's table need a
              Service location before you can continue.
            </p>
          )}
          {fillError && <p className="text-xs text-red-700">{fillError}</p>}
          <button
            type="button"
            disabled={fillLines.isPending}
            onClick={() => fillLines.mutate()}
            className="px-3 py-1.5 bg-amber-600 text-white rounded text-xs font-medium hover:bg-amber-700 disabled:opacity-50"
          >
            {fillLines.isPending
              ? 'Extracting PDF lines…'
              : handoff.mismatch && (handoff.missing_locations ?? 0) > 0
                ? 'Fill & fix lines with LLM'
                : handoff.mismatch
                  ? 'Fill missing lines with LLM'
                  : 'Fix missing service locations with LLM'}
          </button>
        </div>
      )}

      {handoff?.stage === 'unexpected_lines' && (
        <div className="p-3 bg-red-50 border border-red-300 rounded text-sm text-red-900 space-y-2">
          <p className="font-medium">
            Stopped before adding lines — Anthem detected line(s) that don't match the PDF:
          </p>
          <ul className="list-disc pl-5 text-xs space-y-0.5">
            {(handoff.unexpected_lines ?? []).map((line, i) => (
              <li key={i}>{line}</li>
            ))}
          </ul>
          <p className="text-xs text-red-800">
            Edit or delete those rows in the Anthem window, then retry.
          </p>
          {fillError && <p className="text-xs text-red-700">{fillError}</p>}
          <button
            type="button"
            disabled={fillLines.isPending}
            onClick={() => fillLines.mutate()}
            className="px-3 py-1.5 bg-red-600 text-white rounded text-xs font-medium hover:bg-red-700 disabled:opacity-50"
          >
            {fillLines.isPending ? 'Extracting PDF lines…' : 'Retry fill with LLM'}
          </button>
        </div>
      )}

      {handoff?.stage === 'filling' && (
        <div className="p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-900">
          Adding missing service lines in Anthem…{' '}
          <span className="font-medium">
            {handoff.added ?? 0} / {handoff.total_to_add ?? 0}
          </span>
        </div>
      )}

      {handoff?.stage === 'fixing_locations' && (
        <div className="p-3 bg-blue-50 border border-blue-200 rounded text-sm text-blue-900">
          Fixing missing service locations in Anthem…{' '}
          <span className="font-medium">
            {handoff.fixed_locations ?? 0} / {handoff.total_to_fix_locations ?? 0}
          </span>
        </div>
      )}

      {handoff?.stage === 'filled' && (
        <div
          className={`p-3 border rounded text-sm space-y-1 ${
            handoff.mismatch || (handoff.missing_locations ?? 0) > 0 || (handoff.skipped?.length ?? 0) > 0
              ? 'bg-amber-50 border-amber-300 text-amber-900'
              : 'bg-green-50 border-green-200 text-green-900'
          }`}
        >
          <p>
            {(handoff.total_to_add ?? 0) > 0 && (
              <>
                Added <span className="font-medium">{handoff.added ?? 0}</span> of {handoff.total_to_add} missing
                line(s).{' '}
              </>
            )}
            {(handoff.total_to_fix_locations ?? 0) > 0 && (
              <>
                Fixed <span className="font-medium">{handoff.fixed_locations ?? 0}</span> of{' '}
                {handoff.total_to_fix_locations} missing location(s).{' '}
              </>
            )}
            Anthem table now totals{' '}
            <span className="font-medium">{fmtCents(handoff.anthem_total_cents)}</span> (
            {handoff.anthem_line_count} line{handoff.anthem_line_count === 1 ? '' : 's'})
            {handoff.expected_total_cents != null && (
              <> vs expected <span className="font-medium">{fmtCents(handoff.expected_total_cents)}</span></>
            )}
            {(handoff.missing_locations ?? 0) > 0 && (
              <> · <span className="font-medium">{handoff.missing_locations} location(s) still missing</span></>
            )}
            .
          </p>
          {(handoff.skipped?.length ?? 0) > 0 && (
            <div className="text-xs pt-1">
              <p className="font-medium">Skipped:</p>
              <ul className="list-disc pl-5 space-y-0.5">
                {handoff.skipped!.map((s, i) => (
                  <li key={i}>{s}</li>
                ))}
              </ul>
            </div>
          )}
          {(handoff.mismatch || (handoff.missing_locations ?? 0) > 0 || (handoff.skipped?.length ?? 0) > 0) && (
            <div className="pt-2 space-y-1">
              {fillError && <p className="text-xs text-red-700">{fillError}</p>}
              <button
                type="button"
                disabled={fillLines.isPending}
                onClick={() => fillLines.mutate()}
                className="px-3 py-1.5 bg-amber-600 text-white rounded text-xs font-medium hover:bg-amber-700 disabled:opacity-50"
              >
                {fillLines.isPending ? 'Extracting PDF lines…' : 'Retry with LLM'}
              </button>
            </div>
          )}
        </div>
      )}

      {summary && terminal && (
        <div
          className={`rounded p-3 text-xs font-mono whitespace-pre-wrap ${
            status?.status === 'failed' ? 'bg-red-50 text-red-800' : 'bg-gray-50 text-gray-700'
          }`}
        >
          {summary.stdout || ''}
          {summary.stderr ? `\n[stderr]\n${summary.stderr}` : ''}
          {summary.error || ''}
        </div>
      )}
    </div>
  )
}
