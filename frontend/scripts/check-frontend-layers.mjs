#!/usr/bin/env node
/**
 * 前端分层门禁（只读 AST 扫描，禁止正则提取 import/export）。
 *
 * 复用 R1 扫描器趟通的 TypeScript 7 compiler API 初始化与节点判定：
 *   `typescript/unstable/sync` 拉起编译器服务，`typescript/unstable/ast` 提供守卫与枚举；
 *   `@/` 别名读 tsconfig.app.json 的 paths，不硬编码。
 *
 * 边分类（与 R1 口径一致）：
 *   - value      运行时值导入（混合导入里夹带 type specifier 仍记 value）；
 *   - type-only  `import type` / `export type ... from` / `import { type X }` / 类型位置 typeof import()；
 *   - dynamic    运行时动态 import() / require()（不参与本门禁规则判定，单列计数）。
 *
 * 规则（仅对 value 边判决；type-only 边一律豁免并单列计数）：
 *   1. 值导入环 = 0：值图 SCC≥2 或任一回边；
 *   2. lib/** 值导入 api/** = 0；
 *   3. components/ui/** 值导入业务域（components/{onboarding,assets,prompts,storyboard,admin,modals}
 *      与 App.tsx）= 0；
 *   4. api/** 值导入 components/** 或 App.tsx = 0（防回潮，当前应为 0）。
 *
 * 用法：
 *   node scripts/check-frontend-layers.mjs            # 门禁：违规则 exit 1
 *   node scripts/check-frontend-layers.mjs --self-test # 注入一条假违规边，验证门禁能检出（exit 1）
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createRequire } from 'node:module'

const scriptDir = path.dirname(fileURLToPath(import.meta.url))
const frontendDir = path.resolve(scriptDir, '..')
const srcDir = path.join(frontendDir, 'src')

const requireFromFrontend = createRequire(path.join(frontendDir, 'package.json'))
const syncApi = requireFromFrontend('typescript/unstable/sync')
const ast = requireFromFrontend('typescript/unstable/ast')
const { API } = syncApi
const { SyntaxKind } = ast

const SELF_TEST = process.argv.includes('--self-test')

// ---------- 路径别名（读 tsconfig.app.json，不硬编码） ----------
function stripJsonComments(text) {
  let out = ''
  let inStr = false
  let escape = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    const next = text[i + 1]
    if (inStr) {
      out += ch
      if (escape) escape = false
      else if (ch === '\\') escape = true
      else if (ch === '"') inStr = false
      continue
    }
    if (ch === '"') { inStr = true; out += ch; continue }
    if (ch === '/' && next === '/') { while (i < text.length && text[i] !== '\n') i++; out += '\n'; continue }
    if (ch === '/' && next === '*') { i += 2; while (i < text.length && !(text[i] === '*' && text[i + 1] === '/')) i++; i++; continue }
    out += ch
  }
  return out
}

function loadPaths() {
  const cfgPath = path.join(frontendDir, 'tsconfig.app.json')
  const cfg = JSON.parse(stripJsonComments(fs.readFileSync(cfgPath, 'utf8')))
  const paths = (cfg.compilerOptions && cfg.compilerOptions.paths) || {}
  const mapped = []
  for (const [pattern, targets] of Object.entries(paths)) {
    const target = targets[0]
    const starIdx = pattern.indexOf('*')
    const prefix = starIdx >= 0 ? pattern.slice(0, starIdx) : pattern
    mapped.push({ prefix, target })
  }
  return mapped
}
const pathMappings = loadPaths()

function realSafe(p) {
  try {
    return fs.realpathSync.native ? fs.realpathSync.native(p) : fs.realpathSync(p)
  } catch {
    return null
  }
}
const srcReal = realSafe(srcDir)

// ---------- 收集源文件 ----------
function walkDir(dir, acc) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) walkDir(full, acc)
    else if (/\.(ts|tsx)$/.test(entry.name)) acc.push(full)
  }
}
const files = []
walkDir(srcDir, files)
files.sort()

function relPosix(abs) {
  return path.relative(srcDir, abs).split(path.sep).join('/')
}

// ---------- 模块解析 ----------
const RESOLVE_EXTS = ['', '.ts', '.tsx', '.d.ts']
const RESOLVE_INDEX = ['/index.ts', '/index.tsx', '/index.d.ts']

function resolveSpecifier(spec, fromFile) {
  let base = null
  for (const { prefix, target } of pathMappings) {
    if (spec.startsWith(prefix)) {
      const rest = spec.slice(prefix.length)
      base = path.resolve(frontendDir, target.replace('*', rest))
      break
    }
  }
  if (base === null) {
    if (spec.startsWith('./') || spec.startsWith('../')) {
      base = path.resolve(path.dirname(fromFile), spec)
    } else {
      return { external: true }
    }
  }
  for (const ext of RESOLVE_EXTS) {
    const candidate = base + ext
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      const real = realSafe(candidate)
      if (real && srcReal && real.toLowerCase().startsWith(srcReal.toLowerCase())) {
        return { abs: real, internal: true }
      }
    }
  }
  for (const idx of RESOLVE_INDEX) {
    const candidate = base + idx
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      const real = realSafe(candidate)
      if (real && srcReal && real.toLowerCase().startsWith(srcReal.toLowerCase())) {
        return { abs: real, internal: true }
      }
    }
  }
  return { unresolved: true }
}

// ---------- AST 遍历（边分类） ----------
const edges = []

function symbolName(specNode) {
  return (specNode.propertyName && specNode.propertyName.text) || specNode.name.text
}

function lineOf(node, sf) {
  const { line } = sf.getLineAndCharacterOfPosition(node.getStart(sf))
  return line + 1
}

function addEdge(fromFile, sf, node, spec, kind, symbols) {
  const resolved = resolveSpecifier(spec, fromFile)
  if (resolved.external || !resolved.internal) return
  edges.push({
    from: relPosix(fromFile),
    to: relPosix(resolved.abs),
    kind,
    line: lineOf(node, sf),
    specifier: spec,
    symbols,
  })
}

function importTypeArgumentText(node) {
  if (ast.isLiteralTypeNode(node)) return node.literal && node.literal.text
  if (ast.isStringLiteral(node)) return node.text
  return null
}

function visit(node, parent, fromFile, sf) {
  if (ast.isImportDeclaration(node)) {
    const spec = node.moduleSpecifier.text
    const clause = node.importClause
    const symbols = []
    let typeOnly = false
    if (clause) {
      typeOnly = clause.phaseModifier === SyntaxKind.TypeKeyword
      if (clause.name) symbols.push({ name: clause.name.text, kind: typeOnly ? 'type' : 'value' })
      const nb = clause.namedBindings
      if (nb && ast.isNamespaceImport(nb)) {
        symbols.push({ name: nb.name.text, kind: typeOnly ? 'type' : 'value' })
      } else if (nb && ast.isNamedImports(nb)) {
        for (const el of nb.elements) {
          const elType = el.isTypeOnly === true
          symbols.push({ name: symbolName(el), kind: elType ? 'type' : 'value' })
        }
      }
    }
    if (typeOnly) for (const s of symbols) s.kind = 'type'
    addEdge(fromFile, sf, node, spec, typeOnly ? 'type-only' : 'value', symbols)
    return
  }

  if (ast.isExportDeclaration(node)) {
    if (!node.moduleSpecifier) return
    const spec = node.moduleSpecifier.text
    const typeOnly = node.isTypeOnly === true
    const symbols = []
    const clause = node.exportClause
    if (clause && ast.isNamedExports(clause)) {
      for (const el of clause.elements) {
        const elType = el.isTypeOnly === true
        symbols.push({ name: symbolName(el), kind: elType ? 'type' : 'value' })
      }
    } else if (clause && ast.isNamespaceExport(clause)) {
      symbols.push({ name: clause.name.text, kind: typeOnly ? 'type' : 'value' })
    } else {
      symbols.push({ name: '*', kind: typeOnly ? 'type' : 'value' })
    }
    if (typeOnly) for (const s of symbols) s.kind = 'type'
    addEdge(fromFile, sf, node, spec, typeOnly ? 'type-only' : 'value', symbols)
    return
  }

  if (ast.isImportTypeNode(node)) {
    const spec = importTypeArgumentText(node.argument)
    if (spec) addEdge(fromFile, sf, node, spec, 'type-only', [])
    return
  }

  if (ast.isCallExpression(node)) {
    const arg = node.arguments[0]
    if (arg && ast.isStringLiteral(arg)) {
      if (node.expression && node.expression.kind === SyntaxKind.ImportKeyword) {
        addEdge(fromFile, sf, node, arg.text, 'dynamic', [])
        return
      }
      if (node.expression && ast.isIdentifier(node.expression) && node.expression.text === 'require') {
        addEdge(fromFile, sf, node, arg.text, 'dynamic', [])
        return
      }
    }
  }

  node.forEachChild((child) => visit(child, node, fromFile, sf))
}

// ---------- 启动编译器服务并遍历 ----------
const api = new API({ cwd: frontendDir })
try {
  const snap = api.updateSnapshot({ openProjects: [path.join(frontendDir, 'tsconfig.app.json')] })
  const project = snap.getProjects()[0]
  for (const file of files) {
    const sf = project.program.getSourceFile(file)
    if (!sf) continue
    visit(sf, null, file, sf)
  }
} finally {
  api.close()
}

// 去重（与 R1 同口径）
const seen = new Set()
const deduped = []
for (const e of edges) {
  const key = [e.from, e.to, e.kind, e.line, e.specifier, e.symbols.map((s) => s.name).join(',')].join('|')
  if (seen.has(key)) continue
  seen.add(key)
  deduped.push(e)
}

// ---------- 路径判定 ----------
const BUSINESS_PREFIXES = [
  'components/onboarding/',
  'components/assets/',
  'components/prompts/',
  'components/storyboard/',
  'components/admin/',
  'components/modals/',
]
const isLib = (rel) => rel.startsWith('lib/')
const isApi = (rel) => rel.startsWith('api/')
const isUi = (rel) => rel.startsWith('components/ui/')
const isBusinessComp = (rel) => BUSINESS_PREFIXES.some((p) => rel.startsWith(p))
const isApp = (rel) => rel === 'App.tsx'
const isAnyComponent = (rel) => rel.startsWith('components/')

const valueEdges = deduped.filter((e) => e.kind === 'value')
const typeOnlyEdges = deduped.filter((e) => e.kind === 'type-only')
const dynamicEdges = deduped.filter((e) => e.kind === 'dynamic')

// ---------- 规则 1：值导入环（Tarjan SCC + 初等环） ----------
function analyzeValueGraph(edgeList) {
  const adj = new Map()
  const nodeSet = new Set()
  for (const e of edgeList) {
    nodeSet.add(e.from)
    nodeSet.add(e.to)
    if (!adj.has(e.from)) adj.set(e.from, new Set())
    adj.get(e.from).add(e.to)
  }
  const nodes = [...nodeSet].sort()

  const indexMap = new Map()
  const low = new Map()
  const onStack = new Set()
  const stack = []
  let idx = 0
  const sccs = []
  function strong(v) {
    indexMap.set(v, idx)
    low.set(v, idx)
    idx++
    stack.push(v)
    onStack.add(v)
    for (const w of adj.get(v) || []) {
      if (!indexMap.has(w)) {
        strong(w)
        low.set(v, Math.min(low.get(v), low.get(w)))
      } else if (onStack.has(w)) {
        low.set(v, Math.min(low.get(v), indexMap.get(w)))
      }
    }
    if (low.get(v) === indexMap.get(v)) {
      const scc = []
      let w
      do {
        w = stack.pop()
        onStack.delete(w)
        scc.push(w)
      } while (w !== v)
      sccs.push(scc.sort())
    }
  }
  for (const v of nodes) if (!indexMap.has(v)) strong(v)
  const sccGe2 = sccs.filter((s) => s.length >= 2)

  const cycles = []
  for (const scc of sccGe2) {
    const sccSet = new Set(scc)
    for (const start of scc) {
      const pathArr = [start]
      const inPath = new Set([start])
      function dfs(u) {
        for (const v of adj.get(u) || []) {
          if (!sccSet.has(v)) continue
          if (v === start) cycles.push([...pathArr])
          else if (!inPath.has(v) && v > start) {
            inPath.add(v)
            pathArr.push(v)
            dfs(v)
            pathArr.pop()
            inPath.delete(v)
          }
        }
      }
      dfs(start)
    }
  }
  return { sccGe2: sccGe2.length, cycles }
}

// ---------- 违规收集 ----------
const violations = []

// 规则 1
const valueGraph = analyzeValueGraph(valueEdges)
for (const cycle of valueGraph.cycles) {
  violations.push({ rule: 'R1 值导入环', from: cycle[0], to: cycle[cycle.length - 1], line: 0, cycle })
}

// 规则 2：lib → api（值边）
for (const e of valueEdges) {
  if (isLib(e.from) && isApi(e.to)) {
    violations.push({ rule: 'R2 lib→api 值导入', from: e.from, to: e.to, line: e.line, specifier: e.specifier })
  }
}

// 规则 3：ui → 业务域（值边）
for (const e of valueEdges) {
  if (isUi(e.from) && (isBusinessComp(e.to) || isApp(e.to))) {
    violations.push({ rule: 'R3 ui→业务 值导入', from: e.from, to: e.to, line: e.line, specifier: e.specifier })
  }
}

// 规则 4：api → components/App（值边，防回潮）
for (const e of valueEdges) {
  if (isApi(e.from) && (isAnyComponent(e.to) || isApp(e.to))) {
    violations.push({ rule: 'R4 api→组件/App 值导入', from: e.from, to: e.to, line: e.line, specifier: e.specifier })
  }
}

// type-only 豁免计数（各方向上被豁免的边数，供报告核对）
const exemptByDirection = {
  'lib→api': typeOnlyEdges.filter((e) => isLib(e.from) && isApi(e.to)).length,
  'ui→业务': typeOnlyEdges.filter((e) => isUi(e.from) && (isBusinessComp(e.to) || isApp(e.to))).length,
  'api→组件/App': typeOnlyEdges.filter((e) => isApi(e.from) && (isAnyComponent(e.to) || isApp(e.to))).length,
}

// ---------- 自证：注入一条假违规边 ----------
if (SELF_TEST) {
  const fake = { rule: 'R3 ui→业务 值导入', from: 'components/ui/button.tsx', to: 'components/onboarding/PickPage.tsx', line: 1, specifier: '@/components/onboarding/PickPage' }
  violations.push(fake)
  console.log('[self-test] 已注入假边 components/ui/button.tsx → components/onboarding/PickPage.tsx')
}

// ---------- 输出 ----------
console.log(`[layers] 源文件 ${files.length} · value 边 ${valueEdges.length} · type-only 边 ${typeOnlyEdges.length}（豁免）· dynamic 边 ${dynamicEdges.length}`)
console.log(`[layers] R1 值导入环: ${valueGraph.sccGe2} 个 SCC(≥2) / ${valueGraph.cycles.length} 条环`)
console.log(`[layers] R2 lib→api 值边: ${violations.filter((v) => v.rule === 'R2 lib→api 值导入').length}`)
console.log(`[layers] R3 ui→业务 值边: ${violations.filter((v) => v.rule === 'R3 ui→业务 值导入').length}`)
console.log(`[layers] R4 api→组件/App 值边: ${violations.filter((v) => v.rule === 'R4 api→组件/App 值导入').length}`)
console.log(`[layers] type-only 豁免计数 lib→api=${exemptByDirection['lib→api']} ui→业务=${exemptByDirection['ui→业务']} api→组件/App=${exemptByDirection['api→组件/App']}`)

if (violations.length > 0) {
  console.error(`[layers] 未通过：${violations.length} 条违规。`)
  for (const v of violations) {
    const loc = v.line > 0 ? `${v.from}:${v.line}` : v.from
    const cycle = v.cycle ? `  环: ${v.cycle.join(' → ')}` : ''
    console.error(`  - [${v.rule}] ${loc} → ${v.to}${cycle}`)
  }
  process.exit(1)
}

console.log('[layers] 通过：四条分层规则全部为 0 违规。')
process.exit(0)
