import assert from "node:assert/strict"
import { workflowContinueLabel } from "../src/lib/workflowLabels.ts"

// 旧 selection 模型的 normalize/workflowStage/canOpen 已随 P1.3 删除；
// 这里只保留 Stage1Page 顶部「继续」文案的纯函数用例。
assert.equal(workflowContinueLabel(null), null)
assert.equal(workflowContinueLabel({ stage: 1, has_draft: false }), null)
assert.equal(workflowContinueLabel({ stage: 2 }), "前往剧本审核")
assert.equal(workflowContinueLabel({ stage: 3 }), "继续分镜与视频")
assert.equal(workflowContinueLabel({ stage: 2, task: { status: "running" } }), null)

process.stdout.write("PASS stage-1 continuation labels\n")