import { describe, it, expect } from 'vitest'
import { compareNullable, computeExpected, formatDateRange, isInterestingSubmission, maskName, statusBreakdown } from './utils'

describe('maskName', () => {
  it('returns the value unchanged when redact is off', () => {
    expect(maskName("Jordan Rivera", false)).toBe("Jordan Rivera")
  })

  it('masks each token when redact is on', () => {
    expect(maskName("Jordan Rivera", true)).toBe('*** ***')
  })

  it('masks a single-word name to one token', () => {
    expect(maskName('Jordan', true)).toBe('***')
  })

  it('masks a three-word name to three tokens', () => {
    expect(maskName('Sunrise Behavior Therapy', true)).toBe('*** *** ***')
  })

  it('handles null/empty values', () => {
    expect(maskName(null, true)).toBe('')
    expect(maskName('', true)).toBe('')
  })
})

describe('computeExpected', () => {
  it('routes the whole bill to the deductible when deductible remaining covers it', () => {
    expect(computeExpected(100000, 200000, 9999999, 0.3)).toBe(0)
  })

  it('applies deductible then coinsurance', () => {
    // $570 billed, $200 deductible remaining, 30% coinsurance → $259 expected
    expect(computeExpected(57000, 20000, 9999999, 0.3)).toBe(25900)
  })

  it('caps member cost at the out-of-pocket remaining', () => {
    // member would owe $311 but only $50 OOP remains → plan pays the rest
    expect(computeExpected(57000, 20000, 5000, 0.3)).toBe(52000)
  })
})

describe('isInterestingSubmission', () => {
  it('hides settled Approved submissions with no flags', () => {
    expect(isInterestingSubmission({
      anthem_claim_status: 'Approved', flags: [], superseded_by: null, resolved_at: null,
    })).toBe(false)
  })

  it('keeps Partial multi-claim submissions visible', () => {
    expect(isInterestingSubmission({
      anthem_claim_status: 'Partial', flags: [], superseded_by: null, resolved_at: null,
    })).toBe(true)
  })

  it('keeps Approved submissions with BILLED_MISMATCH visible', () => {
    expect(isInterestingSubmission({
      anthem_claim_status: 'Approved',
      flags: [{ flag: 'BILLED_MISMATCH', severity: 'yellow', details: {} }],
      superseded_by: null,
      resolved_at: null,
    })).toBe(true)
  })
})

describe('formatDateRange & statusBreakdown', () => {
  it('formats a single date when end is absent or equal', () => {
    expect(formatDateRange('2026-01-10', null)).not.toContain('–')
    expect(formatDateRange('2026-01-10', '2026-01-10')).not.toContain('–')
    expect(formatDateRange('2026-01-10', '2026-01-31')).toContain('–')
  })

  it('summarizes multi-claim status counts', () => {
    expect(statusBreakdown({
      claim_count: 3, approved_count: 2, pending_count: 0, denied_count: 1, missing_info_count: 0,
      billed: 0, plan_discount: 0, allowed: 0, plan_paid: 0, additional_savings: 0,
      deductible: 0, coinsurance: 0, copay: 0, not_covered: 0, your_cost: 0, all_billed: 0,
    })).toBe('2 Approved, 1 Denied')
  })
})

describe('compareNullable', () => {
  it('always sorts null/empty values to the bottom in both directions', () => {
    const dates = [null, '2026-04-22', '2026-02-05', '']
    const asc = [...dates].sort((a, b) => compareNullable(a, b, 'asc'))
    expect(asc.slice(0, 2)).toEqual(['2026-02-05', '2026-04-22'])
    const desc = [...dates].sort((a, b) => compareNullable(a, b, 'desc'))
    expect(desc.slice(0, 2)).toEqual(['2026-04-22', '2026-02-05'])
  })

  it('sorts numbers numerically', () => {
    expect([100, 20, 3].sort((a, b) => compareNullable(a, b, 'asc'))).toEqual([3, 20, 100])
    expect([100, 20, 3].sort((a, b) => compareNullable(a, b, 'desc'))).toEqual([100, 20, 3])
  })
})
