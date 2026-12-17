#!/usr/bin/env node
/**
 * Thin MIT npm launcher for `@aitherium/awsh`.
 *
 * Locates the native `aither` / `awsh` executable installed by `uv tool install awsh-tui`
 * (bootstrapping `uv` and `awsh-tui` automatically on first run if absent) and hands
 * control directly to it with inherited stdio and exit code.
 */
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { delimiter, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const RELEASES_API_URL =
  'https://api.github.com/repos/Aitherium/awsh/releases/latest';

export const WHEEL_FALLBACK_URL =
  'https://github.com/Aitherium/awsh/releases/download/v4.5.0/awsh_tui-4.5.0-py3-none-any.whl';

function readPackageVersion() {
  try {
    const pkgPath = resolve(dirname(fileURLToPath(import.meta.url)), '..', 'package.json');
    return JSON.parse(readFileSync(pkgPath, 'utf8')).version || '0.0.0';
  } catch {
    return '0.0.0';
  }
}

export function safeRealpath(p) {
  try {
    return realpathSync(p);
  } catch {
    return resolve(p);
  }
}

export function candidateBinaryDirs(env = process.env, home = homedir(), platform = process.platform) {
  const dirs = [];
  const seen = new Set();
  const add = (d) => {
    if (!d) return;
    const norm = resolve(d);
    const key = platform === 'win32' ? norm.toLowerCase() : norm;
    if (!seen.has(key)) {
      seen.add(key);
      dirs.push(norm);
    }
  };
  if (env.AITHER_BIN_DIR) add(env.AITHER_BIN_DIR);
  add(join(home, '.local', 'bin'));
  if (platform === 'win32') {
    if (env.USERPROFILE) add(join(env.USERPROFILE, '.local', 'bin'));
    if (env.LOCALAPPDATA) add(join(env.LOCALAPPDATA, 'uv', 'bin'));
  }
  const pathVal = env.PATH || env.Path || '';
  for (const part of pathVal.split(delimiter)) {
    if (part.trim()) add(part.trim());
  }
  return dirs;
}

export function findRealAitherBinary({
  selfPath = fileURLToPath(import.meta.url),
  env = process.env,
  home = homedir(),
  platform = process.platform,
  existsFn = existsSync,
  realpathFn = safeRealpath,
} = {}) {
  const selfReal = realpathFn(selfPath);
  const names =
    platform === 'win32'
      ? ['aither.exe', 'aither-tui.exe', 'awsh.exe']
      : ['aither', 'aither-tui', 'awsh'];

  for (const dir of candidateBinaryDirs(env, home, platform)) {
    for (const name of names) {
      const candidate = join(dir, name);
      if (!existsFn(candidate)) continue;
      const candReal = realpathFn(candidate);
      if (candReal === selfReal) continue;
      // Skip npm/node shims pointing back into this package.
      const normReal = candReal.replace(/\\/g, '/');
      if (
        normReal.includes('/node_modules/@aitherium/awsh/') ||
        normReal.endsWith('/packages/awsh-npm/bin/awsh.mjs') ||
        normReal.endsWith('/bin/awsh.mjs')
      ) {
        continue;
      }
      return candidate;
    }
  }
  return null;
}

export async function resolveLatestWheelUrl({
  env = process.env,
  fetchImpl = globalThis.fetch,
  apiUrl = RELEASES_API_URL,
  timeoutMs = 5000,
} = {}) {
  const override = (env.AITHER_TUI_WHEEL_URL || '').trim();
  if (override) return override;
  if (typeof fetchImpl !== 'function') return WHEEL_FALLBACK_URL;

  try {
    const res = await fetchImpl(apiUrl, {
      headers: {
        Accept: 'application/vnd.github+json',
        'User-Agent': 'aitherium-awsh-launcher',
      },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return WHEEL_FALLBACK_URL;
    const data = await res.json();
    const assets = Array.isArray(data?.assets) ? data.assets : [];
    const whl = assets.find(
      (a) =>
        typeof a?.name === 'string' &&
        a.name.startsWith('awsh_tui-') &&
        a.name.endsWith('.whl') &&
        typeof a?.browser_download_url === 'string' &&
        a.browser_download_url.startsWith('https://'),
    );
    if (whl?.browser_download_url) return whl.browser_download_url;
  } catch {
    // Offline or GitHub rate-limited — fall back cleanly.
  }
  return WHEEL_FALLBACK_URL;
}

function findUvBinary(env = process.env, home = homedir(), platform = process.platform) {
  const names = platform === 'win32' ? ['uv.exe', 'uv'] : ['uv'];
  for (const dir of candidateBinaryDirs(env, home, platform)) {
    for (const name of names) {
      const cand = join(dir, name);
      if (existsSync(cand)) return cand;
    }
  }
  return null;
}

function ensureUvInstalled(platform = process.platform) {
  const existing = findUvBinary();
  if (existing) return existing;
  console.error('[awsh] Installing uv (one-time Python toolchain bootstrap)...');
  if (platform === 'win32') {
    spawnSync(
      'powershell',
      ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', 'irm https://astral.sh/uv/install.ps1 | iex'],
      { stdio: 'inherit' },
    );
  } else {
    spawnSync('sh', ['-c', 'curl -LsSf https://astral.sh/uv/install.sh | sh'], { stdio: 'inherit' });
  }
  return findUvBinary();
}

async function installOrUpgradeRuntime({ upgrade = false } = {}) {
  const uvBin = ensureUvInstalled();
  if (!uvBin) {
    console.error('[awsh] Could not install uv automatically. Install manually from https://docs.astral.sh/uv/');
    return false;
  }
  const wheelUrl = await resolveLatestWheelUrl();
  const targets = upgrade ? ['awsh-tui', wheelUrl] : [wheelUrl, 'awsh-tui'];
  for (const target of targets) {
    const args = ['tool', 'install', '--force'];
    if (target === 'awsh-tui') args.push('--upgrade');
    args.push(target);
    console.error(`[awsh] ${upgrade ? 'Upgrading' : 'Installing'} awsh-tui (${target})...`);
    const res = spawnSync(uvBin, args, { stdio: 'inherit' });
    if (res.status === 0) return true;
  }
  return false;
}

export async function main(argv = process.argv.slice(2)) {
  if (argv.includes('--launcher-version')) {
    console.log(`@aitherium/awsh ${readPackageVersion()}`);
    return 0;
  }

  const wantsUpgrade = argv.length === 1 && (argv[0] === '--upgrade' || argv[0] === '--update');
  if (wantsUpgrade) {
    const ok = await installOrUpgradeRuntime({ upgrade: true });
    return ok ? 0 : 1;
  }

  let bin = findRealAitherBinary();
  if (!bin) {
    const ok = await installOrUpgradeRuntime({ upgrade: false });
    if (ok) bin = findRealAitherBinary();
  }
  if (!bin) {
    console.error(
      '[awsh] Unable to locate or install awsh-tui.\n' +
        'Run: curl -fsSL https://a30.sh/awsh | sh  (macOS/Linux)\n' +
        '  or: irm https://a30.run/awsh | iex       (Windows PowerShell)',
    );
    return 1;
  }

  const child = spawnSync(bin, argv, { stdio: 'inherit' });
  if (child.error) {
    console.error(`[awsh] Failed to launch ${bin}: ${child.error.message}`);
    return 1;
  }
  return typeof child.status === 'number' ? child.status : 0;
}

const isEntrypoint =
  process.argv[1] && safeRealpath(process.argv[1]) === safeRealpath(fileURLToPath(import.meta.url));

if (isEntrypoint) {
  main().then((code) => process.exit(code));
}
