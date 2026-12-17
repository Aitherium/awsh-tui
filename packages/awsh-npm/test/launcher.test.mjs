import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  WHEEL_FALLBACK_URL,
  findRealAitherBinary,
  resolveLatestWheelUrl,
} from '../bin/awsh.mjs';

const PKG_DIR = resolve(dirname(fileURLToPath(import.meta.url)), '..');

test('package.json bin targets exist on disk', () => {
  const pkg = JSON.parse(readFileSync(join(PKG_DIR, 'package.json'), 'utf8'));
  assert.equal(pkg.name, '@aitherium/awsh');
  assert.equal(pkg.license, 'MIT');
  for (const rel of Object.values(pkg.bin || {})) {
    assert.equal(existsSync(join(PKG_DIR, rel)), true, `missing bin target: ${rel}`);
  }
});

test('resolveLatestWheelUrl picks awsh_tui wheel from GitHub release API', async () => {
  const url = await resolveLatestWheelUrl({
    env: {},
    fetchImpl: async () => ({
      ok: true,
      async json() {
        return {
          assets: [
            { name: 'SHA256SUMS', browser_download_url: 'https://example.com/SHA256SUMS' },
            {
              name: 'awsh_tui-4.5.0-py3-none-any.whl',
              browser_download_url:
                'https://github.com/Aitherium/awsh/releases/download/v4.5.0/awsh_tui-4.5.0-py3-none-any.whl',
            },
          ],
        };
      },
    }),
  });
  assert.equal(
    url,
    'https://github.com/Aitherium/awsh/releases/download/v4.5.0/awsh_tui-4.5.0-py3-none-any.whl',
  );
});

test('resolveLatestWheelUrl falls back cleanly when offline', async () => {
  const url = await resolveLatestWheelUrl({
    env: {},
    fetchImpl: async () => {
      throw new Error('offline');
    },
  });
  assert.equal(url, WHEEL_FALLBACK_URL);
});

test('findRealAitherBinary skips self symlink and resolves native binary', () => {
  const root = mkdtempSync(join(tmpdir(), 'awsh-npm-test-'));
  try {
    const fakeSelf = join(root, 'self-awsh.mjs');
    const shimDir = join(root, 'npm-bin');
    const localBin = join(root, '.local', 'bin');
    mkdirSync(shimDir, { recursive: true });
    mkdirSync(localBin, { recursive: true });
    writeFileSync(fakeSelf, '#!/usr/bin/env node\n');
    symlinkSync(fakeSelf, join(shimDir, 'aither'));

    const realBin = join(localBin, 'aither');
    writeFileSync(realBin, '#!/bin/sh\necho ok\n');

    const found = findRealAitherBinary({
      selfPath: fakeSelf,
      env: { PATH: shimDir },
      home: root,
      platform: 'linux',
    });
    assert.equal(found, realBin);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
