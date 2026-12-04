#!/usr/bin/env node
/**
 * 覆盖率水位棘轮（A1′ 护栏）。
 *
 * 背景：覆盖率口径扩到 `src/**` 后，aggregate 必然低于旧的 lib-only 70/60；
 * 全局硬阈值会一上来就红，因此硬阻断只保留在 per-glob（vitest.config.ts），
 * 整体水位由本脚本对照提交进仓库的 `coverage-baseline.json` 守住：
 * 任一桶（total / perDir）任一指标（lines / statements / functions / branches）
 * 低于基线即退出 1，并打印对比表。水位只许水涨船高，不许靠改基线掩盖倒退。
 *
 * 用法：
 *   node scripts/check-coverage-ratchet.mjs              # 门禁：对照基线校验
 *   node scripts/check-coverage-ratchet.mjs --update     # 人工 review 后重写基线
 *
 * 无第三方依赖；输入为 vitest `json-summary` reporter 产出的
 * `coverage/coverage-summary.json`。
 */
import { execSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendDir = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const summaryPath = resolve(frontendDir, 'coverage', 'coverage-summary.json')
const baselinePath = resolve(frontendDir, 'coverage-baseline.json')

const METRICS = ['lines', 'statements', 'functions', 'branches']
const BUCKETS = ['src/lib', 'src/api', 'src/components', 'src/hooks', 'src/others']
// 浮点容差：0.0001 个百分点以内视为持平，避免四舍五入抖动误报。
const EPSILON = 1e-4

function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'))
}

/** 把 summary 里的绝对/相对文件路径归一化成 `src/...` 相对路径。 */
function normalizePath(filePath) {
  const normalized = filePath.replace(/\\/g, '/')
  const idx = normalized.indexOf('/src/')
  if (idx >= 0) return normalized.slice(idx + 1)
  if (normalized.startsWith('src/')) return normalized
  return null
}

function bucketOf(relPath) {
  for (const bucket of ['src/lib', 'src/api', 'src/components', 'src/hooks']) {
    if (relPath.startsWith(`${bucket}/`)) return bucket
  }
  return 'src/others'
}

function emptyBucket() {
  return { lines: { total: 0, covered: 0 }, statements: { total: 0, covered: 0 }, functions: { total: 0, covered: 0 }, branches: { total: 0, covered: 0 } }
}

function pctOf(bucket) {
  const out = {}
  for (const metric of METRICS) {
    const { total, covered } = bucket[metric]
    out[metric] = total === 0 ? null : Number(((covered / total) * 100).toFixed(2))
  }
  return out
}

/** 从 coverage-summary.json 计算 total 与 perDir 的 pct 快照。 */
function snapshotFromSummary(summary) {
  const total = emptyBucket()
  const perDir = Object.fromEntries(BUCKETS.map((b) => [b, emptyBucket()]))

  for (const [filePath, entry] of Object.entries(summary)) {
    if (filePath === 'total') continue
    const rel = normalizePath(filePath)
    if (!rel) continue
    const bucket = perDir[bucketOf(rel)]
    for (const metric of METRICS) {
      const m = entry[metric]
      if (!m || typeof m.total !== 'number') continue
      total[metric].total += m.total
      total[metric].covered += m.covered ?? 0
      bucket[metric].total += m.total
      bucket[metric].covered += m.covered ?? 0
    }
  }

  return { total: pctOf(total), perDir: Object.fromEntries(BUCKETS.map((b) => [b, pctOf(perDir[b])])) }
}

function currentCommit() {
  try {
    return execSync('git rev-parse HEAD', { cwd: frontendDir, stdio: ['ignore', 'pipe', 'ignore'] })
      .toString()
      .trim()
  } catch {
    return 'unknown'
  }
}

function fmt(value) {
  return value === null || value === undefined ? '  n/a' : value.toFixed(2).padStart(7)
}

function compareRow(scope, metric, baseline, current) {
  const base = baseline?.[metric] ?? null
  const cur = current?.[metric] ?? null
  if (base === null) return { scope, metric, base, cur, delta: null, ok: true, note: 'baseline-missing' }
  if (cur === null) return { scope, metric, base, cur, delta: null, ok: false, note: 'current-empty' }
  const delta = Number((cur - base).toFixed(2))
  return { scope, metric, base, cur, delta, ok: cur + EPSILON >= base, note: '' }
}

function writeBaseline(snapshot) {
  const baseline = {
    generatedAt: new Date().toISOString(),
    commit: currentCommit(),
    total: snapshot.total,
    perDir: snapshot.perDir,
  }
  writeFileSync(baselinePath, `${JSON.stringify(baseline, null, 2)}\n`, 'utf8')
  return baseline
}

function main() {
  const update = process.argv.includes('--update')

  if (!existsSync(summaryPath)) {
    console.error(`[ratchet] 未找到覆盖率产物：${summaryPath}`)
    console.error('[ratchet] 请先运行 `vitest run --coverage` 再校验基线。')
    process.exit(1)
  }

  const snapshot = snapshotFromSummary(readJson(summaryPath))

  if (update) {
    const baseline = writeBaseline(snapshot)
    console.log(`[ratchet] 基线已更新：${baselinePath}`)
    console.log(`[ratchet] commit=${baseline.commit} total=`, snapshot.total)
    return 0
  }

  if (!existsSync(baselinePath)) {
    console.warn('[ratchet] 未找到 coverage-baseline.json：本轮按放行处理，请在 review 后用 --update 落基线。')
    return 0
  }

  const baseline = readJson(baselinePath)
  const rows = []
  for (const metric of METRICS) {
    rows.push(compareRow('total', metric, baseline.total, snapshot.total))
  }
  for (const dir of BUCKETS) {
    for (const metric of METRICS) {
      rows.push(compareRow(dir, metric, baseline.perDir?.[dir], snapshot.perDir[dir]))
    }
  }

  const failures = rows.filter((r) => !r.ok)

  console.log('[ratchet] 覆盖率基线对比（pct，当前 vs 基线）')
  console.log('─'.repeat(64))
  for (const row of rows) {
    const mark = row.ok ? 'OK ' : 'RED'
    const delta = row.delta === null ? '   n/a' : `${row.delta >= 0 ? '+' : ''}${row.delta.toFixed(2)}`
    console.log(`${mark} ${row.scope.padEnd(14)} ${row.metric.padEnd(11)} base=${fmt(row.base)} cur=${fmt(row.cur)} Δ=${delta}`)
  }
  console.log('─'.repeat(64))

  if (failures.length > 0) {
    console.error(`[ratchet] 未通过：${failures.length} 项指标低于基线。`)
    for (const f of failures) {
      console.error(`  - ${f.scope} ${f.metric}: baseline=${f.base} current=${f.cur} (${f.note})`)
    }
    process.exit(1)
  }

  console.log('[ratchet] 通过：所有桶指标均不低于基线。')
  return 0
}

process.exit(main())
