#!/usr/bin/env node
/**
 * 覆盖率水位棘轮（A1′ 护栏，covered 计数版）。
 *
 * 背景：覆盖率口径扩到 `src/**` 后，aggregate 必然低于旧的 lib-only 70/60；
 * 全局硬阈值会一上来就红，因此硬阻断只保留在 per-glob（vitest.config.ts），
 * 整体水位由本脚本对照提交进仓库的 `coverage-baseline.json` 守住。
 *
 * 双指标护栏（根因修复）：
 * - 百分比（pct）：任一桶任一指标的 pct 低于基线 → 阻断；
 * - 覆盖绝对数（covered）：任一桶任一指标的 covered 低于基线 → 阻断。
 *   只看 pct 会被"新增未覆盖代码稀释百分比"骗过：绝对覆盖数没降、pct 被
 *   拉低，旧脚本允许 `--update` 下调基线 0.03~0.05pct，语义上就是靠改基线
 *   让门禁变绿。covered 计数守住"已覆盖的代码一行都不能少"。
 *
 * `--update` 刷新规则：
 * - 先逐桶逐指标校验 covered 不低于旧基线；任一退化即拒绝写入并 exit 1；
 * - covered 全不减时才允许刷新 pct（新增代码稀释百分比属于允许范围）；
 * - 旧基线为 pct-only 历史格式时，covered 校验跳过，按迁移处理。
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
  return {
    lines: { total: 0, covered: 0 },
    statements: { total: 0, covered: 0 },
    functions: { total: 0, covered: 0 },
    branches: { total: 0, covered: 0 },
  }
}

function packBucket(bucket) {
  const out = {}
  for (const metric of METRICS) {
    const { total, covered } = bucket[metric]
    out[metric] = {
      total,
      covered,
      pct: total === 0 ? null : Number(((covered / total) * 100).toFixed(2)),
    }
  }
  return out
}

/** 从 coverage-summary.json 计算 total 与 perDir 的 pct + covered 快照。 */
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

  return {
    total: packBucket(total),
    perDir: Object.fromEntries(BUCKETS.map((b) => [b, packBucket(perDir[b])])),
  }
}

/** 兼容历史 pct-only 基线：数字当作 pct，covered/total 缺省为 null。 */
function normEntry(value) {
  if (value === null || value === undefined) return { pct: null, covered: null, total: null }
  if (typeof value === 'number') return { pct: value, covered: null, total: null }
  return {
    pct: typeof value.pct === 'number' ? value.pct : null,
    covered: typeof value.covered === 'number' ? value.covered : null,
    total: typeof value.total === 'number' ? value.total : null,
  }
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

function fmtPct(value) {
  return value === null || value === undefined ? '  n/a' : value.toFixed(2).padStart(7)
}

function fmtCov(value) {
  return value === null || value === undefined ? '   n/a' : String(value).padStart(6)
}

function compareRow(scope, metric, baselineRaw, currentRaw) {
  const base = normEntry(baselineRaw)
  const cur = normEntry(currentRaw)

  let pctOk = true
  let pctNote = ''
  if (base.pct !== null && cur.pct !== null) {
    pctOk = cur.pct + EPSILON >= base.pct
  } else if (base.pct !== null) {
    pctOk = false
    pctNote = 'current-empty'
  }

  let covOk = true
  let covNote = ''
  if (base.covered !== null && cur.covered !== null) {
    covOk = cur.covered >= base.covered
  } else if (base.covered !== null) {
    covOk = false
    covNote = 'current-empty'
  }

  const deltaPct = base.pct !== null && cur.pct !== null ? Number((cur.pct - base.pct).toFixed(2)) : null
  const deltaCov = base.covered !== null && cur.covered !== null ? cur.covered - base.covered : null

  return {
    scope,
    metric,
    basePct: base.pct,
    curPct: cur.pct,
    baseCov: base.covered,
    curCov: cur.covered,
    deltaPct,
    deltaCov,
    ok: pctOk && covOk,
    note: [pctNote, covNote].filter(Boolean).join(','),
  }
}

function collectRows(baseline, snapshot) {
  const rows = []
  for (const metric of METRICS) {
    rows.push(compareRow('total', metric, baseline?.total?.[metric], snapshot.total[metric]))
  }
  for (const dir of BUCKETS) {
    for (const metric of METRICS) {
      rows.push(compareRow(dir, metric, baseline?.perDir?.[dir]?.[metric], snapshot.perDir[dir][metric]))
    }
  }
  return rows
}

function printRows(rows) {
  console.log('[ratchet] 覆盖率基线对比（pct + covered，当前 vs 基线）')
  console.log('─'.repeat(96))
  for (const row of rows) {
    const mark = row.ok ? 'OK ' : 'RED'
    const dp = row.deltaPct === null ? '   n/a' : `${row.deltaPct >= 0 ? '+' : ''}${row.deltaPct.toFixed(2)}`
    const dc = row.deltaCov === null ? '   n/a' : `${row.deltaCov >= 0 ? '+' : ''}${row.deltaCov}`
    console.log(
      `${mark} ${row.scope.padEnd(14)} ${row.metric.padEnd(11)} ` +
        `pct base=${fmtPct(row.basePct)} cur=${fmtPct(row.curPct)} Δ=${dp}  ` +
        `cov base=${fmtCov(row.baseCov)} cur=${fmtCov(row.curCov)} Δ=${dc}`,
    )
  }
  console.log('─'.repeat(96))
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
    let legacy = false
    let oldBaseline = null
    if (existsSync(baselinePath)) {
      oldBaseline = readJson(baselinePath)
      const rows = collectRows(oldBaseline, snapshot)
      const coveredRows = rows.filter((r) => r.baseCov !== null)
      legacy = coveredRows.length === 0

      if (!legacy) {
        const regressions = rows.filter((r) => r.baseCov !== null && r.curCov !== null && r.curCov < r.baseCov)
        if (regressions.length > 0) {
          printRows(rows)
          console.error(`[ratchet] 拒绝更新：${regressions.length} 项 covered 绝对数低于旧基线，不允许刷新基线。`)
          for (const f of regressions) {
            console.error(`  - ${f.scope} ${f.metric}: covered baseline=${f.baseCov} current=${f.curCov}`)
          }
          process.exit(1)
        }
      }
    }

    const baseline = writeBaseline(snapshot)
    console.log(`[ratchet] 基线已更新：${baselinePath}`)
    if (legacy) console.log('[ratchet] 旧基线为 pct-only 历史格式：本轮迁移到 covered 计数口径。')
    console.log(`[ratchet] commit=${baseline.commit} total=`, snapshot.total)
    return 0
  }

  if (!existsSync(baselinePath)) {
    console.warn('[ratchet] 未找到 coverage-baseline.json：本轮按放行处理，请在 review 后用 --update 落基线。')
    return 0
  }

  const baseline = readJson(baselinePath)
  const rows = collectRows(baseline, snapshot)
  const failures = rows.filter((r) => !r.ok)

  printRows(rows)

  if (failures.length > 0) {
    console.error(`[ratchet] 未通过：${failures.length} 项指标低于基线。`)
    for (const f of failures) {
      console.error(
        `  - ${f.scope} ${f.metric}: pct baseline=${f.basePct} current=${f.curPct}; ` +
          `covered baseline=${f.baseCov} current=${f.curCov} (${f.note || 'pct/covered 退化'})`,
      )
    }
    process.exit(1)
  }

  console.log('[ratchet] 通过：所有桶 pct 与 covered 均不低于基线。')
  return 0
}

process.exit(main())
