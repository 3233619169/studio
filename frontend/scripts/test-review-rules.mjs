import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { join } from "node:path"

import {
  ASSET_FAILURE_LABELS,
  MEDIA_FAILURE_LABELS,
  canSubmitReview,
} from "../src/lib/reviewLabels.ts"

const frontend = process.cwd()
const server = join(frontend, "..", "scripts", "studio_server.py")

/** 服务端集合是拒收标签的唯一真源，前端只允许逐字一致 */
function serverLabels(source, declaration) {
  const start = source.indexOf(declaration)
  assert.notEqual(start, -1, `${declaration} 不在 studio_server.py 里`)
  const block = source.slice(start, source.indexOf("}", start))
  return [...block.matchAll(/"([a-z_]+)"/g)].map((m) => m[1]).sort()
}

const raw = readFileSync(server, "utf8")
const assetEnum = serverLabels(raw, "allowed_labels = {")
const mediaEnum = serverLabels(raw, "allowed_failure_labels = {")

const assetUi = ASSET_FAILURE_LABELS.map((o) => o.value).sort()
const mediaUi = MEDIA_FAILURE_LABELS.map((o) => o.value).sort()
assert.deepEqual(assetUi, assetEnum, "资产拒收标签与服务端 allowed_labels 不一致")
assert.deepEqual(mediaUi, mediaEnum, "素材拒收标签与服务端 allowed_failure_labels 不一致")
assert.equal(new Set(mediaUi).size, mediaUi.length, "素材标签重复")
assert.equal(new Set(assetUi).size, assetUi.length, "资产标签重复")

// 验收不强制说明；拒收必须「说明 + 类别」两样都齐
assert.equal(canSubmitReview("accepted", "", ""), true)
assert.equal(canSubmitReview("accepted", "画面好", "identity"), true)
assert.equal(canSubmitReview("rejected", "", "identity"), false)
assert.equal(canSubmitReview("rejected", "   ", "identity"), false)
assert.equal(canSubmitReview("rejected", "口型不对", ""), false)
assert.equal(canSubmitReview("rejected", "口型不对", "lip_sync"), true)

process.stdout.write(
  `PASS 验收规则：资产 ${assetUi.length} 项、素材 ${mediaUi.length} 项与服务端枚举逐字一致（8 例）\n`,
)
