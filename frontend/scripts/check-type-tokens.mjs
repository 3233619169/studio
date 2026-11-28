import { readdirSync, readFileSync } from "node:fs"
import { join, relative, sep } from "node:path"

/**
 * 字号纪律：业务组件只走 text-ui-body / text-ui-label / text-ui-title 三档，
 * 紧凑密度（html[data-density]）才能整体降一档；写死 text-sm / text-[13px] 会漏出这套刻度。
 * src/components/ui（shadcn 原语）与 src/components/ai-elements（AI Elements 官方 registry
 * 原样落地的组件）允许保留 Tailwind 原生档位——它们是上游源码，不在业务字号纪律约束内。
 */
// `text-[13px]` 这类任意值以 `]` 结尾，后面接空格/引号都不是词边界，
// 旧写法结尾的 `\b` 因而永远不匹配——任意字号全部漏检，检查器假 PASS。
// 改用「后面不能再接字母/数字/连字符」的前瞻：`text-sm`、`text-lg/6`、`text-[13px]` 都能抓到。
const RAW_SIZE = /\btext-(xs|sm|base|lg|xl|2xl|3xl|\[[0-9.]+(?:rem|px|em)\])(?![\w-])/
const UI_TOKEN = /\btext-ui-([a-z0-9-]+)(?![\w-])/g
const SRC = join(process.cwd(), "src")

// 令牌名也必须校验：`text-ui-2xs` 这种「长得像令牌、其实没定义」的类名不会产出任何
// CSS 规则，浏览器直接回落到 16px，而只查裸字号的旧规则会放它过去（build 假绿）。
// 真源是 index.css 的 `--text-ui-*` 声明；声明里有、代码里用，才算可用。
const DEFINED_UI_TOKENS = new Set(
  [...readFileSync(join(SRC, "index.css"), "utf8").matchAll(/--text-ui-([a-z0-9-]+)\s*:/g)].map(
    (match) => match[1],
  ),
)

function* walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(path)
    else if (/\.(tsx|ts)$/.test(entry.name)) yield path
  }
}

const toPosix = (p) => p.split(sep).join("/")
const offenders = []

for (const file of walk(SRC)) {
  const rel = toPosix(relative(SRC, file))
  if (rel.startsWith("components/ui/") || rel.startsWith("components/ai-elements/")) continue
  readFileSync(file, "utf8")
    .split(/\r?\n/)
    .forEach((line, index) => {
      if (RAW_SIZE.test(line)) {
        offenders.push(`${toPosix(relative(process.cwd(), file))}:${index + 1}: 裸字号 ${line.trim().slice(0, 100)}`)
      }
      for (const match of line.matchAll(UI_TOKEN)) {
        if (!DEFINED_UI_TOKENS.has(match[1])) {
          offenders.push(
            `${toPosix(relative(process.cwd(), file))}:${index + 1}: 未定义令牌 text-ui-${match[1]}`,
          )
        }
      }
    })
}

if (offenders.length) {
  process.stdout.write(
    "字号令牌检查失败：以下位置写死了原生/任意字号或用了未定义的 text-ui-* 令牌，请改用 text-ui-body | text-ui-label | text-ui-title | text-ui-micro\n" +
      offenders.join("\n") +
      "\n",
  )
  process.exit(1)
}

process.stdout.write("PASS 字号令牌：src 内除 components/ui 外无裸字号\n")
