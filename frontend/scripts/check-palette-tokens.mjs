import { readdirSync, readFileSync } from "node:fs"
import { join, relative, sep } from "node:path"

/**
 * 色板纪律：业务组件只能使用语义令牌（primary / success / info / destructive /
 * muted / border / card …），不许直接写 Tailwind 调色板色阶。
 *
 * 为什么：色阶是「一套颜色」而不是「一种含义」。同一个 amber-600 在 A 处表示警告、
 * 在 B 处表示强调，主题切换或对比度整改时没人能判断哪一处该跟着改。语义令牌在
 * src/index.css 里定义一次（含 .dark 与 data-density 覆盖），改一处全站生效。
 *
 * 琥珀色（warning）已按 shadcn 官方口径删除：官方 Alert / Badge / Button 都没有 warning 档，
 * 「注意但非错误」统一并入 destructive，进行中统一用 info。
 *
 * 豁免范围：src/components/ui 与 src/components/ai-elements 是上游 registry 源码，
 * 保持原样便于后续与官方同步；StyleCardGrid 的画风卡色是数据而非样式，单独放行。
 */
const PALETTE = [
  "purple",
  "violet",
  "indigo",
  "blue",
  "sky",
  "cyan",
  "teal",
  "emerald",
  "green",
  "lime",
  "yellow",
  "amber",
  "orange",
  "red",
  "rose",
  "pink",
  "fuchsia",
  "slate",
  "gray",
  "zinc",
  "neutral",
  "stone",
]

const SHADES = "50|100|200|300|400|500|600|700|800|900|950"
const RAW_PALETTE = new RegExp(
  String.raw`\b(?:bg|text|border|from|to|via|ring|shadow|divide|outline|fill|stroke|decoration|placeholder)-(?:${PALETTE.join("|")})-(?:${SHADES})(?!/)`,
)
const SRC = join(process.cwd(), "src")
const EXEMPT_DIRS = ["components/ui/", "components/ai-elements/", "__tests__/"]
const EXEMPT_FILES = ["components/onboarding/novel/StyleCardGrid.tsx"]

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
  if (EXEMPT_DIRS.some((d) => rel.startsWith(d)) || EXEMPT_FILES.includes(rel)) continue
  readFileSync(file, "utf8")
    .split(/\r?\n/)
    .forEach((line, index) => {
      const match = line.match(RAW_PALETTE)
      if (match) {
        offenders.push(
          `${toPosix(relative(process.cwd(), file))}:${index + 1}: ${match[0]} — ${line.trim().slice(0, 90)}`,
        )
      }
    })
}

if (offenders.length) {
  process.stdout.write(
    "色板令牌检查失败：以下位置写死了调色板色阶，请改用语义令牌\n" +
      "（primary / success / info / destructive / muted / border / card …）\n" +
      offenders.join("\n") +
      "\n",
  )
  process.exit(1)
}

process.stdout.write("PASS 色板令牌：业务组件内无 Tailwind 调色板色阶\n")
