import { describe, expect, test } from 'bun:test'

import { decide, preferPlugins } from './policy.ts'
import type { PolicyConfig, Rerank, Wide } from './policy.ts'

const preferred = new Set(['pstack'])
const skills = [
  { name: 'agent-skills:code-review', description: 'review' },
  { name: 'pstack:review', description: 'review' },
]
const wide: Wide = {
  ranked: [
    { name: 'agent-skills:code-review', probability: 0.5 },
    { name: 'pstack:review', probability: 0.3 },
  ],
  gate: 0.9,
  gateValues: {},
}
const config: PolicyConfig = { shortlist: 1, gateThreshold: 0.3, fitsThreshold: 0.3, preferred }
const rerank = (fits: Record<string, number>): Rerank => ({ winner: 'agent-skills:code-review', confidence: 0.8, fits })

describe('preferred plugins', () => {
  test('the boost lifts a preferred skill onto a one-slot shortlist', () => {
    expect(decide(wide, null, skills, config).name).toBe('agent-skills:code-review')
    expect(decide(preferPlugins(wide, preferred, 2), null, skills, config).name).toBe('pstack:review')
  })

  test('a boost of 1 or no preferred plugin leaves the ranking alone', () => {
    expect(preferPlugins(wide, preferred, 1)).toBe(wide)
    expect(preferPlugins(wide, new Set(), 2)).toBe(wide)
  })

  test('a preferred skill within the margin takes the rerank win', () => {
    const fits = { 'agent-skills:code-review': 0.8, 'pstack:review': 0.75 }
    expect(decide(wide, rerank(fits), skills, { ...config, shortlist: 2 }, true).name).toBe('pstack:review')
  })

  test('a preferred skill far behind does not', () => {
    const fits = { 'agent-skills:code-review': 0.8, 'pstack:review': 0.5 }
    expect(decide(wide, rerank(fits), skills, { ...config, shortlist: 2 }, true).name).toBe('agent-skills:code-review')
  })

  test('a preferred skill under the fits threshold does not', () => {
    const fits = { 'agent-skills:code-review': 0.35, 'pstack:review': 0.28 }
    expect(decide(wide, rerank(fits), skills, { ...config, shortlist: 2 }, true).name).toBe('agent-skills:code-review')
  })
})
