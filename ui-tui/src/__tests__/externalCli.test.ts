import { afterEach, describe, expect, it, vi } from 'vitest'

import { runExternalSetup } from '../app/setupHandoff.js'
import { getUiState, resetUiState } from '../app/uiStore.js'
import { displayStatus } from '../components/appChrome.js'
import { applyLocale, resetLocale } from '../i18n/runtime.js'
import { resolveHermesBin } from '../lib/externalCli.js'

afterEach(() => {
  vi.unstubAllEnvs()
  resetLocale()
  resetUiState()
})

describe('resolveHermesBin', () => {
  it('defaults to aither when HERMES_BIN is unset or blank', () => {
    vi.stubEnv('HERMES_BIN', '')
    expect(resolveHermesBin()).toBe('aither')

    vi.stubEnv('HERMES_BIN', '   ')
    expect(resolveHermesBin()).toBe('aither')
  })

  it('honors an explicit HERMES_BIN override', () => {
    vi.stubEnv('HERMES_BIN', ' /opt/aither/bin/aither ')
    expect(resolveHermesBin()).toBe('/opt/aither/bin/aither')
  })
})

describe('aither onboarding and chrome strings', () => {
  it('keeps initial summoning status and displayStatus in lockstep across locales', () => {
    resetUiState()
    const initial = getUiState().status

    expect(initial).toBe('summoning aither…')
    expect(displayStatus(initial)).toBe('summoning aither…')

    applyLocale('xx', {
      lang: 'xx',
      messages: { 'status.summoning': 'waking aither…' },
      surface: 'tui'
    })
    expect(displayStatus(initial)).toBe('waking aither…')
  })

  it('narrates setup handoff with aither binary branding', async () => {
    const sys = vi.fn()
    const newSession = vi.fn()
    const rpc = vi.fn(async () => ({ provider_configured: true }))

    await runExternalSetup({
      args: ['setup'],
      ctx: {
        gateway: { rpc } as never,
        session: { newSession } as never,
        transcript: { sys } as never
      },
      done: 'setup complete',
      launcher: async () => ({ code: null, error: 'ENOENT' }),
      suspend: async run => {
        await run()
      }
    })

    expect(sys).toHaveBeenNthCalledWith(1, 'launching `aither setup`…')
    expect(sys).toHaveBeenNthCalledWith(2, 'error launching aither: ENOENT')
    expect(newSession).not.toHaveBeenCalled()
  })
})
