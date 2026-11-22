import { spawnSync } from 'node:child_process'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
const script = resolve(root, 'scripts', 'export_openapi.py')

const command = process.platform === 'win32' ? 'powershell' : 'python3'
const args =
  process.platform === 'win32'
    ? ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', resolve(root, 'scripts', 'python.ps1'), script]
    : [script]

const result = spawnSync(command, args, { cwd: root, stdio: 'inherit' })
if (result.status !== 0) process.exit(result.status ?? 1)
