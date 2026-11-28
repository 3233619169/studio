import { describe, expect, it } from "vitest"

import {
  mappedSceneNos,
  sceneSpanOf,
  scenesForParagraph,
  splitNovelParagraphs,
  stripChapterHeading,
} from "@/lib/scriptSourceMap"

/**
 * 段落口径用例与后端 tests/test_script_source_map.py 同一组（互为镜像契约）：
 * 去章头、空白行分段、段内换行/全角缩进保留、para 索引对齐。
 */
const SOURCE_TEXT = [
  "第1章 他是个疯子",
  "",
  "　　玄天宗，杂役峰，紫竹林。",
  "",
  "　　天刚破晓，清晨朦胧的雾气笼罩着连绵山川。",
  "",
  "　　“一个月！”",
  "",
  "　　“只剩一个月！”",
  "",
  "　　若一月内不能突破炼气四重，就会被逐出宗门。",
  "",
  "　　到那时，我今生今世都难替村长和大家报仇！",
  "",
].join("\n")

describe("stripChapterHeading", () => {
  it("剥掉「第 N 章」标题行", () => {
    expect(stripChapterHeading(SOURCE_TEXT).startsWith("　　玄天宗")).toBe(true)
  })

  it("无章头正文原样返回", () => {
    expect(stripChapterHeading("　　直接正文。")).toBe("　　直接正文。")
  })
})

describe("splitNovelParagraphs", () => {
  it("按空白行分段且索引与后端一致（6 段）", () => {
    const paras = splitNovelParagraphs(SOURCE_TEXT)
    expect(paras).toHaveLength(6)
    expect(paras[0]).toBe("　　玄天宗，杂役峰，紫竹林。")
    expect(paras[2]).toBe("　　“一个月！”")
  })

  it("空文本/纯空白返回空数组", () => {
    expect(splitNovelParagraphs("")).toEqual([])
    expect(splitNovelParagraphs("　　\n\n\n")).toEqual([])
  })
})

describe("sceneSpanOf / scenesForParagraph / mappedSceneNos", () => {
  const map = {
    ok: true,
    ep: 1,
    chapter: 1,
    schema_version: 1,
    has_source: true,
    has_script: true,
    paragraphs_count: 6,
    manifest_found: true,
    manifest_filled: true,
    scenes: [
      {
        scene_no: 1,
        scene_name: "紫竹林 · 晨 · 外",
        mapped: true,
        para_start: 2,
        para_end: 3,
        anchors: [{ para: 2, para_end: 3, kind: "fidelity_dialogue", quote: "一个月！", speaker: "叶飞" }],
      },
      {
        scene_no: 2,
        scene_name: "地窖 · 夜 · 内",
        mapped: false,
        para_start: null,
        para_end: null,
        anchors: [],
      },
    ],
    mapped_scenes: 1,
    total_scenes: 2,
    stats: {},
    message: "",
  }

  it("mapped 场景返回区间，未映射返回 null", () => {
    expect(sceneSpanOf(map, 1)).toEqual({ start: 2, end: 3 })
    expect(sceneSpanOf(map, 2)).toBeNull()
    expect(sceneSpanOf(null, 1)).toBeNull()
  })

  it("反向索引：段落落在场景区间内即被引用", () => {
    expect(scenesForParagraph(map, 2)).toEqual([1])
    expect(scenesForParagraph(map, 3)).toEqual([1])
    expect(scenesForParagraph(map, 0)).toEqual([])
    expect(scenesForParagraph(null, 2)).toEqual([])
  })

  it("已映射场景号集合", () => {
    expect(mappedSceneNos(map)).toEqual(new Set([1]))
    expect(mappedSceneNos(null).size).toBe(0)
  })
})
