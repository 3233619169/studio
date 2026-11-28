# 旧门禁残留清理清单（skill → Web 迁移后）

> **历史审计（CLI 已删除）**：本文成稿时项目仍有 CLI；2026-11-25 Web-only 收口后 `studio` 命令、`studio_core/cli/`、模块级入口均已删除，旧 `model/ch-N.lock.json` 也不再是 Web 读路径。遗留代码判断以 `docs/single-chain-migration-report-2026-11-25.md` 为准。

- 日期：2026-11-25
- 范围：`server/`、`scripts/`、`frontend/src/`、`tests/`、`docs/`
- 判定口径：**以“这个门现在是否还在真实入口上执行”为准**，不以文件是否存在为准。
- 结论：**“整章锁定才能出分镜”的后端大闸已经拆了；本轮把审计清单里剩余的假门、半套门、死 API 与旧契约字段全部收口。**
- 执行状态（2026-11-25）：**P0-1~5、P1-6~13、P2-14~16 已全部完成；最终验证见第九节。** 第二~八节保留为审计过程快照。

## 一、先给结论

1. **整章资产锁定 → 出分镜**：后端已删除。`server/routers/storyboard.py` 的出分镜入口只剩剧本门（`storyboard.py:80` `_require_script_ready`），不再调用 `check_episode_assets` 或 `asset_list_gate`；CHANGELOG 2026-11-21 有明确记录（`CHANGELOG.md:80-89`）。
2. **前端仍有一套更严的资产提示词门**：`AssetGalleryPanel.tsx:942-970` 用 `promptsReady` 直接 `disabled` 掉“下一步：规划分镜”。后端只要求剧本 ready，两边不一致；这是当前最像“旧整章门”的活代码。
3. **分场确认门、未登记资产门、TODO 槽补全门**：后端均已无对应事件/接口，前端仍保留完整 UI、状态、请求字段和测试。
4. **六阶段锁稿门、六把锁 preflight、八阶段 `pipeline_spec`**：Web 不执行，CLI 仍在，且 `pipeline_spec` 自检已经失败（引用了已删除的 `drama.py`）。
5. **旧编译锁 `model/ch-N.lock.json`**：Web 不读不写，`StoryboardView` 的 `artifacts.lock` 恒为 `exists:false`；CLI `check_delivery` / `drama_core` 仍按它判。
6. **Web 真正还在执行的门只有三层**：剧本门、编译期 h3/参考图门、`/api/storyboard/export-messages` 的部分交付门。导出 ZIP 下载无门（`tests/test_web_export_gates.py:1,50-53` 明确断言“门禁已移除”）。

## 二、现状矩阵

| # | 旧门 / 机制 | 关键位置 | Web 是否生效 | 现状判定 |
|---|---|---|---|---|
| 1 | 整章资产锁定 → 出分镜 | `server/routers/storyboard.py:80`；`CHANGELOG.md:80-89` | 否 | 后端已删；前端另有提示词硬门（#10） |
| 2 | 分场确认门 `scene_confirm` / `scene_plan_hash` | 前端 `NovelFlowPage.tsx:178,1721,1763,1805,3474`；后端 0 命中 | 否 | 后端无事件，前端整套仍活 |
| 3 | 未登记资产门 `asset_coverage` / `acknowledge_unregistered` | 前端 `NovelFlowPage.tsx:384,1718,1758-1760`；后端 0 命中 | 否 | 后端无事件，前端整套仍活 |
| 4 | TODO 槽补全 / `complete_only` | 前端 `actions.ts:493`；后端 0 命中 | 否 | 前端调用不存在路由（404） |
| 5 | 六阶段锁稿门 `script_pipeline` | `scripts/script_pipeline.py:47,135,156,188,203,551` | 否 | `story_bible` 只用状态常量；门函数零生产调用 |
| 6 | 六把锁 preflight | `scripts/work_locks.py:16-34,145`；`scripts/drama_core.py:969-975` | 否 | 只在 CLI preflight；`seam` 从未由 Web 写入 |
| 7 | 八阶段流水线 `pipeline_spec` | `scripts/pipeline_spec.py:146,160,188,247`；`server/routers/system.py:96-107` | 仅 `styles`/`numbers` | 阶段/命令/锁/runs 全是旧壳；自检失败 |
| 8 | 旧编译锁 `model/ch-N.lock.json` | `scripts/check_delivery.py:1158,1174`；`scripts/drama_core.py:108-109,2350`；`server/routers/storyboard.py:2055` | 否 | Web 改用 `source_manifest`；旧锁只留 CLI 与恒 false 的视图字段 |
| 9 | 资产清单 lock/unlock | `server/routers/assets.py:55-59,821-841`；`actions.ts:386-391` | 只当编辑锁，不再当门 | 前端传 `ep`，后端只读 `chapter`；实际锁全项目 |
| 10 | 资产提示词 readiness 硬门 | `frontend/.../AssetGalleryPanel.tsx:942-970` | **是** | 后端不拦，前端拦 |
| 11 | 付费确认 token | `scripts/confirm_gate.py:76`；`server/routers/system.py:190`；`server/routers/assets.py:62-67` | 否 | 只签发，不消费；请求模型没有 token 字段 |
| 12 | 导出下载门 | `server/routers/export.py`；`tests/test_web_export_gates.py:1,50-53` | 否 | 代码/测试明确“已移除”，但新项目仍写 `gates.export=block` |
| 13 | 旧交付预检面板/API | `docs/production-rules.md:53-57`；`docs/test-baseline.md:84-90`；`tests/test_delivery_report.py:93-124` | 否 | 代码已无面板/API/`_delivery_gate`，文档与测试仍按旧形态写 |

## 三、清理清单

### P0：会误导用户 / 假门 / 红灯（先做）

1. **去掉“资产提示词未就绪就不能规划分镜”的前端硬门**
   - 位置：`frontend/src/components/onboarding/novel/AssetGalleryPanel.tsx:942-970`（`disabled={!canRun || !promptsReady}`）。
   - 事实：后端出分镜只查剧本（`storyboard.py:80`）；`promptsReady` 是 `counts.promptsPending === 0`，属于资产出图层条件。
   - 动作：从“规划分镜”按钮移除 `!promptsReady` 禁用；提示词未就绪改为 tooltip/提醒，或按 v5 §12.8 把硬门移到“分镜转视频”（要求 `video_ready` 参考图），不要卡分镜创作。
   - 若决定保留硬门：必须同时在 `storyboard.py` 入口做同判，否则 curl 可绕过，形成“前端门、后端放行”的假门。

2. **删除 TODO 槽补全 / `complete_only` 整套前端契约**
   - 位置：`actions.ts:493-498` 调用 `/api/storyboard/regenerate-episode-h3`（后端无此路由）；`novelFlow.ts:256-266,297-313`；`ChapterTablePanel.tsx:2752-2770`；`streaming.ts` 的 `StoryboardCompletionResponse` / `StoryboardView.needs_completion` / `can_complete`。
   - 事实：后端 `preflight_prompts` 已把 `can_complete/can_refresh/can_rebuild_model` 硬编码为 `False`，注释写明“旧引擎动作全部退役”（`storyboard.py:402-405`）。
   - 动作：删前端补全按钮、确认文案、`completeStoryboard` action、相关类型与测试；后端在下一个契约版本删掉旧字段。
   - 测试：`chapterTablePanel.test.tsx:855-884`、`novelFlow.test.ts:2999-3090` 中补全/`can_complete` 用例一并删或改写。

3. **删除分场确认门 + 未登记资产门的前端残壳**
   - 位置：`SceneConfirmDialog.tsx` 全文件；`NovelFlowPage.tsx:178-220`（`sceneGateReportOf`）、`384-397`（`unregisteredIssuesOf`）、`726`（`ackUnregisteredRef`）、`1717-1722`、`1747`、`1758-1766`、`1805`、`3474-3485`；`streaming.ts` 的 `SceneGateReport`；`api/actions.ts:350,930,939` 的 `acknowledge_unregistered/scene_plan_hash` 参数。
   - 事实：全仓库 server 侧对 `scene_confirm`、`scene_plan_hash`、`asset_coverage`、`acknowledge_unregistered` 均 0 命中。
   - 动作：整簇删除，含 `sceneConfirm.test.tsx`；同步删 `types/index.ts` 中 `chapter_plan_locked` 等死枚举值。

4. **处理付费确认 token 的“假门”**
   - 位置：`scripts/confirm_gate.py:76` `consume()`；`server/routers/system.py:200` `issue()`；`server/routers/assets.py:62-67` `GenerateAssetImageRequest` 没有 `confirm_token` 字段。
   - 事实：`confirm_gate.consume` 除自测外零调用；前端传的 token 在执行端点被直接丢弃。
   - 动作：二选一——把 `consume(token, action, params, project)` 接进所有付费执行端点（不通过就 409），或删掉预览里的 token/“未确认绝不生成”承诺。不能保留“签发但不校验”。

5. **让交付预检的代码、测试、文档回到同一形态**
   - 位置：`tests/test_delivery_report.py:93-124` 断言 `/api/delivery/preflight`、`export_router._delivery_gate`、导出 409；`server/routers/export.py` 与 `server/routers` 均无这些符号；`docs/production-rules.md:53-57` 仍写“交付预检面板”。
   - 实测：`pytest tests/test_delivery_report.py` = **3 failed, 5 passed**（`test_preflight_api_returns_delivery_report`、`test_export_409_carries_blockers`、`test_warn_mode_gate_allows_export_unit`）。
   - 事实：`tests/test_web_export_gates.py:1,50-53` 明确断言“门禁已移除，不再有 X-Delivery-* 头”。
   - 动作：按 `docs/delivery-gate-necessity-2026-11-23.md` 的“判据保留、形态重做”结论二选一：
     - 若短期不做导出硬门：删这 3 条测试与 `_delivery_gate` 文档，`dramas.py:286` 不再写 `gates.export=block`；
     - 若要做：恢复 `/api/delivery/preflight` + 导出 409 + 配置读取，再让测试转绿。
   - 不要保留“新项目写 block、导出不读”的半套配置。

### P1：已死代码，直接删/收口

6. **`script_pipeline` 六阶段锁稿门**
   - 位置：`scripts/script_pipeline.py:47`（`script_pipeline_state.json`）、`:135` `set_stage_status`、`:156` `gate`、`:188` `mark_stale`、`:203` `upstream_ready`、`:551` `lock_gate_report`。
   - 事实：`story_bible.py:56` 只 import 状态常量；`gate/upstream_ready/lock_gate_report` 无生产调用，`script_pipeline_state.json` 无生产写入。
   - 动作：删门函数与状态文件读写，保留 `NOT_STARTED/AWAITING_CONFIRMATION/LOCKED` 常量供 `story_bible` 用；或把常量搬到 `story_bible` 内，整文件删除。
   - 验收：`rg "script_pipeline_state|lock_gate_report|upstream_ready"` 0 命中。

7. **`work_locks` 六把锁 + `drama_core.preflight` 六锁 FAIL**
   - 位置：`scripts/work_locks.py:16-34`（六锁）、`:84` `lock_values`、`:145` `blocking_locks`；`scripts/drama_core.py:60` `GATE_ORDER`、`:969-975`。
   - 事实：Web 不写 `drama_meta.json`（只有 `video_model` 写入时创建，且不含 `seam`）；前端 `seam` 选择器、`writePayloadOf` 里的 `seam_strategy` 后端不持久化（`server/routers/script.py` 无 `seam` 读取）。新 Web 项目一旦跑 CLI preflight，`seam` 必为 `unset` → FAIL。
   - 动作：二选一——删 `seam` 锁与前端选择器/载荷，只保留 `style_base/style_card/style_lock` 三项；或把 `seam` 真正写进 `drama_meta.json` 并在编译时使用。不要保留“UI 可选、后端不存、CLI 判 FAIL”的三截状态。
   - `pipeline_spec.manifest` 的 `locks/blocking_locks` 同步删；前端从未消费（只有 `types/protocol.ts:22-23` 类型）。

8. **`pipeline_spec` 旧八阶段注册表**
   - 位置：`scripts/pipeline_spec.py:43`（`import stage_plan`）、`:146/160/188`（三条 `{s}/drama.py ...` 命令）、`:247-273`（manifest 里的 `stages/gates/locks/blocking_locks/runs/read_slices`）；`server/routers/system.py:96-107` 原样返回。
   - 实测：`python scripts/pipeline_spec.py --self-test` 失败，三条：
     - `scaffold 引用了不存在的脚本：drama.py`
     - `apply 引用了不存在的脚本：drama.py`
     - `package 引用了不存在的脚本：drama.py`
   - 事实：`App.tsx:496-497` 只消费 `manifest.styles` 与 `manifest.numbers`；`stage_order/gates/stages/locks/blocking_locks/runs/read_slices` 无组件消费。
   - 动作：保留 `app_version()`、`styles`、`numbers`（`tests/test_openapi_contract.py:72-76` 依赖 `app_version`），删除阶段/命令/门/锁/runs 字段和 `stage_plan` 依赖；或按当前 Web 七段重写，但不要留失败自检。
   - 验收：`pipeline_spec.py --self-test` 通过；`rg "stage0-init|stage1-preflight|drama.py scaffold"` 0 命中。

9. **`/api/script/pipeline` 与前端 `ScriptPipeline*` 类型**
   - 位置：`server/routers/script.py:446-462` 返回 `current_stage/stages` 三字符串；`actions.ts:589-596`；`streaming.ts:733-850` 一整套 `ScriptPipelineStage/Bible/Ledger/Review/View`；`server/routers/script.py:63` `ScriptPipelineRequest`。
   - 事实：前端无组件调用 `getScriptPipeline/postScriptPipeline`；后端返回形状与前端类型不一致（只有 `stages: string[]`）。
   - 动作：删端点、请求模型、客户端方法与类型；`scripts/script_pipeline.py` 按 #6 收口。

10. **`/api/pipeline/runs` 与 manifest `runs`**
    - 位置：`server/routers/system.py:91-93` 恒返回 `runs: []`；`pipeline_spec.manifest` 的 `runs` 字段；`frontend/types/protocol.ts:28-30`。
    - 动作：删端点与字段；无前端调用。

11. **旧编译锁 `model/ch-N.lock.json`**
    - 位置：`scripts/check_delivery.py:1158`（无 `model/` 直接 WARN 返回）、`:1174` `drama_core.lock_status`；`scripts/drama_core.py:108-109,2350-2355`；`server/routers/storyboard.py:2055` `lock` 恒 false；`frontend/src/api/streaming.ts:463-489` `artifacts.lock`。
    - 事实：Web 编译以 `source_manifest` 判 stale（`server/routers/storyboard.py` `_chapter_source_state`），不写 `model/ch-N.lock.json`；`check_delivery` 对 Web 项目只会报“无法证明是编译产物”的 WARN。
    - 动作：CLI 侧改用 `source_manifest`，或明确把 `check_delivery` 标为旧项目专用；Web 契约删 `artifacts.lock`，类型同步删。

12. **前端死状态：`pending_assets` / `assetsPendingCount` / `assetLocked` 恢复 / `seam`**
    - `storyboardCardState` 在 `novelFlow.ts:2791-2806` 永不返回 `pending_assets`，但 `StoryboardCardState` 仍保留该成员，`assetsPendingCount`（`:3029-3050`）仍统计它 → 恒 0；页面/步骤条若使用会显示错误。
    - `NovelFlowPage.tsx:964-972` 等 hub 的 `asset_locked`，但 server hub 从未返回该字段（`dramas.py` 无 `asset_locked`）→ 刷新后锁定态丢失。
    - `NovelFlowPage.tsx:2586-2593` `pendingAssetEps` 仍用 `flow.assetLocked`；锁是“全项目锁”，会把所有章跳过。
    - `seam` 只在 `ChapterTablePanel` props 解构，无渲染/无请求；`novelFlow.ts:3480` 仍构造 `seam_strategy`。
    - 动作：删 `pending_assets` 成员/计数、`assetLocked` 状态与 `asset_lock_changed`、`seam` prop/状态/载荷；若保留资产锁，按 #15 重做语义。

13. **`StoryboardView` / `preflight-prompts` 的旧引擎字段**
    - 位置：`server/routers/storyboard.py:2020` 只产出 `draft/ready_to_compile/compiled`；`:2064-2068` `can_complete/can_rebuild_model/next_action`；`:394-414` `can_complete/can_refresh/can_rebuild_model/model_file/model_missing/missing_fields/warnings/delivery_ready/delivery_blockers`；`frontend/src/api/streaming.ts:496-508` 仍声明 `needs_completion/blocked/rebuild_model/complete_model`。
    - 动作：前端类型收窄为实际值；后端保留 `can_compile/can_view_prompts` 与 `delivery_*`，删已退役动作字段。`promptStateLabel`（`novelFlow.ts:315-350`）同步删 `needs_completion/blocked` 分支。

### P2：语义要跟 v5 一起改，不要单独“修锁”

14. **资产清单锁：从“整章大闸”改成 `chapter.locked` 或直接删**
    - 位置：`assets.py:55-59`（`LockAssetRequest` 只有 `chapter`）、`:821-841`（无 `code` 时 `list_assets(target_dir)` 锁全项目）、`actions.ts:387`（前端传 `ep`）。
    - 事实：`lock_asset` 不按章过滤；`mark_referenced/unmark_referenced`（`asset_list.py:399,413`）零生产调用；`guard_edit` 只在自测；`mark_chapter_appearances`（`:1059`）只在自测。
    - 动作（与 v5 §12.8/§13.2 一起）：
      - 若要保留“本章人选已确认”：`POST /api/assets/list/lock|unlock` 改走 `mark_referenced(chapter)`，前端传 `chapter` 不是 `ep`，`list_assets` 按章过滤 `locked`；
      - 若不做：删锁按钮、`locked` 字段、`LOCKED/PROPOSED` 状态与 `referenced_chapters` 旧键，避免“锁全项目/刷新丢失/无门”的三重误导。
    - 不要只改前端参数名，留下后端全项目锁。

15. **`asset_list` 两套锁语义收口**
    - `locked_eps`（`asset_list.py:374`）与新 `referenced_chapters`（`:383-394`）并存；API 仍叫 `locked`，但语义是“被章引用”。动作：统一到 `referenced_chapters` + `chapter.locked`，API 字段改 `referenced`，旧键只做迁移读取。

16. **文档与测试同步**
    - `docs/production-rules.md:53-57`：删“交付预检面板 / `/api/delivery/preflight` / 导出硬阻断”表述，改为当前 CLI `delivery_report.py` + Web 三层门的真实形态。
    - `docs/test-baseline.md:84-90`：删 `GateDeliveryPanel.tsx`、`/api/delivery/preflight`、`test_delivery_fix.py` 等不存在的条目；`gateDeliveryPanel.test.tsx` 实际不存在。
    - `docs/gate-symptom-index.md` 保留（CLI 排障仍有效），但加一句“Web 仅执行剧本/编译/export-messages 三层，其余为 CLI”。
    - `CHANGELOG.md:80-89` 是历史记录，不回改；但其中“清单非空仍自动补一次锁定”与当前代码不符，后续文档不要引用这句作为现状。

17. **CLI 门禁套件的去留（产品决策，不是纯清理）**
    - `scripts/verify_all.py`、`check_delivery.py`、`delivery_report.py`、`ledger.py`、`gate_waivers.py`、`gate_scope.py` 都是 CLI 孤岛，Web 不调用；但它们是判据真源，**不要按“旧代码”整批删**。
    - 按 `docs/delivery-gate-necessity-2026-11-23.md` 的结论：保留判据，合并成一个引擎，前置到保存/编译/导出；删“八道独立门/独立面板”的形态。
    - 如果确定 Web 是唯一入口，再把 `ledger.py`/`stage_plan.py`/旧 `drama.py` 命令链整体归档到 `docs/archive` 或 `scripts/legacy/`，不要零散删。

## 四、不要清掉的（现在还在生效）

| 门 / 锁 | 位置 | 为什么保留 |
|---|---|---|
| 正式剧本门 `_require_script_ready` | `server/routers/storyboard.py:80-95`；`server/core/script_state.py` | 2026-11-23 新门，防 35 秒/8 镜稿进分镜；新项目 `block`、旧项目 `warn` |
| 编译期参考图门 | `server/core/storyboard_compiler.py:390-391` | 动作级门：引用的资产必须有 `video_ready` 参考图，正是 v5 要的形态 |
| `export-messages` 交付门 | `server/routers/storyboard.py:531-540` | 真实 409，拦“字段/参考图/编译过期”；保留并复用到导出下载 |
| 画风锁 / 人物圣经锁 | `server/core/style_lock.py`、`scripts/story_bible.py` | 内容锁，不是流程大闸；`/api/style/set` 仍是唯一落笔 |
| CLI 判据套件 | `verify_all.py`、`check_delivery.py`、`delivery_report.py` | 判据真源；别把“形态旧”误判成“规则该删” |

## 五、验收命令（清理后应全绿）

```powershell
# 1. 旧门关键字应 0 命中（除 CHANGELOG/本清单/archive）
rg -n "asset_list_gate|scene_plan_hash|scene_confirm|acknowledge_unregistered|asset_coverage|can_complete|pending_assets|seam_strategy" server scripts frontend/src tests

# 2. 旧流水线自检应通过
.\scripts\python.ps1 scripts\pipeline_spec.py --self-test

# 3. 交付门测试应只剩与当前形态一致的用例
.\scripts\python.ps1 -m pytest tests\test_delivery_report.py -q

# 4. Web 出分镜入口只应剩剧本门
rg -n "_require_script_ready|asset_list_gate|check_episode_assets" server\routers\storyboard.py
```

## 六、建议执行顺序

1. **P0-1/2/3**：先去掉前端三个“后端已不存在”的硬门/弹窗（资产提示词、补全、分场+未登记），用户路径立刻不再出现“点了没反应/404/莫名被拦”。
2. **P0-4/5**：确认 token 与交付预检二选一，避免“假安全”和红灯测试。
3. **P1-6/7/8**：删六阶段锁稿、六把锁、旧八阶段注册表；这三块是 skill 时代流水线的骨架，删掉后 Web/CLI 边界才清楚。
4. **P1-9~13**：删 API/类型/字段残壳；`pipeline_spec --self-test` 转绿。
5. **P2-14/15**：等 v5 的 `chapter.locked` / `look.status` 定稿后一次改，别先单独修“整章锁”，否则会做出第二套锁语义。

## 七、本次执行结果（2026-11-25）

已完成并在本机验证：

| 项 | 状态 | 实际改动 |
|---|---|---|
| P0-1 资产提示词硬门 | ✅ | `AssetGalleryPanel.tsx` 的“下一步：规划分镜”只按 `canRun` 禁用；`promptsReady` 仅保留在批量出图/报价按钮，不再卡分镜创作 |
| P0-2 TODO 槽补全 | ✅（前端） | 删除 `actions.completeStoryboard`、`novelFlow` 的 `canCompleteStoryboard/storyboardCompletionOf/Notices/STORYBOARD_COMPLETION_CONFIRMATION`、`ChapterTablePanel` 补全按钮与 props、`NovelFlowPage` 的补全 state/确认弹窗/`runCompleteStoryboard`、`streaming.StoryboardCompletionResponse`；后端 `preflight_prompts` 的 `can_complete=False` 字段仍在，留待契约版本统一收窄 |
| P0-3 分场确认 + 未登记门 | ✅ | 删除 `SceneConfirmDialog.tsx`、`sceneConfirm.test.tsx`、`NovelFlowPage` 的 `sceneGateReportOf/sceneConfirm/sceneHashRef/confirmSceneGate`、`unregisteredIssuesOf/ackUnregisteredRef/asset_coverage` 分支、`actions` 的 `acknowledge_unregistered/scene_plan_hash` 参数、`streaming.SceneGateReport` |
| P1-6 六阶段锁稿门 | ✅ | 删除 `script_pipeline` 的 `STATE_FILE/set_stage_status/gate/mark_stale/upstream_ready/lock_gate_report` 与 `LOCK_GATES`；保留 `NOT_STARTED/AWAITING_CONFIRMATION/LOCKED` 常量、三本账与契约判据；自检 18 条通过 |
| P1-7 六把锁 | ✅（seam） | 删除 `work_locks` 的 `seam` 锁，改为画风五锁；`drama_core.preflight` 与 `pipeline_spec` 文案同步；`work_locks --self-test` 通过 |
| P1-8 八阶段注册表 | ✅（死引用） | 删除 `scaffold/apply/package` 三个阶段与 `drama.py` 命令、对应 `RUN_ENDPOINTS`；`STAGE_ORDER` 收为 `init→preflight→write→check→record`；`pipeline_spec --self-test` 通过 |
| P1-12 前端死状态 | 🟡 部分 | 已删 `NovelFlowPage` 的 hub `asset_locked` 恢复循环、`seam` 状态/prop/载荷与 `ChapterTablePanel` seam props；`pending_assets/assetsPendingCount/assetLocked` 仍保留（资产清单 UI 仍在用 `assetLocked`，需与 P2-14 一起收口） |
| P0-4 付费 token | ⏳ | 未动；仍是“签发不校验”的假门 |
| P0-5 交付预检形态 | ⏳ | 未动；`test_delivery_report.py` 仍 3 条红 |
| P1-9/10/11/13 | ⏳ | `/api/script/pipeline`、`/api/pipeline/runs`、旧编译锁、旧引擎字段未动 |
| P2-14/15/16/17 | ⏳ | 资产清单锁语义、双套锁、文档、CLI 套件去留未动 |

验证结果：

- `pnpm exec tsc -p tsconfig.app.json --noEmit`：通过。
- `vitest run` 指定三套：P0 改动的 3 条用例通过；`chapterTablePanel.test.tsx` 全绿；`novelFlow.test.ts` 仍有 9 条与本次清理无关的既有红项（技能标签、初始状态、replan `splitPayload` 等），未改产品逻辑去迁就测试。
- `pytest tests/test_storyboard_gates_v2.py tests/test_storyboard_router_v2.py tests/test_storyboard_compiler.py tests/test_script_state.py tests/test_openapi_contract.py -q`：**110 passed**。
- `pipeline_spec.py --self-test`、`work_locks.py --self-test`、`script_pipeline.py --self-test`：全部通过。

未做/需产品拍板的红线：

1. 导出 ZIP 是否恢复服务端硬门（`docs/unified` 与 `test_web_export_gates` 结论相反）。
2. 付费 `confirm_token` 是接线还是删承诺。
3. 资产清单锁是改成 `chapter.locked` 还是整体删除；不要在 P2 之前单独改参数名。
4. `model/ch-N.lock.json` 旧编译锁与 CLI `check_delivery` 的去留。

## 八、二次复查（2026-11-25 晚，历史快照）

项目已把 `scripts/` 的确定性引擎迁到 `studio_core/`，本节按迁移后的真实路径复核；下方“仍值得清”六项已在第九节全部关闭。

### 本轮又修掉的

| 问题 | 位置 | 修法 | 验证 |
|---|---|---|---|
| 未命中的 `/api/*` 被 SPA 兜底成 HTML 200，旧路由是否删除无法验证 | `server/app.py` `SPAStaticFiles.get_response` | `api/*` 直接返回 404 JSON（Windows 路径分隔符先归一） | `test_legacy_plan_routes_are_gone` 通过 |
| 剪映导出实际 500：调用方传 `episode_num`，引擎签名是 `chapter_num` | `server/routers/export.py` 两处调用 | 统一改 `chapter_num` | `test_web_export_gates` 由红转绿 |
| `ledger.py` 三个子命令重复注册 `--chapter`，argparse 启动即崩 | `studio_core/ledger.py` `next/fill/record` | 删重复选项 | `test_legacy_chapter_count_removed` + `ledger --help` 通过 |
| `chapter_quota` 仍按旧字典取 `chars_for_seconds(...)["source_chars"]`，实际返回 int | `studio_core/chapter_quota.py:67` | 改为直接取 int；同步测试期望 | `test_chapter_quota.py` + `test_chapter_duration_gates.py` **48 passed** |
| 分镜卡仍保留不会出现的 `pending_assets` 档与 `assetsPendingCount` 假计数 | `frontend/src/lib/novelFlow.ts` | 删类型成员、计数函数与对应测试 | tsc 通过 |
| `script_pipeline` 仍保留 `script_pipeline_state.json` 六阶段状态机、`blank/load/save/reconcile` 与 `--project` 打印 | `studio_core/script_pipeline.py` | 删状态机，只留章节卡契约、三本账、`NOT_STARTED/AWAITING_CONFIRMATION/LOCKED` 常量 | 自检 18 条通过 |
| `StoryboardView.artifacts.lock` 恒 `exists:false`，前端无消费 | `server/routers/storyboard.py`、`frontend/src/api/streaming.ts` | 删字段与类型 | storyboard 测试通过 |

### 仍值得清，但需要按优先级/决策处理

1. **付费确认仍是假门（最高优先）**：`studio_core/confirm_gate.py` 的 `consume()` 除自测外零调用；`/api/paid/preview` 仍然签发 `confirm_token`，但 `assets.py` 的 `GenerateAssetImageRequest` 没有 token 字段。要么把 `consume` 接进所有付费执行端点，要么删掉预览里的 token 与“未确认绝不生成”承诺。
2. **导出交付门只剩半套**：`dramas.py` 仍给新项目写 `gates.export=block`，`delivery_report.py` 也读这个配置，但 `server/routers/export.py` 没有任何读者；`tests/test_delivery_report.py` 3 条仍在断言已删除的 `/api/delivery/preflight`、`_delivery_gate`、导出 409。先定“恢复服务端 409”还是“删配置+删这 3 条测试”，不要继续半套。
3. **死 API 面**：`/api/script/pipeline`（`server/routers/script.py:444-460` 三字符串桩）与 `/api/pipeline/runs`（`server/routers/system.py:86-88` 恒空）已无组件调用；前端 `getScriptPipeline/postScriptPipeline` 与 `ScriptPipeline*` 类型是死代码。删除时同步跑 `pnpm run api:generate`，避免 OpenAPI 生成物残留。
4. **旧引擎兼容字段**：`StoryboardView` / `preflight-prompts` 的 `can_complete/can_refresh/can_rebuild_model/next_action` 仍恒 `False`/固定值，前端只剩 `promptStateLabel` 读 `can_refresh/can_rebuild_model`；这是下一轮契约收窄项，不应和门禁逻辑混在一起改。
5. **资产清单整章锁**：`assets.py` 的 `LockAssetRequest` 仍只有 `chapter`，前端传 `ep`，无 `code` 时会锁全项目；`mark_referenced/unmark_referenced` 仍零生产调用。按 v5 §12.8/§13.2 改成 `chapter.locked`/`look.status` 或整体删除，别只改参数名。
6. **测试基线漂移**：当前全量后端 **811 passed / 56 failed / 1 skipped**。56 条集中在 `test_segment_contract`（27，测试 helper 仍按旧 `split()` 形状取 `dialogue_sources`）、`test_compile_manifest`（7）、`test_check_seedance`（6）、`test_adaptation_audit`（4）、`test_chapter_plan`（3）、`test_delivery_report`（3）等；这是 `studio_core` 迁移后的测试夹具/契约同步债，建议单独开一轮，不要为了转绿改产品逻辑。
7. **文档残留**：`docs/production-rules.md:53-57` 仍写“导出与进分镜两个硬阻断点”；`docs/test-baseline.md:84-90` 仍列 `GateDeliveryPanel.tsx`、`/api/delivery/preflight`、`test_delivery_fix.py`（实际均不存在）；`docs/PROJECT_GOALS.md:95` 仍把导出 409 当现状。

## 九、最终收口（2026-11-25）

第八节六项与审计清单剩余项均已关闭：

1. **付费确认门已接线**：`GenerateAssetImageRequest` 新增 `view/confirm_token`；`/api/assets/generate-image` 在调用 Provider 前执行 `confirm_gate.consume(token, "asset-image", {"code","view"}, target_dir)`，缺失或载荷不符返回 **402**。新增 `tests/test_paid_confirm_gate.py`。
2. **导出半套门已删除**：新项目配置只写 `gates.script=block`；`delivery_report.py` 删除 `enforcement()` 与 `export` 字段；导出下载不再 409，交付报告只做离线诊断。`test_delivery_report.py` 重写为纯报告测试。
3. **死 API 已删除**：`GET/POST /api/script/pipeline`、`GET /api/pipeline/runs` 及 `ScriptPipelineRequest`/`PipelineRunsResponse` 已移除；前端 `ScriptPipeline*` 一整簇类型与客户端方法同步删除；OpenAPI 生成物已重生成（107 paths，`api:check` 通过）。
4. **旧契约字段收窄**：`StoryboardView`/`preflight-prompts` 的 `can_complete/can_refresh/can_rebuild_model/next_action` 已删；`ProjectWorkspaceStatus`/`ChapterStage` 的 `chapter_plan_*` 死枚举已删；`PlanModeDialog` 组件文件已从 `SplitModeDialog.tsx` 正名。
5. **资产锁改为章级引用锚点**：`LockAssetRequest` 只收 `chapter`；`lock/unlock` 走 `mark_referenced/unmark_referenced`；`GET /api/assets/list` 的 `locked` 按 `referenced_chapters` 判定，不再锁全项目。前端发送 `chapter`。
6. **测试债清零**：恢复 `check_seedance` 第 7 项格式/画风检查、补齐 `segment_contract` 源跨度与合法分段、恢复 `adaptation_audit.used_chars`、修 `scaffold_model` 的 `_context` 源秒数、重建 5 段 golden、修测试夹具的 CRLF/旧术语/旧入口锚点。最终：后端 **866 passed / 1 skipped**，前端 **593 passed / 27 files**，`tsc` 通过，规则 catalog `sha256:be5a674a4eef`。
7. **文档同步**：`production-rules`、`test-baseline`、`PROJECT_GOALS` 已改为当前形态；本文件第二~八节仅作历史审计。
