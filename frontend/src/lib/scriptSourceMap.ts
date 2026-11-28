/**
 * 剧本场景 ↔ 原文段落映射（前端镜像工具）。
 *
 * 段落口径与 `studio_core/script_source_map.py` 的 `split_paragraphs` 互为镜像：
 * 去掉「第 N 章」标题行后按空白行分段；段内换行与全角缩进原样保留（对照栏
 * whitespace-pre-wrap 原样渲染）。索引即后端 `anchors[].para` /
 * `para_start` / `para_end`（0 起始）。两端各有一份单测锁同一组用例：
 * `tests/test_script_source_map.py` / `src/__tests__/scriptSourceMap.test.ts`。
 *
 * 锚点语义（后端 build_source_map 的产物）：只收逐字核验过的证据——
 * 保真清单 quote 与剧本台词行逐字命中；转述场景 `mapped=false`，不猜。
 */

export interface ScriptSourceMapAnchor {
  para: number
  para_end: number
  kind: string
  quote: string
  speaker: string
}

export interface ScriptSourceMapScene {
  scene_no: number
  scene_name: string
  mapped: boolean
  para_start: number | null
  para_end: number | null
  anchors: ScriptSourceMapAnchor[]
}

export interface ScriptSourceMap {
  ok: boolean
  ep: number
  chapter: number
  schema_version: number
  has_source: boolean
  has_script: boolean
  paragraphs_count: number
  manifest_found: boolean
  manifest_filled: boolean
  scenes: ScriptSourceMapScene[]
  mapped_scenes: number
  total_scenes: number
  stats: Record<string, number>
  message: string
}

/** 剥掉章节正文首行「第 N 章 …」标题（与后端 strip_chapter_heading 镜像） */
export function stripChapterHeading(text: string): string {
  return (text ?? "").replace(/^\s*第\s*\d+\s*章[^\n]*\n+/, "")
}

/**
 * 章节正文 → 段落列表：空白行分段，段内换行与全角缩进原样保留。
 * 返回的索引必须与后端映射的 para 序号严格一致。
 */
export function splitNovelParagraphs(text: string): string[] {
  const body = stripChapterHeading(text).replace(/^[\n\r]+|[\n\r]+$/g, "")
  if (!body.trim()) return []
  return body
    .split(/\n[ \t\r\f\v\u3000]*\n+/)
    .map((p) => p.replace(/^[\n\r]+|[\n\r]+$/g, ""))
    .filter((p) => p.trim() !== "")
}

/** 场景的原文段落区间；未映射场景返回 null */
export function sceneSpanOf(
  map: ScriptSourceMap | null | undefined,
  sceneNo: number,
): { start: number; end: number } | null {
  const scene = map?.scenes.find((s) => s.scene_no === sceneNo)
  if (!scene?.mapped || scene.para_start === null || scene.para_end === null) return null
  return { start: scene.para_start, end: scene.para_end }
}

/** 反向索引：这段原文被哪些场景引用（覆盖该段落区间的全部场景号，升序） */
export function scenesForParagraph(
  map: ScriptSourceMap | null | undefined,
  para: number,
): number[] {
  if (!map) return []
  const hits: number[] = []
  for (const scene of map.scenes) {
    if (
      scene.mapped &&
      scene.para_start !== null &&
      scene.para_end !== null &&
      scene.para_start <= para &&
      para <= scene.para_end
    ) {
      hits.push(scene.scene_no)
    }
  }
  return hits
}

/** 已映射场景号集合（供场次锚点/场景块打标） */
export function mappedSceneNos(map: ScriptSourceMap | null | undefined): Set<number> {
  return new Set((map?.scenes ?? []).filter((s) => s.mapped).map((s) => s.scene_no))
}
