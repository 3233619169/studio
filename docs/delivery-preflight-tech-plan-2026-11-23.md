# 交付预检重构技术方案 v2（已合并，勿单独执行）

> **历史方案（CLI 已删除）**：本文的 CLI/`studio report` 入口设计未保留；当前只保留 Web 交付页与 `/api/delivery/preflight`，见 `docs/single-chain-migration-report-2026-11-25.md`。

> **已被取代：2026-11-23。** 本方案的 R1–R6 / N1–N3 已与
> `references-studio-integration-plan-2026-11-23.md` 的 L1–L7 合并为
> [`unified-execution-plan-2026-11-23.md`](./unified-execution-plan-2026-11-23.md)。
> 执行、排期、验收一律以合并方案为准；本文件保留作设计依据与逐条对照。

- 日期：2026-11-23
- 适用范围：novel-to-short-drama v1（交付物 = 剪映草稿 ZIP）
- 关系：本方案取代 `docs/delivery-gate-necessity-2026-11-23.md` 第 5 节的产品级建议，落到代码级改造
- 结论：**不需要新框架、新依赖、LLM 或数据库；约 80% 是重构与逻辑重定义，20% 是三个新能力。**

## 0. 直接回答

### 要不要引入新技术？

不需要。现有依赖足够：

| 需要的能力 | 现有基础 | 是否新增依赖 |
|---|---|---|
| 规则分级/聚合 | `drama_core.diag` 已有 `gate/level/code/message/hint/location` | 否 |
| 内容哈希与豁免过期 | Python `hashlib` | 否 |
| 草稿规格检查 | `draft_content.json` + `export_jianying.py` 已产出 | 否 |
| 成片媒体检查 | `export_cutlist.py` 已在用 `ffprobe`，可复用 | 否（可选，P3） |
| 交付清单 | `media_provenance.py` / `deliver_versions.py` 已有哈希与版本记录 | 否 |
| 自动修复 | 已有编译/资产登记函数 | 否 |
| UI | 现有 React + `GateDeliveryPanel` | 否 |

真正的新东西只有三个模块：`rule_registry`（规则元数据）、`check_delivery_spec`（规格检查）、`delivery_fix`（修复动作）。都不是框架级改造。

### 要不要重定义功能逻辑？

要，六条。下面每一条都给“现状 → 新逻辑 → 为什么”。

## 1. 现状盘点（先承认问题有多大）

在 `projects/2` 上跑 `drama_core.collect_diagnostics(..., ep=1)`，结果是：

- **130 条诊断：12 FAIL / 118 WARN / 0 WAIVED。**
- **42 条消息同时出现在 `consistency` 和 `delivery` 两道门里**，占全部诊断的 32%。

这 42 条重复来自 `check_asset_spec()`：`consistency_diagnostics()` 调一次，`check_delivery.check_project()` 又调一次。用户看到两道门报同一件事，自然觉得“门禁又吵又重复”。

其他事实：

- `check_delivery.py` 约 2,095 行，是 scripts 里最大的单文件之一。
- 8 道门（`GATE_ORDER`）是 `preflight → script → fidelity → consistency → assets → h3 → content → delivery`，但第 8 道不是独立层，而是“公共规则库 + 全项目对账”。
- `/api/gates` 只读，返回 5 档：`FAIL / WARN / INFO / WAIVED / SKIPPED`。
- **`/api/export/jianying/download` 不跑门禁。** 阻断只发生在 `GateDeliveryPanel` 的按钮 `disabled` 上；直接调 API 可以带走草稿。这是当前最大的逻辑漏洞：门禁是 UI 装饰，不是服务端约束。
- 豁免按“规则码 + 集号”匹配，**不绑定内容哈希**；内容改了，旧豁免仍然生效。
- 导出物是剪映草稿 ZIP，不是 MP4；`export_jianying.py` 的 `has_audio: False`。因此**码率、响度、黑帧这类媒体指标现在无法检查**，只能查草稿画布/时长/字幕/文本轨。

## 2. 六条逻辑重定义

### R1 阻断权：从“第八道门整体 FAIL”改为“规则级 severity + blocker 白名单”

现状：`blocking = FAIL 数 > 0`。118 条 WARN 不阻断，但 12 条 FAIL 里有些是“结构不合规”，也会阻断。

新逻辑：

- 每条规则在注册表里声明 `severity: blocker | advisory | info`。
- 只有 `blocker` 参与 `blocking`；`advisory` 仍是 FAIL 颜色但不阻断；`info` 折叠。
- blocker 白名单先固定 7 条：

  1. 缺集/缺剧本
  2. 缺 `prompts/ep-NNN.md` 或缺 `[Shot 1]`
  3. 台词零丢失对不上
  4. 编译锁不匹配（产物不是当前源）
  5. 分镜引用了接线单没登记的图号
  6. 画风锁缺失/待定
  7. 平台硬规格不达标（P2 上线后生效）

  新增 blocker 必须改注册表 + 过测试，不能在消息里临时判。

为什么：用户需要的是“哪些必须修才能交付”，不是“所有不合格都拦住”。

### R2 归属：从“8 个阶段”改为“按交付物命名空间”，8 阶段保留为兼容视图

现状：规则按“谁先跑”分布在 8 道门里，同一规则可能被两个门调用。

新逻辑：

- 规则按**交付物**分命名空间：`script.* / asset.* / prompt.* / dialogue.* / style.* / platform.*`。
- 每条诊断仍保留 `gate` 字段（它是“由哪道门发现”的来源），新增 `namespace` 字段（它是“属于哪个交付物”）。
- UI 按 `namespace` 分组；`/api/gates` 的 `coverage` 与 8 道门不变，避免破坏现有调用方。

为什么：用户是按“剧本/资产/分镜/提示词”修的，不是按“第 4 道门/第 8 道门”修的。

### R3 豁免：从“码 + 集”改为“码 + 集 + 内容哈希”，内容变即过期

现状：`ledger.json.overrides` 里只记 `code/episode/reason`，豁免永久有效。

新逻辑：

- 每条规则声明 `depends_on`（如 `scripts/*.md`、`assets/*.md`、`prompts/ep-NNN.md`、`03-画风锁.md`、`04-素材接线单.md`）。
- 豁免写入时记录 `scope_hash = sha256(规则依赖的文件集合)`。
- `apply_waivers` 先比哈希：相同 → `WAIVED`；不同 → 恢复原级别，消息追加“〔豁免已过期：内容已改，请重新确认〕”。
- 旧豁免没有 `scope_hash` 的，标记 `legacy: true`，仍生效但 UI 提示“建议重新确认”，不做一次性全部失效。

为什么：否则“改完剧本忘了撤豁免”，门禁会假装通过——这是比误报更危险的失败模式。

### R4 时机：从“手动点检查”改为“编译后自动 + 导出前强制”

现状：`GateDeliveryPanel` 要点“检查门禁”，查完才能下载。

新逻辑：

- 编译/保存成功后，后台跑一次轻量 `preflight`（只读、无 LLM），结果缓存在内存，键为 `(project, ep, source_hash)`。
- 导出时强制跑一次全量 `preflight`（不复用旧缓存），通过才允许打包。
- 前端打开页面即可看到状态，不需要先点一次。

为什么：检查应该像 IDE 的 Problems 面板，不是像安检。

### R5 检查与修复分离：checker 只读，repair 显式、可预览、可审计

现状：`/api/gates` 只读是对的；但“自动修”如果塞进 checker，会破坏只读契约。

新逻辑：

- `scripts/delivery_fix.py` 只做三件事：`recompile_episode`、`register_ref`、`sync_asset_card`。
- 每个动作支持 `--dry-run`，返回“将改哪些文件、改什么”；真正写入需要二次确认。
- 修复动作写 `run-log.jsonl`（谁触发、改了哪些文件、前后哈希）。

为什么：自动修复不能黑箱；尤其是重编译会覆盖手改的 prompt，必须让用户看到。

### R6 导出：从“UI 禁用按钮”改为“服务端 409 + 报告”

现状：`download_jianying_draft` 直接打包，不做门禁判断。

新逻辑：

- `POST /api/export/jianying/download` 先跑 `preflight`；有 blocker → `409`，body 是 `DeliveryReport`（不是 ZIP）。
- 有 advisory 不阻断，响应头带 `X-Delivery-Report: <report_id>`。
- `/api/export/jianying`（只写入 `deliver/` 不下载）同样跑，避免绕过。
- 不提供 `force=true`；要越门，走豁免（带理由、带哈希）。

为什么：门禁如果只在前端，等于没有。

## 3. 三个新能力

### N1 规格检查：先做“草稿级”，媒体级等 P6

P2 新增 `scripts/check_delivery_spec.py`，读 `studio_config.delivery` + `deliver/ep-NNN_jianying/`：

- 画布比例/分辨率是否等于项目 `format`；
- 总时长（EDL 求和）是否超过 `episode_max_sec`；
- SRT 是否存在、句数是否与台词数对得上；
- 文本轨是否有 AI 生成提示标识；
- 片头是否有剧名/集号占位（许可证号可留空）。

**不查**码率/响度/黑帧，因为草稿里没有成片媒体。等 P6 出 MP4 后，再用 `ffprobe` 加成片媒体 QC；`export_cutlist.py` 已有 `ffprobe` 调用，不需要新依赖。

配置示例（`studio_config.json`）：

```json
{
  "delivery": {
    "profile": "jianying_draft",
    "target_platform": "douyin",
    "episode_max_sec": 180,
    "episode_target_sec": 90,
    "subtitle_mode": "srt",
    "require_ai_label": true,
    "require_title_card": true,
    "min_resolution": "720p"
  }
}
```

默认值按抖音真人短剧 3 分钟上限设；AI 短剧类目不同则改配置，不硬编码。

### N2 交付清单：`manifest.json`，复用已有 provenance

P2 在 `deliver/ep-NNN_jianying/manifest.json` 写：

```json
{
  "schema_version": 1,
  "project": "2",
  "episode": 1,
  "created_at": "2026-11-23T13:30:00+08:00",
  "source_hash": "sha256:...",
  "delivery_profile": "jianying_draft",
  "artifacts": [
    {"path": "prompts/ep-001.md", "sha256": "...", "role": "prompt"},
    {"path": "04-素材接线单.md", "sha256": "...", "role": "wiring"},
    {"path": "draft_content.json", "sha256": "...", "role": "draft"}
  ],
  "gates": [
    {"id": "contract.prompt.compile_lock", "severity": "blocker", "status": "pass"},
    {"id": "asset.prompt.style_elements", "severity": "advisory", "status": "waived", "reason": "..."}
  ],
  "tool_version": "..."
}
```

复用 `media_provenance.py` / `deliver_versions.py` 的哈希与版本记录；manifest 进 ZIP，同时 `GET /api/delivery/manifest` 可读。DB 仍然不存内容。

### N3 修复动作注册表

P1 新增 `scripts/delivery_fix.py`，动作与规则绑定：

| 动作 | 解决的问题 | 写入 |
|---|---|---|
| `recompile_episode` | 编译锁过期 | 重跑 `drama.py apply` 覆盖 `prompts/ep-NNN.md` |
| `register_ref` | 图号未进 `ref_manifest` | 登记参考图，不生成新图 |
| `sync_asset_card` | 角色卡缺失/同名多卡 | 补骨架或合并，保留原文 |

每个动作必须 `--dry-run` 输出 diff；执行后重跑 `preflight`，确认规则消失。

## 4. 接口与数据模型

### 4.1 新接口：`GET /api/delivery/preflight`

返回一个报告，不再让前端自己拼 8 道门：

```json
{
  "ok": true,
  "project": "2",
  "ep": 1,
  "status": "needs_fix",
  "counts": {"blocker": 2, "advisory": 40, "info": 3, "waived": 0, "expired": 0},
  "source_hash": "sha256:...",
  "generated_at": "2026-11-23T13:30:00+08:00",
  "groups": [
    {
      "namespace": "asset",
      "label": "资产",
      "items": [
        {
          "id": "asset.prompt.style_elements",
          "severity": "advisory",
          "message": "人物提示词.md·叶飞：缺「深景深」",
          "hint": "补画风句要素",
          "fix_action": "sync_asset_card",
          "location": {"file": "assets/人物提示词.md", "line": 12}
        }
      ]
    }
  ],
  "manifest_path": null
}
```

`status`：`ready` / `needs_fix` / `blocked` / `skipped`（有门未执行）。

### 4.2 新接口：`POST /api/delivery/repair`

```json
{"ep": 1, "actions": ["recompile_episode"], "dry_run": true}
```

返回 `preview`（文件、前后哈希、diff 摘要）；`dry_run=false` 才写入。写入后自动重跑 preflight。

### 4.3 导出接口行为

`POST /api/export/jianying/download`：

- blocker > 0 → `409` + JSON 报告；不生成 ZIP。
- blocker = 0 → 生成 ZIP；ZIP 内含 `manifest.json`；响应头 `X-Delivery-Report`。
- advisory 不阻断；但响应体/头部带 advisory 计数。

`/api/gates` 保持原 shape，只加字段（`namespace`、`severity`、`fix_action`、`waivable`、`expired`），不删字段。

### 4.4 豁免记录

```json
{
  "code": "delivery.lock",
  "episode": 1,
  "reason": "本集手改过一镜，重编译会覆盖",
  "scope_hash": "sha256:...",
  "created_at": "2026-11-23T13:00:00+08:00",
  "legacy": false
}
```

## 5. 代码改造地图

| 文件 | 改什么 | 风险 |
|---|---|---|
| `scripts/rule_registry.py`（新） | 规则元数据：id/severity/namespace/depends_on/fix_action | 低；纯表 |
| `scripts/delivery_report.py`（新） | 把 `collect_diagnostics` 聚合成 `DeliveryReport`，按 namespace 分组、按规则折叠 | 中；只读聚合 |
| `scripts/check_delivery.py` | 保留 CLI 入口；P1 把 `check_asset_spec` 抽到 `scripts/rules/asset_spec.py`，原函数转 re-export | 中；要保证 2,095 行行为不变 |
| `scripts/gate_waivers.py` | 加 `scope_hash`、`legacy`、过期判定 | 中；影响所有门 |
| `scripts/delivery_fix.py`（新） | 三个修复动作 + dry-run | 中；会写文件 |
| `scripts/check_delivery_spec.py`（新） | 草稿/平台规格检查 | 低；只读 |
| `server/routers/gates.py` | 加 `/api/delivery/preflight`，`/api/gates` 加字段 | 低 |
| `server/routers/export.py` | 导出前跑 preflight，409 | 中；破坏直接调用的脚本 |
| `server/schemas.py` | `DeliveryReport` / `DeliveryItem` / `RepairRequest` | 低 |
| 前端 `GateDeliveryPanel.tsx` | 改为 `DeliveryPreflightCard`，状态 chip + 分组 + 折叠 + 修复按钮 | 中；保持旧面板一版 |
| 测试 | 规则注册表、豁免过期、409、manifest、规格、UI | 新增约 25 条 |

不动的：`GATE_ORDER`、8 道门的 CLI、`export_jianying.py` 的出图逻辑、`media_provenance`。

## 6. 分期与验收

### P0（2–3 天）：让门禁“真的存在”，并且安静

- 导出接口服务端拦截（409 + 报告）；
- `GET /api/delivery/preflight` 聚合现有诊断（不改规则）；
- 7 条 blocker 白名单 + 其余 FAIL 降 advisory；
- 前端改名“交付预检”，状态 chip + WARN 折叠；
- 导出自动跑，不再要求先点“检查门禁”。

验收：

- 直接 `curl` 下载，blocker 存在时返回 409，不能带走 ZIP；
- UI 导出 1 次点击完成（无 blocker 时）；
- `projects/2` 的报告仍是 130 条（P1 才去重），但默认视图只展开 blocker，advisory 全部折叠；状态 chip 一眼可见“可交付/需修复 N 项”；
- 现有 774 后端 / 745 前端测试全绿。

### P1（4–6 天）：一个报告、一个真源

- 规则注册表 + namespace；
- `check_asset_spec` 归 `consistency`（namespace=`asset`），`delivery` 只做完整性/编译锁/图号对账，不再重复调用；42 条重复归零；
- 豁免哈希绑定 + 过期提示；
- 编译后自动 preflight + 内存缓存（`source_hash` 键）；
- `delivery_fix.py` 三个动作 + dry-run；
- `run-log.jsonl` 记录 preflight 耗时/计数/豁免。

验收：

- `project/2` 诊断总数从 130 降到约 88（去掉 42 条重复），同一规则不再跨门出现；
- 改剧本后旧豁免自动恢复为 FAIL/WARN，并提示重新确认；
- preflight < 2 秒（无 LLM、只读）；
- 修复动作 dry-run 不写盘，执行后可复检通过。

### P2（1–2 周）：从“齐全”到“可交付”

- `delivery_profile` + `check_delivery_spec.py`（草稿级）；
- `manifest.json` 进 ZIP + `GET /api/delivery/manifest`；
- 前端显示规格状态（画幅/时长/字幕/AI 标识）；
- 文档更新：`docs/production-rules.md`、`docs/PROJECT_GOALS.md` 的“门禁”表述改为“交付预检”。

验收：

- 画幅 16:9 但 profile 要求 9:16 → blocker；
- 单集超过 `episode_max_sec` → blocker；
- ZIP 内含 manifest，哈希与源文件一致；
- 导出的草稿能在剪映打开。

### P3（P6 之后）：媒体 QC

- `ffprobe` 查成片：分辨率、帧率、码率、音频轨、时长；
- 黑帧/静音/字幕缺失（可选用 ffmpeg 滤镜）；
- 只在有真实 MP4 时启用，不阻塞草稿导出。

## 7. 兼容与迁移

- **`GATE_ORDER` 不动**：8 道门仍是 CLI 与 `/api/gates` 的骨架，避免大面积回归。
- **`/api/gates` 不删字段**：只加 `namespace/severity/fix_action/waivable/expired`；`schema.d.ts` 重新生成。
- **旧豁免不批量失效**：`legacy: true`，UI 提示；提供 `ledger.py waive --refresh` 绑定哈希。
- **前端双轨一版**：`delivery_preflight_v2` feature flag；旧面板保留到新面板通过 Playwright。
- **导出 409 是行为变更**：文档写清楚；给自动化脚本一个 `dry_run` 预检接口，不要提供 `force`。
- **数据迁移**：无 DB 迁移；`studio_config.delivery` 缺省即默认；`manifest.json` 按需生成。

## 8. 风险与对策

| 风险 | 后果 | 对策 |
|---|---|---|
| 409 打破现有脚本 | 自动化下载失败 | 先上 `GET /api/delivery/preflight`，文档给迁移示例；409 body 带完整报告 |
| blocker 白名单拍脑袋 | 该拦的没拦 | 白名单只收“不可逆/不可自动修复”的 7 条；每月看误报/豁免率 |
| 规则搬家引入回归 | 诊断数突变 | 先做“聚合层”，P1 才搬 `check_asset_spec`；golden 快照对比 |
| 自动修复覆盖手改 | 内容丢失 | 只做 dry-run + 二次确认；重编译前备份到 `deliver/.versions` |
| 豁免过期太激进 | 老项目全红 | legacy 兼容；只对新增豁免生效 |
| 草稿规格误判 | 拦错 | profile 可配置；`jianying_draft` 默认只查画布/时长/字幕/文本轨 |

## 9. 明确不做

- 不引入 LLM 评审、向量库、LangGraph、Postgres；
- 不做多角色审批/签收/电子签；
- 不在 checker 里静默写文件；
- 不在草稿阶段查码率/响度；
- 不整体重写 `check_delivery.py`；
- 不为“显得专业”继续加规则。

## 10. 需要你拍板的 4 个点

1. **导出是否服务端硬阻断？** 建议：是。UI 禁用不算门禁。
2. **豁免是否随内容变化过期？** 建议：是；旧记录 legacy 兼容。
3. **修复动作是否允许写盘？** 建议：只允许 dry-run + 二次确认，不做静默自动修。
4. **P2 规格先做草稿级还是等 MP4？** 建议：先做草稿级（画幅/时长/字幕/AI 标识），媒体级等 P6。

拍板后我按 P0 直接改；P0 完成后再决定 P1 的范围。
