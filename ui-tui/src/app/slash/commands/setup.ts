import { withInkSuspended } from '@hermes/ink'

import { t } from '../../../i18n/runtime.js'
import { launchHermesCommand } from '../../../lib/externalCli.js'
import { runExternalSetup } from '../../setupHandoff.js'
import type { SlashCommand } from '../types.js'

export const setupCommands: SlashCommand[] = [
  {
    help: 'run full setup wizard (launches `awsh setup`)',
    name: 'setup',
    run: (arg, ctx) =>
      void runExternalSetup({
        args: ['setup', ...arg.split(/\s+/).filter(Boolean)],
        ctx,
        done: t('slashCmd.setup.setup.done'),
        launcher: launchHermesCommand,
        suspend: withInkSuspended
      })
  },
  {
    aliases: ['connect'],
    help: 'sign in to Google AI Ultra, Codex, Claude, or Aither Router (`/login google`)',
    name: 'login',
    run: (arg, ctx) => {
      const target = arg.trim().toLowerCase()
      const aliasMap: Record<string, string> = {
        anthropic: 'anthropic',
        chatgpt: 'openai-codex',
        claude: 'anthropic',
        codex: 'openai-codex',
        gemini: 'google-ai-ultra',
        google: 'google-ai-ultra',
        'google-ai-ultra': 'google-ai-ultra',
        openai: 'openai-codex',
        'openai-codex': 'openai-codex',
        ultra: 'google-ai-ultra'
      }
      const mapped = aliasMap[target]
      const args = mapped ? ['auth', 'add', mapped] : ['model']

      return void runExternalSetup({
        args,
        ctx,
        done: t('slashCmd.setup.setup.done'),
        launcher: launchHermesCommand,
        suspend: withInkSuspended
      })
    }
  }
]
