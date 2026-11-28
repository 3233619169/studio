import { readdirSync, readFileSync } from "node:fs"
import { join, relative, sep } from "node:path"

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
const COLOR_UTILITIES = "bg|text|border|from|to|via|ring|shadow|divide|outline|fill|stroke|decoration|placeholder"
const RULES = [
  {
    name: "Tailwind 调色板",
    pattern: new RegExp(
      String.raw`\b(?:${COLOR_UTILITIES})-(?:${PALETTE.join("|")})-(?:${SHADES})(?!/)`,
      "g",
    ),
  },
  { name: "任意 Hex", pattern: /#[0-9a-f]{8}\b|#[0-9a-f]{6}\b|#[0-9a-f]{4}\b|#[0-9a-f]{3}\b/gi },
  {
    name: "white/black 硬编码",
    pattern: new RegExp(
      String.raw`\b(?:${COLOR_UTILITIES})-(?:white|black)(?:/(?:\d+|\[[^\]]+\])|\[[^\]]+\])?`,
      "g",
    ),
  },
  {
    name: "white/black RGB",
    pattern: /rgba?\(\s*(?:255\s*,\s*255\s*,\s*255|0\s*,\s*0\s*,\s*0)/gi,
  },
]

const SRC = join(process.cwd(), "src")
const EXEMPT_DIRS = ["components/ui/", "components/ai-elements/", "__tests__/"]
const EXEMPT_FILES = {
  "components/onboarding/novel/StyleCardGrid.tsx": "画风卡色带来自资产描述，是业务数据而非界面语义色",
  "components/prompts/ColorPaletteSwatch.tsx": "取色盘展示和编辑用户提供的 HEX 数据",
}
const TOKEN_EXCEPTIONS = {
  "components/onboarding/novel/AssetShowcaseCard.tsx": {
    "from-black/70": "图片 hover 操作条的媒体渐变遮罩",
    "via-black/25": "图片 hover 操作条的媒体渐变遮罩",
  },
  "components/onboarding/novel/AssetInspectorDetail.tsx": {
    "bg-black/40": "图片放大控件在媒体预览上的遮罩",
    "text-white/60": "图片放大控件在媒体预览上的前景色",
  },
}

function* walk(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) yield* walk(path)
    else if (/\.(tsx|ts)$/.test(entry.name)) yield path
  }
}

const toPosix = (path) => path.split(sep).join("/")
const offenders = []

for (const file of walk(SRC)) {
  const rel = toPosix(relative(SRC, file))
  if (EXEMPT_DIRS.some((dir) => rel.startsWith(dir)) || EXEMPT_FILES[rel]) continue
  const exceptions = TOKEN_EXCEPTIONS[rel] ?? {}
  readFileSync(file, "utf8")
    .split(/\r?\n/)
    .forEach((line, index) => {
      for (const rule of RULES) {
        for (const match of line.matchAll(rule.pattern)) {
          if (exceptions[match[0]]) continue
          offenders.push(
            `src/${rel}:${index + 1}: ${match[0]} — ${rule.name} — ${line.trim().slice(0, 90)}`,
          )
          break
        }
      }
    })
}

if (offenders.length) {
  process.stdout.write(
    "色板令牌检查失败：以下位置写死了调色板、Hex 或 white/black，请改用语义令牌\n" +
      "（primary / success / info / destructive / muted / border / card / stage …）\n" +
      offenders.join("\n") +
      "\n",
  )
  process.exit(1)
}

process.stdout.write("PASS 色板令牌：业务组件内无调色板、Hex 或 white/black 硬编码\n")
