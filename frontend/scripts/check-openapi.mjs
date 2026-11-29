import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..')
const frontend = resolve(root, 'frontend')
const tmp = resolve(frontend, '.tmp', 'api-check')
const generatedJson = resolve(tmp, 'openapi.json')
const generatedTypes = resolve(tmp, 'schema.d.ts')
const committedJson = resolve(frontend, 'contracts', 'openapi.json')
const committedTypes = resolve(frontend, 'src', 'api', 'schema.d.ts')
const committedOnly = process.argv.includes('--committed-only')

mkdirSync(tmp, { recursive: true })

function run(command, args, label, cwd = root) {
  const result = spawnSync(command, args, {
    cwd,
    stdio: 'inherit',
  })
  if (result.status !== 0) {
    console.error(`✗ ${label} 失败`)
    process.exit(result.status ?? 1)
  }
}

try {
  if (!committedOnly) {
    const pythonScript = resolve(root, 'scripts', 'export_openapi.py')
    if (process.platform === 'win32') {
      run('powershell', [
        '-NoProfile',
        '-ExecutionPolicy',
        'Bypass',
        '-File',
        resolve(root, 'scripts', 'python.ps1'),
        pythonScript,
        '--output',
        generatedJson,
      ], 'OpenAPI 导出')
    } else {
      run('python3', [pythonScript, '--output', generatedJson], 'OpenAPI 导出')
    }
  }

  // openapi-typescript 把入参当 glob 处理：Windows 绝对路径里的反斜杠会被
  // 当作转义，导致 "Could not find any specs"。cwd 已切到 frontend，统一传
  // POSIX 风格相对路径，绝对路径只用于 Node 侧读写与比较。
  const specArg = committedOnly ? 'contracts/openapi.json' : '.tmp/api-check/openapi.json'

  run(
    process.execPath,
    [
      resolve(frontend, 'node_modules', 'openapi-typescript', 'bin', 'cli.js'),
      specArg,
      '-o',
      '.tmp/api-check/schema.d.ts',
    ],
    'TypeScript 类型生成',
    frontend,
  )

  const pairs = committedOnly
    ? [[committedTypes, generatedTypes, 'TypeScript schema']]
    : [
        [committedJson, generatedJson, 'OpenAPI JSON'],
        [committedTypes, generatedTypes, 'TypeScript schema'],
      ]
  let failed = false
  for (const [committed, generated, label] of pairs) {
    if (!existsSync(committed)) {
      console.error(`✗ 缺少已提交的 ${label}: ${committed}`)
      failed = true
      continue
    }
    const expected = readFileSync(committed, 'utf8')
    const actual = readFileSync(generated, 'utf8')
    if (expected === actual) {
      console.log(`PASS ${label} 与当前后端一致`)
    } else {
      console.error(`✗ ${label} 已漂移，请运行 pnpm run api:generate 并提交生成物`)
      failed = true
    }
  }
  if (failed) process.exit(1)
} finally {
  rmSync(tmp, { recursive: true, force: true })
}
