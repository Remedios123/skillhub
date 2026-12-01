import { describe, expect, it } from 'vitest'
import { normalizePublishPrefill } from './publish-prefill'

describe('normalizePublishPrefill', () => {
  it('keeps namespace and normalizes visibility for valid route search params', () => {
    expect(normalizePublishPrefill({
      namespace: 'team-ai',
      visibility: 'private',
      resubmitSkill: 'agent-helper',
      resubmitVersion: '1.2.0',
    })).toEqual({
      namespace: 'team-ai',
      visibility: 'PRIVATE',
      resubmitSkill: 'agent-helper',
      resubmitVersion: '1.2.0',
    })
  })

  it('defaults to namespace visibility when the route supplies an invalid value', () => {
    expect(normalizePublishPrefill({
      namespace: 'team-ai',
      visibility: 'internal',
    })).toEqual({
      namespace: 'team-ai',
      visibility: 'NAMESPACE_ONLY',
      resubmitSkill: '',
      resubmitVersion: '',
    })
  })

  it('ignores a PUBLIC route prefill', () => {
    expect(normalizePublishPrefill({ visibility: ' public ' }).visibility).toBe('NAMESPACE_ONLY')
  })

  it('trims namespace input from search params', () => {
    expect(normalizePublishPrefill({
      namespace: '  team-ml  ',
    })).toEqual({
      namespace: 'team-ml',
      visibility: 'NAMESPACE_ONLY',
      resubmitSkill: '',
      resubmitVersion: '',
    })
  })
})
