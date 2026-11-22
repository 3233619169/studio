import assert from "node:assert/strict"
import * as workspaceNavigation from "../src/lib/workspaceNavigation.js"

const { shouldBlockUnsavedSelectionChange } = workspaceNavigation

const base = {
  dirty: true,
  currentKind: "episode",
  nextKind: "episode",
  currentEpisode: 1,
  nextEpisode: 1,
  currentProject: "project-a",
  nextProject: "project-a",
}

// 树内同节点、同集、同剧目：放行
assert.equal(shouldBlockUnsavedSelectionChange(base), false)
// 集 → 段 / 成片：剧本面板被卸载，拦
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, nextKind: "segment" }), true)
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, nextKind: "final" }), true)
// 即使在项目阶段与集阶段之间，脏状态也必须先保存或离开确认
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, currentKind: "project" }), true)
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, nextKind: "project" }), true)
// 段 → 段（同集）：始终不在剧本面板上，放行
assert.equal(
  shouldBlockUnsavedSelectionChange({ ...base, currentKind: "segment", nextKind: "segment" }),
  false
)
// 换集、换剧目：无论节点类型都拦
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, nextEpisode: 2 }), true)
assert.equal(
  shouldBlockUnsavedSelectionChange({ ...base, currentKind: "segment", nextKind: "segment", nextEpisode: 2 }),
  true
)
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, nextProject: "project-b" }), true)
assert.equal(
  shouldBlockUnsavedSelectionChange({ ...base, currentKind: "project", nextKind: "project", nextEpisode: 3 }),
  true
)
// 不脏一律放行
assert.equal(shouldBlockUnsavedSelectionChange({ ...base, dirty: false, nextKind: "segment" }), false)
assert.equal(workspaceNavigation.combineWorkspaceDirtyState?.(false, true), true)
assert.equal(workspaceNavigation.combineWorkspaceDirtyState?.(true, false), true)
assert.equal(workspaceNavigation.combineWorkspaceDirtyState?.(false, false), false)
assert.equal(workspaceNavigation.combineWorkspaceDirtyState?.(false, false, true), true)
assert.equal(shouldBlockUnsavedSelectionChange({
  ...base,
  dirty: workspaceNavigation.combineWorkspaceDirtyState?.(false, true) || false,
  currentKind: "project",
  nextEpisode: 2,
}), true)
assert.deepEqual(workspaceNavigation.getWorkspaceStageLayout?.("plan", true), {
  showGenerationSettings: true,
  showEpisodePlan: true,
  showGenerationAction: true,
  showNovelSource: true,
  sourceFirst: false,
  sourceCollapsed: true,
})
assert.deepEqual(workspaceNavigation.getWorkspaceStageLayout?.("plan", false), {
  showGenerationSettings: false,
  showEpisodePlan: true,
  showGenerationAction: false,
  showNovelSource: true,
  sourceFirst: true,
  sourceCollapsed: false,
})
assert.deepEqual(workspaceNavigation.getWorkspaceStageLayout?.("script", true), {
  showGenerationSettings: true,
  showEpisodePlan: false,
  showGenerationAction: true,
  showNovelSource: false,
  sourceFirst: false,
  sourceCollapsed: false,
})

process.stdout.write("PASS workspace navigation, dirty aggregation, and stage layout (19 cases)\n")
