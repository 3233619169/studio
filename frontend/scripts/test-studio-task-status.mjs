import assert from "node:assert/strict"
import {
  countClearableStudioTasks,
  getStudioTaskStatusPresentation,
  isStudioTaskStatusClearable,
} from "../src/lib/studioTaskStatus.js"

assert.deepEqual(getStudioTaskStatusPresentation("needs_query"), {
  variant: "info",
  label: "待查询",
})
assert.deepEqual(getStudioTaskStatusPresentation("submitted"), {
  variant: "secondary",
  label: "已提交",
})
assert.deepEqual(getStudioTaskStatusPresentation("done"), {
  variant: "success",
  label: "完成",
})
assert.deepEqual(getStudioTaskStatusPresentation("cancel_requested"), {
  variant: "info",
  label: "正在取消",
})

for (const status of ["done", "error", "cancelled"]) {
  assert.equal(isStudioTaskStatusClearable(status), true, `${status} should be clearable`)
}
for (const status of ["running", "submitted", "needs_query", "cancel_requested"]) {
  assert.equal(isStudioTaskStatusClearable(status), false, `${status} should be retained`)
}
assert.equal(countClearableStudioTasks({ done: 12, error: 2, cancelled: 1 }), 15)
assert.equal(countClearableStudioTasks({ submitted: 30, needs_query: 4, running: 1 }), 0)

process.stdout.write("PASS studio task status labels and terminal clearability\n")
