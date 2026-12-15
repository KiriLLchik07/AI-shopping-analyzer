import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  browserTimezone,
  categoryLabel,
  cents,
  decimal,
  lineTotal,
  localDateTime,
  localDateTimeToIso,
} from './format'

it.each([
  ['молочные продукты', 'Молочные продукты'],
  ['чай и кофе', 'Чай и кофе'],
  ['', ''],
])('formats category labels %s', (category, label) => {
  expect(categoryLabel(category)).toBe(label)
})

describe('receipt arithmetic', () => {
  it('accepts commas and preserves decimal strings', () => {
    expect(decimal(' 129,90 ')).toBe('129.90')
    expect(decimal('0,125', 3, true)).toBe('0.125')
  })
  it.each(['-1', 'NaN', 'Infinity', '1e3', '1.999', '', '99999999999'])(
    'rejects invalid money %s',
    (value) => {
      expect(() => decimal(value)).toThrow()
    },
  )
  it('rejects zero quantity', () => expect(() => decimal('0', 3, true)).toThrow())
  it('adds cents without floating point errors', () => {
    expect(cents('0.10') + cents('0.20')).toBe(30n)
    expect(cents('9999999999.99')).toBe(999999999999n)
  })
  it('calculates weighted goods with half-up rounding', () => {
    expect(lineTotal('0,125', '79,90')).toBe('9.99')
    expect(lineTotal('3', '0.10')).toBe('0.30')
  })
})
describe('local receipt dates', () => {
  afterEach(() => vi.unstubAllEnvs())

  it.each([
    ['Asia/Omsk', '2026-10-01T00:15'],
    ['Europe/Berlin', '2026-09-30T20:15'],
    ['America/New_York', '2026-09-30T14:15'],
  ])('uses %s across a date boundary and converts back to UTC', (zone, local) => {
    vi.stubEnv('TZ', zone)
    expect(browserTimezone()).toBe(zone)
    expect(localDateTime('2026-09-30T18:15:00Z')).toBe(local)
    expect(localDateTimeToIso(local)).toBe('2026-09-30T18:15:00.000Z')
  })

  it('rejects a local time that is skipped when clocks move forward', () => {
    vi.stubEnv('TZ', 'Europe/Berlin')
    expect(() => localDateTimeToIso('2026-03-29T02:30')).toThrow()
  })
})
