import * as React from "react"
import {
  AlertTriangle,
  Ban,
  Building2,
  Check,
  CheckCircle2,
  Clapperboard,
  Code2,
  Copy,
  Cpu,
  Database,
  Eye,
  FileEdit,
  FileText,
  History,
  Image as ImageIcon,
  Info,
  Layers,
  Lock,
  Palette,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Scale,
  Search,
  Shield,
  ShieldAlert,
  Sparkles,
  Sword,
  Tag,
  Terminal,
  Trash2,
  User,
  Video,
  Wand2,
  X,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ButtonGroup } from "@/components/ui/button-group"
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { PromptInspectorView } from "./PromptInspectorView"
import {
  ColorPaletteBar,
  InteractivePaletteEditor,
  TextWithColorChips,
} from "./ColorPaletteSwatch"
import type {
  DictionaryEntry,
  DictionaryItem,
  DramaInfo,
  PromptItem,
  PromptTestRunResponse,
  StyleCardItem,
  StyleDetailResponse,
  StyleRegistryData,
  StyleTestRunResponse,
} from "@/types"

export interface PromptStudioPageProps {
  activeDrama?: DramaInfo | null
  onBackToWorkflow?: () => void
}

type TabCategory =
  | "all"
  | "inspector"
  | "style"
  | "script"
  | "plan"
  | "moderation"
  | "assets"
  | "storyboard"
  | "review"
  | "dictionaries"

const SLOT_NAMES: Record<number, string> = {
  1: "艺术流派与渲染介质",
  2: "角色骨相与头身比",
  3: "光照光比与明暗模式",
  4: "核心色盘与高光配比",
  5: "镜头氛围与环境介质",
  6: "镜头焦段与景深设定",
  7: "材质表现与表面质感",
  8: "镜头动势与节奏规范",
  9: "特效形制与物理反馈",
  10: "资产锁定范围边界",
  11: "风格负向与严禁清单",
}

export const PromptStudioPage: React.FC<PromptStudioPageProps> = ({
  activeDrama,
  onBackToWorkflow,
}) => {
  // 数据源状态
  const [prompts, setPrompts] = React.useState<PromptItem[]>([])
  const [dictionaries, setDictionaries] = React.useState<DictionaryItem[]>([])
  const [loading, setLoading] = React.useState(true)
  const [searchQuery, setSearchQuery] = React.useState("")
  const [activeTab, setActiveTab] = React.useState<TabCategory>("all")

  // 当前选中项状态
  const [selectedType, setSelectedType] = React.useState<"prompt" | "dictionary" | "style">("prompt")
  const [selectedId, setSelectedId] = React.useState<string>("script_draft")

  // 画风卡中台状态
  const [stylesData, setStylesData] = React.useState<StyleRegistryData | null>(null)
  const [selectedGroupCode, setSelectedGroupCode] = React.useState<string>("P01")
  const [styleDetail, setStyleDetail] = React.useState<StyleDetailResponse["style"] | null>(null)
  const [editSlots, setEditSlots] = React.useState<Record<string, string>>({})
  const [editH3Opening, setEditH3Opening] = React.useState<string>("")
  const [editAssetCoreZh, setEditAssetCoreZh] = React.useState<string>("")
  const [styleActiveSubTab, setStyleActiveSubTab] = React.useState<"slots" | "rules" | "seedance">("slots")
  const [styleSaving, setStyleSaving] = React.useState(false)
  const [styleLocking, setStyleLocking] = React.useState(false)

  // 画风沙箱调试状态
  const [styleSandboxChar, setStyleSandboxChar] = React.useState("核心主角，身穿玄青色古朴长袍，目光如炬，腰悬玉佩")
  const [styleSandboxScene, setStyleSandboxScene] = React.useState("青云宗主峰山门·云雾翻涌·白昼")
  const [styleSandboxAction, setStyleSandboxAction] = React.useState("镜头缓推，右手按剑，风吹袍角微动")
  const [styleTestResult, setStyleTestResult] = React.useState<StyleTestRunResponse | null>(null)
  const [styleTestRunning, setStyleTestRunning] = React.useState(false)

  // 编辑区草稿状态
  const [editSystemPrompt, setEditSystemPrompt] = React.useState("")
  const [editUserTemplate, setEditUserTemplate] = React.useState("")
  const [showDiff, setShowDiff] = React.useState(false)
  const [saving, setSaving] = React.useState(false)

  // 词典编辑状态
  const [editDictItems, setEditDictItems] = React.useState<Array<DictionaryEntry | string>>([])
  const [dictJsonMode, setDictJsonMode] = React.useState(false)
  const [dictRawJson, setDictRawJson] = React.useState("")

  // 沙箱调试状态
  const [sandboxOpen, setSandboxOpen] = React.useState(true)
  const [sandboxVars, setSandboxVars] = React.useState<Record<string, string>>({})
  const [testRunning, setTestRunning] = React.useState(false)
  const [testResult, setTestResult] = React.useState<PromptTestRunResponse | null>(null)

  const activePath = activeDrama?.path || ""

  // 载入提示词与词典
  const loadData = React.useCallback(async () => {
    setLoading(true)
    try {
      const res = await api.getPrompts(activePath || undefined)
      if (res.ok) {
        setPrompts(res.prompts || [])
        setDictionaries(res.dictionaries || [])
        if (res.styles) {
          setStylesData(res.styles)
        } else {
          try {
            const sRes = await api.getStyles(activePath || undefined)
            if (sRes.ok) setStylesData(sRes.styles)
          } catch {
            // fallback
          }
        }
      } else {
        toast.error("载入指令库失败")
      }
    } catch (e: any) {
      toast.error(`获取指令配置异常: ${e?.message || e}`)
    } finally {
      setLoading(false)
    }
  }, [activePath])

  React.useEffect(() => {
    void loadData()
  }, [loadData])

  // 当前选中项
  const currentPrompt = React.useMemo(() => {
    return prompts.find((p) => p.id === selectedId) || prompts[0] || null
  }, [prompts, selectedId])

  const currentDict = React.useMemo(() => {
    return dictionaries.find((d) => d.id === selectedId) || dictionaries[0] || null
  }, [dictionaries, selectedId])

  const currentStyleCard = React.useMemo(() => {
    if (!stylesData?.cards?.length) return null
    // 画风全局唯一锁定为 3D 国漫半写实 (K01)
    const k01 = stylesData.cards.find((c) => c.code === "K01")
    return k01 || stylesData.cards[0] || null
  }, [stylesData])

  const currentCardGroups = React.useMemo(() => {
    if (!stylesData?.groups?.length || !currentStyleCard) return []
    return stylesData.groups.filter((g) => g.card === currentStyleCard.code)
  }, [stylesData, currentStyleCard])

  // 切换画风卡选中时更新详情
  React.useEffect(() => {
    if (selectedType === "style" && currentStyleCard) {
      let cancelled = false
      void api.getStyle(currentStyleCard.code, selectedGroupCode, activePath || undefined).then((res) => {
        if (cancelled) return
        if (res.ok && res.style) {
          setStyleDetail(res.style)
          setEditSlots(res.style.merged_slots || {})
          setEditH3Opening(res.style.h3_opening || "")
          setEditAssetCoreZh(res.style.asset_core_zh || "")
        }
      })
      return () => {
        cancelled = true
      }
    }
  }, [selectedType, currentStyleCard, selectedGroupCode, activePath])

  // 切换提示词选中时同步编辑草稿与沙箱变量预填
  React.useEffect(() => {
    if (selectedType === "prompt" && currentPrompt) {
      setEditSystemPrompt(currentPrompt.system_prompt)
      setEditUserTemplate(currentPrompt.user_template)
      setShowDiff(false)

      const defaults: Record<string, string> = {}
      if (currentPrompt.variables) {
        for (const v of currentPrompt.variables) {
          defaults[v.name] = v.example || ""
        }
      }
      if (currentPrompt.detected_variables) {
        for (const vName of currentPrompt.detected_variables) {
          if (!defaults[vName]) {
            defaults[vName] = vName === "ep" ? "1" : vName === "target_seconds" ? "90" : "测试文本内容..."
          }
        }
      }
      setSandboxVars(defaults)
      setTestResult(null)
    }
  }, [selectedType, currentPrompt])

  // 切换词典选中时同步草稿
  React.useEffect(() => {
    if (selectedType === "dictionary" && currentDict) {
      setEditDictItems(currentDict.items || [])
      setDictRawJson(JSON.stringify(currentDict.items || [], null, 2))
    }
  }, [selectedType, currentDict])

  // 提示词列表过滤
  const filteredPrompts = React.useMemo(() => {
    if (activeTab === "dictionaries" || activeTab === "style") return []
    return prompts.filter((p) => {
      const matchCat = activeTab === "all" || activeTab === "inspector" || p.category === activeTab
      const matchQuery =
        !searchQuery ||
        p.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
        p.id.toLowerCase().includes(searchQuery.toLowerCase()) ||
        p.description.toLowerCase().includes(searchQuery.toLowerCase())
      return matchCat && matchQuery
    })
  }, [prompts, activeTab, searchQuery])

  // 画风卡列表过滤（全系统只保留 3D 国漫半写实，清理其他所有画风）
  const filteredStyles = React.useMemo(() => {
    if (activeTab !== "all" && activeTab !== "style" && activeTab !== "inspector") return []
    if (!stylesData?.cards) return []
    return stylesData.cards
      .filter((c) => c.code === "K01")
      .filter((c) => {
        if (!searchQuery) return true
        const q = searchQuery.toLowerCase()
        return (
          c.code.toLowerCase().includes(q) ||
          c.name.toLowerCase().includes(q) ||
          c.base.toLowerCase().includes(q) ||
          c.prototype.toLowerCase().includes(q)
        )
      })
  }, [stylesData, activeTab, searchQuery])

  // 词典列表过滤
  const filteredDicts = React.useMemo(() => {
    if (
      activeTab !== "all" &&
      activeTab !== "dictionaries" &&
      activeTab !== "moderation" &&
      activeTab !== "storyboard"
    ) {
      return []
    }
    return dictionaries.filter((d) => {
      const matchCat =
        activeTab === "all" ||
        activeTab === "dictionaries" ||
        (activeTab === "moderation" && d.category === "moderation") ||
        (activeTab === "storyboard" && d.category === "storyboard")
      const matchQuery =
        !searchQuery ||
        d.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
        d.id.toLowerCase().includes(searchQuery.toLowerCase()) ||
        d.description.toLowerCase().includes(searchQuery.toLowerCase())
      return matchCat && matchQuery
    })
  }, [dictionaries, activeTab, searchQuery])

  // 保存提示词覆盖
  const handleSavePrompt = async () => {
    if (!currentPrompt) return
    setSaving(true)
    try {
      const res = await api.savePrompt(
        currentPrompt.id,
        editSystemPrompt,
        editUserTemplate,
        activePath || undefined
      )
      if (res.ok) {
        toast.success(`已保存「${currentPrompt.name}」剧目自定义覆盖`)
        await loadData()
      } else {
        toast.error("保存失败，请重试")
      }
    } catch (e: any) {
      toast.error(`保存失败: ${e?.message || e}`)
    } finally {
      setSaving(false)
    }
  }

  // 重置提示词为系统预设
  const handleResetPrompt = async () => {
    if (!currentPrompt) return
    if (!confirm(`确定要将「${currentPrompt.name}」恢复为系统官方预设默认值吗？`)) return
    try {
      const res = await api.resetPrompt(currentPrompt.id, activePath || undefined)
      if (res.ok) {
        toast.success(`已恢复「${currentPrompt.name}」为系统默认`)
        await loadData()
      }
    } catch (e: any) {
      toast.error(`重置失败: ${e?.message || e}`)
    }
  }

  // 保存词典覆盖
  const handleSaveDictionary = async () => {
    if (!currentDict) return
    setSaving(true)
    try {
      let finalItems = editDictItems
      if (dictJsonMode) {
        try {
          finalItems = JSON.parse(dictRawJson)
        } catch {
          toast.error("JSON 格式错误，请检查语法")
          setSaving(false)
          return
        }
      }
      const res = await api.saveDictionary(currentDict.id, finalItems, activePath || undefined)
      if (res.ok) {
        toast.success(`已保存「${currentDict.name}」自定义词条`)
        await loadData()
      } else {
        toast.error("保存失败，请重试")
      }
    } catch (e: any) {
      toast.error(`保存词典失败: ${e?.message || e}`)
    } finally {
      setSaving(false)
    }
  }

  // 重置词典
  const handleResetDictionary = async () => {
    if (!currentDict) return
    if (!confirm(`确定要将「${currentDict.name}」恢复为出厂标准词典吗？`)) return
    try {
      const res = await api.resetDictionary(currentDict.id, activePath || undefined)
      if (res.ok) {
        toast.success(`已恢复「${currentDict.name}」为系统默认`)
        await loadData()
      }
    } catch (e: any) {
      toast.error(`重置失败: ${e?.message || e}`)
    }
  }

  // 词典添加行
  const handleAddDictRow = () => {
    if (!currentDict) return
    if (currentDict.type === "mapping") {
      setEditDictItems([...editDictItems, { source: "新敏感词", target: "替换词", note: "自定义规则" }])
    } else {
      setEditDictItems([...editDictItems, "新词条"])
    }
  }

  // 词典删除行
  const handleDeleteDictRow = (index: number) => {
    const next = [...editDictItems]
    next.splice(index, 1)
    setEditDictItems(next)
  }

  // 词典修改 Mapping 项
  const handleUpdateDictMapping = (index: number, field: keyof DictionaryEntry, val: string) => {
    const next = [...editDictItems]
    const item = { ...((next[index] as DictionaryEntry) || { source: "", target: "", note: "" }) }
    item[field] = val
    next[index] = item
    setEditDictItems(next)
  }

  // 词典修改 Word List 项
  const handleUpdateDictWord = (index: number, val: string) => {
    const next = [...editDictItems]
    next[index] = val
    setEditDictItems(next)
  }

  // 复制文本到剪贴板
  const handleCopyText = (text: string, label: string) => {
    navigator.clipboard.writeText(text)
    toast.success(`已复制 ${label}`)
  }

  // 沙箱实时变量渲染计算
  const renderedUserPrompt = React.useMemo(() => {
    let text = editUserTemplate
    for (const [k, v] of Object.entries(sandboxVars)) {
      const re = new RegExp(`\\{\\{\\s*${k}\\s*\\}\\}`, "g")
      text = text.replace(re, v)
    }
    return text
  }, [editUserTemplate, sandboxVars])

  const renderedSysPrompt = React.useMemo(() => {
    let text = editSystemPrompt
    for (const [k, v] of Object.entries(sandboxVars)) {
      const re = new RegExp(`\\{\\{\\s*${k}\\s*\\}\\}`, "g")
      text = text.replace(re, v)
    }
    return text
  }, [editSystemPrompt, sandboxVars])

  const estimatedTokens = React.useMemo(() => {
    return Math.round((renderedSysPrompt.length + renderedUserPrompt.length) * 1.25)
  }, [renderedSysPrompt, renderedUserPrompt])

  // 执行沙箱试跑
  const handleRunSandboxTest = async () => {
    if (!currentPrompt) return
    setTestRunning(true)
    setTestResult(null)
    try {
      const res = await api.testRunPrompt({
        prompt_id: currentPrompt.id,
        system_prompt: editSystemPrompt,
        user_template: editUserTemplate,
        variables: sandboxVars,
        project_dir: activePath || undefined,
      })
      setTestResult(res)
      if (res.ok) {
        toast.success(`模型调试响应成功 (${res.duration_ms}ms)`)
      } else {
        toast.error(`模型返回失败: ${res.error || "未知异常"}`)
      }
    } catch (e: any) {
      toast.error(`沙箱执行异常: ${e?.message || e}`)
    } finally {
      setTestRunning(false)
    }
  }

  // 保存画风卡覆盖
  const handleSaveStyleOverride = async () => {
    if (!currentStyleCard || !activePath) {
      toast.error("必须在指定剧目模式下保存画风微调")
      return
    }
    setStyleSaving(true)
    try {
      const res = await api.saveStyle(currentStyleCard.code, {
        group_code: selectedGroupCode,
        slots: editSlots,
        h3_opening: editH3Opening,
        asset_core_zh: editAssetCoreZh,
        project_dir: activePath,
      })
      if (res.ok) {
        toast.success(`已保存「${currentStyleCard.name}」剧目微调`)
        await loadData()
      } else {
        toast.error("保存画风微调失败")
      }
    } catch (e: any) {
      toast.error(`保存画风失败: ${e?.message || e}`)
    } finally {
      setStyleSaving(false)
    }
  }

  // 重置画风卡
  const handleResetStyleOverride = async () => {
    if (!currentStyleCard) return
    if (!confirm(`确定要将「${currentStyleCard.name}」恢复为系统预设默认画风吗？`)) return
    try {
      const res = await api.resetStyle(currentStyleCard.code, selectedGroupCode, activePath || undefined)
      if (res.ok) {
        toast.success(`已恢复「${currentStyleCard.name}」为系统默认`)
        await loadData()
        if (res.style) {
          setStyleDetail(res.style)
          setEditSlots(res.style.merged_slots || {})
          setEditH3Opening(res.style.h3_opening || "")
          setEditAssetCoreZh(res.style.asset_core_zh || "")
        }
      }
    } catch (e: any) {
      toast.error(`重置失败: ${e?.message || e}`)
    }
  }

  // 一键将当前卡设为全剧画风锁
  const handleLockStyleToDrama = async () => {
    if (!currentStyleCard) return
    if (!activeDrama) {
      toast.error("必须在剧目模式下锁定画风")
      return
    }
    setStyleLocking(true)
    try {
      const res = await api.setStyle({
        project: activePath,
        style_card: currentStyleCard.code,
        style_base: currentStyleCard.base,
        style_group: selectedGroupCode,
      })
      if (res.ok) {
        toast.success(`已成功将「${currentStyleCard.name} (${selectedGroupCode})」锁定为本剧画风！`)
        await loadData()
      } else {
        toast.error("锁定画风失败")
      }
    } catch (e: any) {
      toast.error(`锁定画风异常: ${e?.message || e}`)
    } finally {
      setStyleLocking(false)
    }
  }

  // 运行画风沙箱编译
  const handleRunStyleSandbox = async () => {
    if (!currentStyleCard) return
    setStyleTestRunning(true)
    try {
      const res = await api.testRunStyle({
        card_code: currentStyleCard.code,
        group_code: selectedGroupCode,
        character_desc: styleSandboxChar,
        scene_desc: styleSandboxScene,
        shot_action: styleSandboxAction,
        project_dir: activePath || undefined,
      })
      if (res.ok) {
        setStyleTestResult(res)
        toast.success("画风全模态提示词实时编译成功")
      } else {
        toast.error(`编译失败: ${res.error || "未知错误"}`)
      }
    } catch (e: any) {
      toast.error(`沙箱试跑异常: ${e?.message || e}`)
    } finally {
      setStyleTestRunning(false)
    }
  }

  // 获取分类图标
  const getCategoryIcon = (category: string) => {
    switch (category) {
      case "style":
        return <Palette className="size-3.5 text-primary" />
      case "script":
        return <Clapperboard className="size-3.5 text-primary" />
      case "plan":
        return <FileText className="size-3.5 text-primary" />
      case "moderation":
        return <ShieldAlert className="size-3.5 text-primary" />
      case "assets":
        return <Sparkles className="size-3.5 text-primary" />
      case "storyboard":
        return <Video className="size-3.5 text-primary" />
      case "review":
        return <Scale className="size-3.5 text-primary" />
      default:
        return <FileEdit className="size-3.5 text-primary" />
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-muted/20 text-foreground">
      {activeTab === "inspector" ? (
        <PromptInspectorView
          projectDir={activePath}
          initialCard={currentStyleCard?.code || "K01"}
          initialGroup={selectedGroupCode || "P15"}
          onClose={() => setActiveTab("all")}
        />
      ) : (
        /* 主体三栏布局 */
        <div className="flex min-h-0 flex-1 overflow-hidden">
          {/* 左侧：分类与指令/词典树 */}
          <aside className="flex w-92 shrink-0 flex-col border-r border-border bg-card">
          <div className="border-b border-border p-3.5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Sparkles className="size-4 text-primary" />
                <span className="text-ui-body font-semibold text-foreground">指令与词典库</span>
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => setActiveTab("inspector")}
                  className="h-7 px-2 text-ui-label gap-1"
                >
                  <Layers className="size-3.5" />
                  透视镜
                </Button>
                <Button
                  variant={sandboxOpen ? "secondary" : "outline"}
                  size="sm"
                  onClick={() => setSandboxOpen(!sandboxOpen)}
                  className="h-7 px-2 text-ui-label gap-1"
                >
                  <Terminal className="size-3.5" />
                  {sandboxOpen ? "收起沙箱" : "沙箱"}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={loadData}
                  disabled={loading}
                  className="h-7 px-2 text-ui-label gap-1 text-muted-foreground hover:text-foreground"
                >
                  <RefreshCw className={`size-3.5 ${loading ? "animate-spin" : ""}`} />
                  刷新
                </Button>
              </div>
            </div>

            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 size-3.5 text-muted-foreground" />
              <Input
                placeholder="搜索指令、降敏规则、词典..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="h-8 pl-8 text-ui-body bg-muted/30"
              />
              {searchQuery ? (
                <button
                  type="button"
                  onClick={() => setSearchQuery("")}
                  className="absolute right-2.5 top-2.5 text-muted-foreground hover:text-foreground"
                >
                  <X className="size-3.5" />
                </button>
              ) : null}
            </div>

            {/* 分类切换器 */}
            <div className="flex flex-wrap gap-1">
              {[
                { id: "all", label: "全部" },
                { id: "inspector", label: "提交透视镜" },
                { id: "style", label: "视觉画风中枢" },
                { id: "script", label: "编剧转剧本" },
                { id: "plan", label: "分集大纲" },
                { id: "moderation", label: "审核降敏" },
                { id: "assets", label: "资产设定" },
                { id: "storyboard", label: "分镜视频" },
                { id: "dictionaries", label: "控制词典" },
              ].map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id as TabCategory)}
                  className={`rounded-md px-2 py-1 text-ui-label transition-colors ${
                    activeTab === tab.id
                      ? "bg-primary text-primary-foreground font-medium shadow-2xs"
                      : "bg-muted/50 text-muted-foreground hover:bg-muted hover:text-foreground"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>

          <ScrollArea className="flex-1 p-2.5">
            {/* 视觉风格与画风卡分组 */}
            {filteredStyles.length > 0 ? (
              <div className="mb-5">
                <div className="mb-2 flex items-center justify-between px-2 text-ui-label font-semibold text-muted-foreground tracking-wider uppercase">
                  <span className="flex items-center gap-1.5">
                    <Palette className="size-3.5 text-primary" />
                    视觉画风中枢 (Style Cards)
                  </span>
                  <Badge variant="muted" size="sm" className="whitespace-nowrap shrink-0">
                    {filteredStyles.length}
                  </Badge>
                </div>
                <div className="space-y-1.5">
                  {filteredStyles.map((card) => {
                    const active = selectedType === "style" && selectedId === card.code
                    return (
                      <button
                        key={card.code}
                        type="button"
                        onClick={() => {
                          setSelectedType("style")
                          setSelectedId(card.code)
                          const g = stylesData?.groups.find((grp) => grp.card === card.code && grp.baseline)
                          if (g) setSelectedGroupCode(g.code)
                        }}
                        className={`group relative flex w-full flex-col items-start gap-1 rounded-xl p-3 text-left transition-all duration-150 ${
                          active
                            ? "bg-accent/80 border border-primary/40 shadow-xs text-accent-foreground pl-3.5 border-l-4 border-l-primary"
                            : "hover:bg-muted/60 border border-transparent text-foreground"
                        }`}
                      >
                        <div className="flex w-full items-start justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <Badge variant="secondary" size="sm" className="font-mono text-ui-label font-semibold px-1.5 shrink-0">
                              {card.code}
                            </Badge>
                            <span className="truncate font-medium text-ui-body text-foreground">
                              {card.name}
                            </span>
                          </div>
                          {card.is_locked ? (
                            <Badge variant="secondary" size="sm" className="whitespace-nowrap shrink-0 flex items-center gap-1">
                              <Lock className="size-2.5" /> 已锁定
                            </Badge>
                          ) : card.is_override ? (
                            <Badge variant="info" size="sm" className="whitespace-nowrap shrink-0">
                              已微调
                            </Badge>
                          ) : (
                            <Badge variant="outline" size="sm" className="whitespace-nowrap shrink-0">
                              {card.base}
                            </Badge>
                          )}
                        </div>
                        <div className="flex w-full items-center justify-between text-ui-label text-muted-foreground line-clamp-1">
                          <span className="truncate">原型: {card.prototype}</span>
                          <span className="font-mono text-ui-label shrink-0">
                            {stylesData?.groups.filter((g) => g.card === card.code).length || 0} 组参数
                          </span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </div>
            ) : null}

            {/* 提示词指令分组 */}
            {filteredPrompts.length > 0 ? (
              <div className="mb-5">
                <div className="mb-2 flex items-center justify-between px-2 text-ui-label font-semibold text-muted-foreground tracking-wider uppercase">
                  <span className="flex items-center gap-1.5">
                    <FileEdit className="size-3.5 text-primary" />
                    大模型提示词指令
                  </span>
                  <Badge variant="muted" size="sm" className="whitespace-nowrap shrink-0">
                    {filteredPrompts.length}
                  </Badge>
                </div>
                <div className="space-y-1.5">
                  {filteredPrompts.map((p) => {
                    const active = selectedType === "prompt" && selectedId === p.id
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => {
                          setSelectedType("prompt")
                          setSelectedId(p.id)
                        }}
                        className={`group relative flex w-full flex-col items-start gap-1 rounded-xl p-3 text-left transition-all duration-150 ${
                          active
                            ? "bg-accent/80 border border-primary/40 shadow-xs text-accent-foreground pl-3.5 border-l-4 border-l-primary"
                            : "hover:bg-muted/60 border border-transparent text-foreground"
                        }`}
                      >
                        <div className="flex w-full items-start justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {getCategoryIcon(p.category)}
                            <span className="truncate font-medium text-ui-body text-foreground">
                              {p.name}
                            </span>
                          </div>
                          {p.is_override ? (
                            <Badge
                              variant="info"
                              size="sm"
                              className="whitespace-nowrap shrink-0"
                            >
                              已覆写
                            </Badge>
                          ) : (
                            <Badge
                              variant="muted"
                              size="sm"
                              className="whitespace-nowrap shrink-0"
                            >
                              系统默认
                            </Badge>
                          )}
                        </div>
                        <span className="line-clamp-1 text-ui-label text-muted-foreground">
                          {p.description}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
            ) : null}

            {/* 控制词典分组 */}
            {filteredDicts.length > 0 ? (
              <div className="mb-4">
                <div className="mb-2 flex items-center justify-between px-2 text-ui-label font-semibold text-muted-foreground tracking-wider uppercase">
                  <span className="flex items-center gap-1.5">
                    <Database className="size-3.5 text-primary" />
                    规范控制词典
                  </span>
                  <Badge variant="muted" size="sm" className="whitespace-nowrap shrink-0">
                    {filteredDicts.length}
                  </Badge>
                </div>
                <div className="space-y-1.5">
                  {filteredDicts.map((d) => {
                    const active = selectedType === "dictionary" && selectedId === d.id
                    return (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => {
                          setSelectedType("dictionary")
                          setSelectedId(d.id)
                        }}
                        className={`group relative flex w-full flex-col items-start gap-1 rounded-xl p-3 text-left transition-all duration-150 ${
                          active
                            ? "bg-accent/80 border border-primary/40 shadow-xs text-accent-foreground pl-3.5 border-l-4 border-l-primary"
                            : "hover:bg-muted/60 border border-transparent text-foreground"
                        }`}
                      >
                        <div className="flex w-full items-start justify-between gap-2">
                          <div className="flex items-center gap-1.5 min-w-0">
                            <Database className="size-3.5 text-primary" />
                            <span className="truncate font-medium text-ui-body text-foreground">
                              {d.name}
                            </span>
                          </div>
                          <Badge
                            variant={d.is_override ? "info" : "muted"}
                            size="sm"
                            className="whitespace-nowrap shrink-0"
                          >
                            {d.type === "mapping" ? "映射表" : "词表"}
                          </Badge>
                        </div>
                        <span className="line-clamp-1 text-ui-label text-muted-foreground">
                          {d.description}
                        </span>
                      </button>
                    )
                  })}
                </div>
              </div>
            ) : null}

            {filteredPrompts.length === 0 && filteredDicts.length === 0 && filteredStyles.length === 0 ? (
              <div className="py-12 text-center text-ui-label text-muted-foreground">
                未找到匹配的指令、画风卡或词典
              </div>
            ) : null}
          </ScrollArea>
        </aside>

        {/* 中间主编辑区 */}
        <main className="flex min-w-0 flex-1 flex-col overflow-y-auto bg-background/50 p-6">
          {selectedType === "prompt" && currentPrompt ? (
            <div className="mx-auto flex w-full max-w-4xl flex-col gap-5">
              {/* 指令 Hero 卡片 */}
              <Card className="border-border shadow-xs">
                <CardHeader className="pb-3">
                  <div className="flex flex-col gap-2">
                    <div className="flex items-start justify-between gap-4">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <CardTitle className="text-ui-title font-semibold text-foreground">
                            {currentPrompt.name}
                          </CardTitle>
                          <Badge variant="outline" size="sm" className="font-mono text-ui-label text-muted-foreground">
                            {currentPrompt.id}
                          </Badge>
                          {currentPrompt.is_override ? (
                            <Badge variant="info" size="sm" className="whitespace-nowrap shrink-0">
                              剧目级已覆写
                            </Badge>
                          ) : (
                            <Badge variant="muted" size="sm" className="whitespace-nowrap shrink-0">
                              出厂默认规范
                            </Badge>
                          )}
                        </div>
                        <CardDescription className="text-ui-body text-muted-foreground leading-normal">
                          {currentPrompt.description}
                        </CardDescription>
                      </div>

                      <CardAction className="shrink-0">
                        <div className="flex items-center gap-2">
                          {currentPrompt.is_override ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={handleResetPrompt}
                              className="flex items-center gap-1.5 text-ui-label text-muted-foreground hover:text-destructive hover:border-destructive/30"
                            >
                              <RotateCcw className="size-3.5" />
                              恢复默认
                            </Button>
                          ) : null}

                          <Button
                            variant={showDiff ? "secondary" : "outline"}
                            size="sm"
                            onClick={() => setShowDiff(!showDiff)}
                            className="flex items-center gap-1.5 text-ui-label"
                          >
                            <History className="size-3.5" />
                            {showDiff ? "隐藏对比" : "对比出厂"}
                          </Button>

                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => setActiveTab("inspector")}
                            className="flex items-center gap-1.5 text-ui-label"
                          >
                            <Eye className="size-3.5 text-primary" />
                            透视镜装配
                          </Button>

                          <Button
                            size="sm"
                            onClick={handleSavePrompt}
                            disabled={saving}
                            className="flex items-center gap-1.5 text-ui-label shadow-xs"
                          >
                            <Save className="size-3.5" />
                            {saving ? "保存中…" : "保存覆写"}
                          </Button>
                        </div>
                      </CardAction>
                    </div>

                    <Separator className="my-1" />

                    <div className="flex flex-wrap items-center gap-5 text-ui-label text-muted-foreground">
                      <span className="flex items-center gap-1.5">
                        <Cpu className="size-3.5 text-primary" />
                        推荐模型: <strong className="text-foreground">{currentPrompt.recommended_model || "通用大语言模型"}</strong>
                      </span>
                      <span className="flex items-center gap-1.5">
                        <Tag className="size-3.5 text-primary" />
                        所属类别: <strong className="text-foreground">{currentPrompt.category_name}</strong>
                      </span>
                      {currentPrompt.updated_at ? (
                        <span className="flex items-center gap-1.5">
                          <History className="size-3.5 text-primary" />
                          最后更新: <strong className="text-foreground">{currentPrompt.updated_at}</strong>
                        </span>
                      ) : null}
                    </div>
                  </div>
                </CardHeader>
              </Card>

              {/* 出厂默认对比卡片 */}
              {showDiff ? (
                <Card className="border-border bg-muted/40">
                  <CardHeader className="pb-2">
                    <CardTitle className="text-ui-body font-medium flex items-center gap-1.5 text-foreground">
                      <Eye className="size-4 text-primary" />
                      出厂标准预设（只读参考对照）
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <div>
                      <span className="text-ui-label font-medium text-muted-foreground">出厂 System Prompt:</span>
                      <pre className="mt-1 max-h-36 overflow-y-auto whitespace-pre-wrap rounded-lg border border-border bg-card p-3 font-mono text-ui-label text-muted-foreground">
                        {currentPrompt.default_system_prompt}
                      </pre>
                    </div>
                    <div>
                      <span className="text-ui-label font-medium text-muted-foreground">出厂 User Template:</span>
                      <pre className="mt-1 max-h-36 overflow-y-auto whitespace-pre-wrap rounded-lg border border-border bg-card p-3 font-mono text-ui-label text-muted-foreground">
                        {currentPrompt.default_user_template}
                      </pre>
                    </div>
                  </CardContent>
                </Card>
              ) : null}

              {/* System Prompt 独立卡片 */}
              <Card className="border-border shadow-xs">
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between">
                    <CardTitle className="text-ui-body font-semibold flex items-center gap-2 text-foreground">
                      <Wand2 className="size-4 text-primary" />
                      System Prompt（系统角色定位与核心格式规范）
                    </CardTitle>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" size="sm" className="font-mono text-ui-label text-muted-foreground">
                        {editSystemPrompt.length} 字符
                      </Badge>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleCopyText(editSystemPrompt, "System Prompt")}
                        className="h-7 px-2 text-ui-label text-muted-foreground hover:text-foreground"
                      >
                        <Copy className="size-3.5" />
                      </Button>
                    </div>
                  </div>
                  <CardDescription className="text-ui-label text-muted-foreground">
                    定义大模型的人设、业务铁律、短剧节奏标准与严禁违规项，作为 System 角色首位注入。
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Textarea
                    value={editSystemPrompt}
                    onChange={(e) => setEditSystemPrompt(e.target.value)}
                    rows={8}
                    className="font-mono text-ui-body leading-relaxed bg-muted/20 border-border/80 focus-visible:ring-primary/20"
                    placeholder="请输入系统级人设与指令..."
                  />
                </CardContent>
              </Card>

              {/* User Template 独立卡片 */}
              <Card className="border-border shadow-xs">
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between">
                    <CardTitle className="text-ui-body font-semibold flex items-center gap-2 text-foreground">
                      <Layers className="size-4 text-primary" />
                      User Template（任务执行与插槽变量模板）
                    </CardTitle>
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" size="sm" className="font-mono text-ui-label text-muted-foreground">
                        {editUserTemplate.length} 字符
                      </Badge>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleCopyText(editUserTemplate, "User Template")}
                        className="h-7 px-2 text-ui-label text-muted-foreground hover:text-foreground"
                      >
                        <Copy className="size-3.5" />
                      </Button>
                    </div>
                  </div>
                  <CardDescription className="text-ui-label text-muted-foreground">
                    用于构建发给大模型的真实任务请求，支持通过双花括号插入动态变量插槽。
                  </CardDescription>

                  {/* 变量快速插入工具栏 */}
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-border/60 bg-muted/30 p-2.5">
                    <span className="text-ui-label font-medium text-muted-foreground mr-1">
                      点击插入变量：
                    </span>
                    {(currentPrompt.detected_variables || []).map((vName) => {
                      const spec = currentPrompt.variables?.find((v) => v.name === vName)
                      return (
                        <Tooltip key={vName}>
                          <TooltipTrigger asChild>
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={() => setEditUserTemplate((prev) => `${prev} {{${vName}}}`)}
                              className="h-6 gap-1 px-2 text-ui-label font-mono hover:bg-primary hover:text-primary-foreground hover:border-transparent transition-colors"
                            >
                              <Plus className="size-3" />
                              <span>{`{{${vName}}}`}</span>
                              {spec ? <span className="opacity-70 font-sans">({spec.label})</span> : null}
                            </Button>
                          </TooltipTrigger>
                          <TooltipContent>
                            <div className="text-ui-label">
                              <p className="font-semibold">{spec?.label || vName}</p>
                              {spec?.example ? <p>示例: {spec.example}</p> : null}
                            </div>
                          </TooltipContent>
                        </Tooltip>
                      )
                    })}
                  </div>
                </CardHeader>
                <CardContent>
                  <Textarea
                    value={editUserTemplate}
                    onChange={(e) => setEditUserTemplate(e.target.value)}
                    rows={8}
                    className="font-mono text-ui-body leading-relaxed bg-muted/20 border-border/80 focus-visible:ring-primary/20"
                    placeholder="请输入用户提示词模板，变量使用 {{变量名}}..."
                  />
                </CardContent>
              </Card>

              {/* 变量插槽规格说明表格 */}
              {currentPrompt.variables && currentPrompt.variables.length > 0 ? (
                <Card className="border-border shadow-xs">
                  <CardHeader className="pb-2">
                    <CardTitle className="text-ui-body font-semibold flex items-center gap-2 text-foreground">
                      <Info className="size-4 text-primary" />
                      模板插槽变量说明表
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-36 text-ui-label font-medium">插槽代码</TableHead>
                          <TableHead className="w-40 text-ui-label font-medium">变量名称</TableHead>
                          <TableHead className="w-24 text-ui-label font-medium">约束属性</TableHead>
                          <TableHead className="text-ui-label font-medium">示例取值参考</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {currentPrompt.variables.map((v) => (
                          <TableRow key={v.name}>
                            <TableCell className="font-mono text-ui-label text-primary font-medium">
                              {`{{${v.name}}}`}
                            </TableCell>
                            <TableCell className="text-ui-body font-medium text-foreground">
                              {v.label}
                            </TableCell>
                            <TableCell>
                              <Badge variant={v.required ? "default" : "outline"} size="sm">
                                {v.required ? "必填" : "选填"}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-ui-label text-muted-foreground font-mono">
                              {v.example || "—"}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              ) : null}
            </div>
          ) : selectedType === "dictionary" && currentDict ? (
            <div className="mx-auto flex w-full max-w-4xl flex-col gap-5">
              {/* 词典 Hero 卡片 */}
              <Card className="border-border shadow-xs">
                <CardHeader className="pb-3">
                  <div className="flex flex-col gap-2">
                    <div className="flex items-start justify-between gap-4">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <CardTitle className="text-ui-title font-semibold text-foreground">
                            {currentDict.name}
                          </CardTitle>
                          <Badge variant="outline" size="sm" className="font-mono text-ui-label text-muted-foreground">
                            {currentDict.id}
                          </Badge>
                          <Badge variant={currentDict.is_override ? "info" : "muted"} size="sm">
                            {currentDict.type === "mapping" ? "键值替换映射表" : "单项词汇白/黑名单"}
                          </Badge>
                        </div>
                        <CardDescription className="text-ui-body text-muted-foreground leading-normal">
                          {currentDict.description}
                        </CardDescription>
                      </div>

                      <CardAction className="shrink-0">
                        <div className="flex items-center gap-2">
                          {currentDict.is_override ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={handleResetDictionary}
                              className="flex items-center gap-1.5 text-ui-label text-muted-foreground hover:text-destructive hover:border-destructive/30"
                            >
                              <RotateCcw className="size-3.5" />
                              恢复默认
                            </Button>
                          ) : null}

                          <Button
                            variant={dictJsonMode ? "secondary" : "outline"}
                            size="sm"
                            onClick={() => {
                              if (!dictJsonMode) {
                                setDictRawJson(JSON.stringify(editDictItems, null, 2))
                              } else {
                                try {
                                  setEditDictItems(JSON.parse(dictRawJson))
                                } catch {
                                  toast.error("JSON 格式错误")
                                  return
                                }
                              }
                              setDictJsonMode(!dictJsonMode)
                            }}
                            className="flex items-center gap-1.5 text-ui-label"
                          >
                            <Code2 className="size-3.5" />
                            {dictJsonMode ? "切回表格" : "RAW JSON"}
                          </Button>

                          <Button
                            size="sm"
                            onClick={handleSaveDictionary}
                            disabled={saving}
                            className="flex items-center gap-1.5 text-ui-label shadow-xs"
                          >
                            <Save className="size-3.5" />
                            {saving ? "保存中…" : "保存词典"}
                          </Button>
                        </div>
                      </CardAction>
                    </div>

                    <Separator className="my-1" />

                    <div className="flex items-center justify-between text-ui-label text-muted-foreground">
                      <span>总计词条数: <strong className="text-foreground">{editDictItems.length}</strong></span>
                      {currentDict.updated_at ? <span>更新时间: {currentDict.updated_at}</span> : null}
                    </div>
                  </div>
                </CardHeader>
              </Card>

              {/* 词典表格核心区 */}
              {dictJsonMode ? (
                <Card className="border-border shadow-xs">
                  <CardHeader className="pb-2">
                    <CardTitle className="text-ui-body font-semibold text-foreground">原始 JSON 数据</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Textarea
                      value={dictRawJson}
                      onChange={(e) => setDictRawJson(e.target.value)}
                      rows={18}
                      className="font-mono text-ui-body leading-relaxed bg-muted/20 border-border/80"
                    />
                  </CardContent>
                </Card>
              ) : currentDict.type === "mapping" ? (
                <Card className="border-border shadow-xs">
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <CardTitle className="text-ui-body font-semibold text-foreground">
                        敏感词/转译词映射对照表
                      </CardTitle>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={handleAddDictRow}
                        className="flex items-center gap-1 text-ui-label"
                      >
                        <Plus className="size-3.5" /> 添加词条
                      </Button>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-1/3 text-ui-label font-medium">原高危词 / 触发词 (Source)</TableHead>
                          <TableHead className="w-1/3 text-ui-label font-medium">转译为 / 替换词 (Target)</TableHead>
                          <TableHead className="text-ui-label font-medium">说明与建议 (Note)</TableHead>
                          <TableHead className="w-16 text-center text-ui-label font-medium">操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(editDictItems as DictionaryEntry[]).map((entry, idx) => (
                          <TableRow key={idx}>
                            <TableCell className="p-1.5">
                              <Input
                                value={entry.source || ""}
                                onChange={(e) => handleUpdateDictMapping(idx, "source", e.target.value)}
                                className="h-8 font-mono text-ui-body bg-muted/20"
                              />
                            </TableCell>
                            <TableCell className="p-1.5">
                              <Input
                                value={entry.target || ""}
                                onChange={(e) => handleUpdateDictMapping(idx, "target", e.target.value)}
                                className="h-8 font-mono text-ui-body bg-muted/20"
                              />
                            </TableCell>
                            <TableCell className="p-1.5">
                              <Input
                                value={entry.note || ""}
                                onChange={(e) => handleUpdateDictMapping(idx, "note", e.target.value)}
                                className="h-8 text-ui-body bg-muted/20"
                              />
                            </TableCell>
                            <TableCell className="p-1.5 text-center">
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => handleDeleteDictRow(idx)}
                                className="size-8 p-0 text-muted-foreground hover:text-destructive"
                              >
                                <Trash2 className="size-3.5" />
                              </Button>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              ) : (
                <Card className="border-border shadow-xs">
                  <CardHeader className="pb-2">
                    <div className="flex items-center justify-between">
                      <CardTitle className="text-ui-body font-semibold text-foreground">
                        词汇项列表
                      </CardTitle>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={handleAddDictRow}
                        className="flex items-center gap-1 text-ui-label"
                      >
                        <Plus className="size-3.5" /> 添加词条
                      </Button>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
                      {(editDictItems as string[]).map((word, idx) => (
                        <div key={idx} className="flex items-center gap-1 rounded-lg border border-border bg-card p-1.5 shadow-2xs">
                          <Input
                            value={word}
                            onChange={(e) => handleUpdateDictWord(idx, e.target.value)}
                            className="h-7 flex-1 border-0 text-ui-body font-mono text-foreground shadow-none focus-visible:ring-0 bg-transparent"
                          />
                          <button
                            type="button"
                            onClick={() => handleDeleteDictRow(idx)}
                            className="p-1 text-muted-foreground hover:text-destructive transition-colors"
                          >
                            <X className="size-3.5" />
                          </button>
                        </div>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              )}
            </div>
          ) : selectedType === "style" && currentStyleCard ? (
            <div className="mx-auto flex w-full max-w-4xl flex-col gap-5">
              {/* 画风卡 Hero 卡片 */}
              <Card className="border-border shadow-xs">
                <CardHeader className="pb-3">
                  <div className="flex flex-col gap-2">
                    <div className="flex items-start justify-between gap-4">
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <div className="flex items-center gap-1.5">
                            <Palette className="size-5 text-primary" />
                            <CardTitle className="text-ui-title font-semibold text-foreground">
                              {currentStyleCard.code} · {currentStyleCard.name}
                            </CardTitle>
                          </div>
                          <Badge variant="secondary" size="sm" className="font-mono text-ui-label font-medium">
                            影像基底: {currentStyleCard.base}
                          </Badge>
                          {styleDetail?.is_locked ? (
                            <Badge variant="secondary" size="sm" className="flex items-center gap-1 font-medium">
                              <Lock className="size-3" /> 本剧已生效画风锁
                            </Badge>
                          ) : (
                            <Badge variant="outline" size="sm" className="text-muted-foreground">
                              未锁定
                            </Badge>
                          )}
                          {styleDetail?.is_override ? (
                            <Badge variant="info" size="sm">
                              剧目自定义微调
                            </Badge>
                          ) : null}
                        </div>
                        <CardDescription className="text-ui-body text-muted-foreground leading-normal">
                          视觉原型：<strong className="text-foreground">{currentStyleCard.prototype}</strong> ｜ 战斗风格：{currentStyleCard.combat} ｜ 特效质感：{currentStyleCard.vfx}
                        </CardDescription>
                      </div>

                      <CardAction className="shrink-0">
                        <div className="flex items-center gap-2">
                          {activeDrama ? (
                            <Button
                              variant={styleDetail?.is_locked ? "outline" : "default"}
                              size="sm"
                              onClick={handleLockStyleToDrama}
                              disabled={styleLocking}
                              className="flex items-center gap-1.5 text-ui-label"
                            >
                              <Lock className="size-3.5" />
                              {styleDetail?.is_locked ? "重新确认画风锁" : "设为本剧画风锁"}
                            </Button>
                          ) : null}
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => setActiveTab("inspector")}
                            className="flex items-center gap-1.5 text-ui-label"
                          >
                            <Eye className="size-3.5 text-primary" />
                            透视镜预览
                          </Button>
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={handleResetStyleOverride}
                            className="flex items-center gap-1.5 text-ui-label text-muted-foreground hover:text-foreground"
                          >
                            <RotateCcw className="size-3.5" />
                            恢复系统默认
                          </Button>
                          <Button
                            variant="default"
                            size="sm"
                            onClick={handleSaveStyleOverride}
                            disabled={styleSaving || !activePath}
                            className="flex items-center gap-1.5 text-ui-label"
                          >
                            <Save className="size-3.5" />
                            {styleSaving ? "保存中..." : "保存剧目微调"}
                          </Button>
                        </div>
                      </CardAction>
                    </div>
                  </div>
                </CardHeader>

                <CardContent className="space-y-4 pt-1">
                  {/* 细分参数组切换 (P01~P14) */}
                  <div className="rounded-xl border border-border/80 bg-muted/20 p-3.5 space-y-2.5">
                    <div className="flex items-center justify-between text-ui-label font-medium text-foreground">
                      <span className="flex items-center gap-1.5">
                        <Layers className="size-3.5 text-primary" />
                        细分参数组预设 (Preset Variations)
                      </span>
                      <span className="text-muted-foreground text-ui-label font-mono">
                        共 {currentCardGroups.length} 组预设
                      </span>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {currentCardGroups.map((g) => {
                        const active = selectedGroupCode === g.code
                        return (
                          <button
                            key={g.code}
                            type="button"
                            onClick={() => setSelectedGroupCode(g.code)}
                            className={`flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-ui-label transition-all ${
                              active
                                ? "bg-primary text-primary-foreground font-semibold shadow-2xs"
                                : "bg-card border border-border/70 text-foreground hover:bg-muted"
                            }`}
                          >
                            <span className="font-mono text-ui-label">{g.code}</span>
                            <span>{g.label}</span>
                            {g.baseline ? (
                              <Badge variant={active ? "outline" : "secondary"} size="sm" className="px-1 py-0 text-ui-label">
                                基线
                              </Badge>
                            ) : null}
                            {stylesData?.locked_card_code === currentStyleCard.code && stylesData?.locked_group_code === g.code ? (
                              <Lock className="size-3 text-primary" />
                            ) : null}
                          </button>
                        )
                      })}
                    </div>
                  </div>

                  {/* 子视图切换 */}
                  <Tabs value={styleActiveSubTab} onValueChange={(v: any) => setStyleActiveSubTab(v)}>
                    <TabsList className="grid w-full grid-cols-3">
                      <TabsTrigger value="slots" className="text-ui-label font-medium">
                        11 维参数槽位 (11-Slot Matrix)
                      </TabsTrigger>
                      <TabsTrigger value="rules" className="text-ui-label font-medium">
                        全端生成规范 (Prompt Rules)
                      </TabsTrigger>
                      <TabsTrigger value="seedance" className="text-ui-label font-medium">
                        Seedance 2.0 视听整合与约束
                      </TabsTrigger>
                    </TabsList>
                  </Tabs>

                  {/* 槽位编辑区 */}
                  {styleActiveSubTab === "slots" ? (
                    <div className="space-y-3 pt-2">
                      <div className="text-ui-label text-muted-foreground leading-normal">
                        11 参数槽位决定了资产母图、材质光比与镜头运镜的工业标准。可直接编辑当前剧目专属的槽位参数：
                      </div>
                      <div className="space-y-3">
                        {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((slotNo) => {
                          const val = editSlots[String(slotNo)] || ""
                          return (
                            <div key={slotNo} className="rounded-lg border border-border/80 bg-card p-3 space-y-1.5">
                              <div className="flex items-center justify-between">
                                <div className="flex items-center gap-2">
                                  <Badge variant="outline" size="sm" className="font-mono text-ui-label">
                                    槽位 {slotNo}
                                  </Badge>
                                  <span className="text-ui-body font-medium text-foreground">
                                    {SLOT_NAMES[slotNo]}
                                  </span>
                                </div>
                                {slotNo === 11 ? (
                                  <Badge variant="destructive" size="sm">严禁项</Badge>
                                ) : null}
                              </div>
                              {slotNo === 4 ? (
                                <InteractivePaletteEditor
                                  value={val}
                                  onChange={(nextVal) => {
                                    setEditSlots({ ...editSlots, [String(slotNo)]: nextVal })
                                  }}
                                />
                              ) : null}
                              <Textarea
                                value={val}
                                onChange={(e) => {
                                  setEditSlots({ ...editSlots, [String(slotNo)]: e.target.value })
                                }}
                                rows={2}
                                className="font-mono text-ui-label leading-relaxed bg-muted/20"
                                placeholder={`请输入槽位 ${slotNo} 规范...`}
                              />
                            </div>
                          )
                        })}
                      </div>
                    </div>
                  ) : null}

                  {/* 全端生成规范区 */}
                  {styleActiveSubTab === "rules" ? (
                    <div className="space-y-4 pt-2">
                      <div className="rounded-lg border border-border/80 bg-card p-3.5 space-y-2">
                        <div className="flex items-center justify-between">
                          <span className="text-ui-body font-medium text-foreground flex items-center gap-1.5">
                            <Video className="size-3.5 text-primary" />
                            H3 英文镜头段首画风句 (h3_opening)
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => handleCopyText(editH3Opening, "H3 段首画风句")}
                            className="size-7 p-0"
                          >
                            <Copy className="size-3.5" />
                          </Button>
                        </div>
                        <Textarea
                          value={editH3Opening}
                          onChange={(e) => setEditH3Opening(e.target.value)}
                          rows={3}
                          className="font-mono text-ui-label leading-relaxed bg-muted/20"
                          placeholder="英文 H3 段首画风句..."
                        />
                        <span className="text-ui-label text-muted-foreground">
                          拼接在每一个英文分镜提示词的最前端，直接发给 Kling/Runway/FLUX 模型作为环境画质基调。
                        </span>
                      </div>

                      <div className="rounded-lg border border-border/80 bg-card p-3.5 space-y-2">
                        <div className="flex items-center justify-between">
                          <span className="text-ui-body font-medium text-foreground flex items-center gap-1.5">
                            <Palette className="size-3.5 text-primary" />
                            中文资产风格核心 (asset_core_zh)
                          </span>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => handleCopyText(editAssetCoreZh, "中文资产风格核心")}
                            className="size-7 p-0"
                          >
                            <Copy className="size-3.5" />
                          </Button>
                        </div>
                        <Textarea
                          value={editAssetCoreZh}
                          onChange={(e) => setEditAssetCoreZh(e.target.value)}
                          rows={2}
                          className="font-mono text-ui-label leading-relaxed bg-muted/20"
                          placeholder="中文资产风格核心..."
                        />
                      </div>

                      {styleDetail?.asset_prompts ? (
                        <div className="space-y-3">
                          <div className="text-ui-body font-semibold text-foreground flex items-center justify-between">
                            <span>多端资产分类编译产物示例：</span>
                            <Badge variant="outline" size="sm" className="font-mono text-ui-label">
                              3D 国漫半写实视觉母本
                            </Badge>
                          </div>
                          <div className="space-y-3">
                            {/* 角色资产 */}
                            <div className="rounded-lg border border-border/80 bg-muted/20 p-3.5 space-y-2.5">
                              <div className="flex items-center justify-between">
                                <span className="text-ui-label font-medium text-primary flex items-center gap-1.5">
                                  <User className="size-3.5" />
                                  角色资产白底母图标准 Prompt:
                                </span>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => handleCopyText(styleDetail.asset_prompts.character, "角色标准 Prompt")}
                                  className="size-7 p-0"
                                  title="复制角色标准 Prompt"
                                >
                                  <Copy className="size-3.5" />
                                </Button>
                              </div>
                              {/* 取色盘组件 */}
                              <ColorPaletteBar
                                text={styleDetail.asset_prompts.character}
                                title="角色基底与高光取色盘"
                              />
                              <div className="rounded-md border border-border/60 bg-card/60 p-2.5">
                                <TextWithColorChips text={styleDetail.asset_prompts.character} />
                              </div>
                            </div>

                            {/* 场景资产 */}
                            <div className="rounded-lg border border-border/80 bg-muted/20 p-3.5 space-y-2.5">
                              <div className="flex items-center justify-between">
                                <span className="text-ui-label font-medium text-primary flex items-center gap-1.5">
                                  <Building2 className="size-3.5" />
                                  场景空间材质与纵深标准 Prompt:
                                </span>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => handleCopyText(styleDetail.asset_prompts.scene, "场景标准 Prompt")}
                                  className="size-7 p-0"
                                  title="复制场景标准 Prompt"
                                >
                                  <Copy className="size-3.5" />
                                </Button>
                              </div>
                              {/* 取色盘组件 */}
                              <ColorPaletteBar
                                text={styleDetail.asset_prompts.scene}
                                title="场景环境与光比取色盘"
                              />
                              <div className="rounded-md border border-border/60 bg-card/60 p-2.5">
                                <TextWithColorChips text={styleDetail.asset_prompts.scene} />
                              </div>
                            </div>

                            {/* 道具资产 */}
                            <div className="rounded-lg border border-border/80 bg-muted/20 p-3.5 space-y-2.5">
                              <div className="flex items-center justify-between">
                                <span className="text-ui-label font-medium text-primary flex items-center gap-1.5">
                                  <Sword className="size-3.5" />
                                  道具独立白底呈现标准 Prompt:
                                </span>
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  onClick={() => handleCopyText(styleDetail.asset_prompts.prop, "道具标准 Prompt")}
                                  className="size-7 p-0"
                                  title="复制道具标准 Prompt"
                                >
                                  <Copy className="size-3.5" />
                                </Button>
                              </div>
                              {/* 取色盘组件 */}
                              <ColorPaletteBar
                                text={styleDetail.asset_prompts.prop}
                                title="道具材质与反光取色盘"
                              />
                              <div className="rounded-md border border-border/60 bg-card/60 p-2.5">
                                <TextWithColorChips text={styleDetail.asset_prompts.prop} />
                              </div>
                            </div>
                          </div>
                        </div>
                      ) : null}
                    </div>
                  ) : null}

                  {/* Seedance 2.0 整合与约束 */}
                  {styleActiveSubTab === "seedance" ? (
                    <div className="space-y-4 pt-2">
                      <div className="rounded-lg border border-border/80 bg-card p-3.5 space-y-2">
                        <span className="text-ui-body font-semibold text-foreground flex items-center gap-1.5">
                          <ShieldAlert className="size-3.5 text-primary" />
                          Seedance 2.0 官方三大负向硬约束（出片提示词强制注入）：
                        </span>
                        <div className="space-y-1.5 pt-1">
                          {(styleDetail?.seedance_constraints || []).map((c, i) => (
                            <div key={i} className="flex items-center gap-2 text-ui-label font-mono bg-muted/30 p-2 rounded-md">
                              <CheckCircle2 className="size-3.5 text-primary shrink-0" />
                              <span>{c}</span>
                            </div>
                          ))}
                        </div>
                      </div>

                      <div className="rounded-lg border border-border/80 bg-card p-3.5 space-y-2">
                        <span className="text-ui-body font-semibold text-foreground flex items-center gap-1.5">
                          <Ban className="size-3.5 text-destructive" />
                          本画风特定禁忌表现清单 (Slot 11 派生)：
                        </span>
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {(styleDetail?.negative_rules || []).map((r, i) => (
                            <Badge key={i} variant="destructive" size="sm" className="font-mono">
                              {r}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
            </div>
          ) : null}
        </main>

        {/* 右侧：画风沙箱调试中心 */}
        {sandboxOpen && selectedType === "style" && currentStyleCard ? (
          <aside className="flex w-96 shrink-0 flex-col border-l border-border bg-card">
            <div className="flex h-14 shrink-0 items-center justify-between border-b border-border px-4 bg-card/80 backdrop-blur">
              <div className="flex items-center gap-2">
                <Palette className="size-4 text-primary" />
                <span className="font-semibold text-ui-body text-foreground">
                  画风沙箱编译
                </span>
              </div>
              <Badge variant="secondary" size="sm" className="font-mono text-ui-label">
                {currentStyleCard.code} · {selectedGroupCode}
              </Badge>
            </div>

            <ScrollArea className="flex-1 p-4 space-y-4">
              <div className="space-y-2">
                <div className="text-ui-label font-medium text-foreground">
                  视觉沙箱测试输入 (Mock)
                </div>
                <Card className="border-border bg-muted/20 p-3 space-y-3">
                  <div className="space-y-1">
                    <label className="text-ui-label text-muted-foreground font-medium">角色外观特征:</label>
                    <Input
                      value={styleSandboxChar}
                      onChange={(e) => setStyleSandboxChar(e.target.value)}
                      placeholder="主角外观与服饰特征..."
                      className="text-ui-label h-8 bg-card"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-ui-label text-muted-foreground font-medium">场景空间与光影:</label>
                    <Input
                      value={styleSandboxScene}
                      onChange={(e) => setStyleSandboxScene(e.target.value)}
                      placeholder="故事发生地与光影..."
                      className="text-ui-label h-8 bg-card"
                    />
                  </div>
                  <div className="space-y-1">
                    <label className="text-ui-label text-muted-foreground font-medium">分镜动作与运镜:</label>
                    <Input
                      value={styleSandboxAction}
                      onChange={(e) => setStyleSandboxAction(e.target.value)}
                      placeholder="运镜动线与主体动作..."
                      className="text-ui-label h-8 bg-card"
                    />
                  </div>
                </Card>
              </div>

              <Button
                variant="default"
                onClick={handleRunStyleSandbox}
                disabled={styleTestRunning}
                className="w-full flex items-center justify-center gap-2 text-ui-label"
              >
                <Sparkles className={`size-4 ${styleTestRunning ? "animate-spin" : ""}`} />
                {styleTestRunning ? "沙箱全模态编译中..." : "沙箱编译全模态提示词"}
              </Button>

              {styleTestResult && styleTestResult.ok ? (
                <div className="space-y-3 pt-2">
                  <div className="flex items-center justify-between text-ui-label">
                    <span className="font-semibold text-foreground">编译产物实时回显</span>
                    <Badge variant="secondary" size="sm" className="font-mono">
                      ~{styleTestResult.tokens_est} Tokens
                    </Badge>
                  </div>

                  <Card className="border-border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-ui-label font-semibold text-primary flex items-center gap-1.5">
                        <ImageIcon className="size-3.5" />
                        角色资产母图生图 Prompt:
                      </span>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleCopyText(styleTestResult.character_master_prompt || "", "角色母图 Prompt")}
                        className="size-6 p-0"
                      >
                        <Copy className="size-3" />
                      </Button>
                    </div>
                    {styleTestResult.character_master_prompt ? (
                      <ColorPaletteBar
                        text={styleTestResult.character_master_prompt}
                        title="生成色盘"
                      />
                    ) : null}
                    <div className="max-h-36 overflow-y-auto rounded bg-muted/30 p-2 leading-relaxed">
                      <TextWithColorChips text={styleTestResult.character_master_prompt || ""} />
                    </div>
                  </Card>

                  <Card className="border-border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-ui-label font-semibold text-primary flex items-center gap-1.5">
                        <Video className="size-3.5" />
                        H3 英文视频画风句:
                      </span>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleCopyText(styleTestResult.h3_compiled_shot || "", "H3 镜头画风句")}
                        className="size-6 p-0"
                      >
                        <Copy className="size-3" />
                      </Button>
                    </div>
                    <div className="max-h-28 overflow-y-auto rounded bg-muted/30 p-2 font-mono text-ui-label text-foreground whitespace-pre-wrap leading-relaxed">
                      {styleTestResult.h3_compiled_shot}
                    </div>
                  </Card>

                  <Card className="border-border p-3 space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-ui-label font-semibold text-primary flex items-center gap-1.5">
                        <Shield className="size-3.5" />
                        Seedance 2.0 中文协议:
                      </span>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => handleCopyText(styleTestResult.seedance_protocol || "", "Seedance 协议")}
                        className="size-6 p-0"
                      >
                        <Copy className="size-3" />
                      </Button>
                    </div>
                    <div className="max-h-36 overflow-y-auto rounded bg-muted/30 p-2 font-mono text-ui-label text-foreground whitespace-pre-wrap leading-relaxed">
                      {styleTestResult.seedance_protocol}
                    </div>
                  </Card>
                </div>
              ) : styleTestResult && !styleTestResult.ok ? (
                <Card className="border-destructive/40 bg-destructive/5 p-3 text-destructive text-ui-label">
                  编译失败: {styleTestResult.error}
                </Card>
              ) : null}
            </ScrollArea>
          </aside>
        ) : null}

        {/* 右侧：沙箱调试中心 */}
        {sandboxOpen && selectedType === "prompt" && currentPrompt ? (
          <aside className="flex w-96 shrink-0 flex-col border-l border-border bg-card">
            <div className="flex h-14 shrink-0 items-center justify-between border-b border-border px-4 bg-card/80 backdrop-blur">
              <div className="flex items-center gap-2">
                <Terminal className="size-4 text-primary" />
                <span className="font-semibold text-ui-body text-foreground">
                  沙箱调试中心
                </span>
              </div>
              <Badge variant="secondary" size="sm" className="font-mono text-ui-label">
                ~{estimatedTokens} Tokens
              </Badge>
            </div>

            <ScrollArea className="flex-1 p-4 space-y-4">
              {/* 参数 Mock 区域 */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-ui-label font-medium text-foreground">
                  <span>插槽变量填充 (Mock)</span>
                  <span className="text-muted-foreground">{Object.keys(sandboxVars).length} 个变量</span>
                </div>
                <Card className="border-border bg-muted/20 p-3 space-y-2.5">
                  {Object.keys(sandboxVars).map((k) => (
                    <div key={k} className="space-y-1">
                      <div className="flex items-center justify-between">
                        <label className="text-ui-label font-mono text-primary font-medium">{`{{${k}}}`}</label>
                      </div>
                      <Input
                        value={sandboxVars[k] || ""}
                        onChange={(e) =>
                          setSandboxVars((prev) => ({ ...prev, [k]: e.target.value }))
                        }
                        className="h-8 text-ui-body font-mono bg-card"
                      />
                    </div>
                  ))}
                  {Object.keys(sandboxVars).length === 0 ? (
                    <div className="py-2 text-center text-ui-label text-muted-foreground">
                      当前模板无需额外变量插槽
                    </div>
                  ) : null}
                </Card>
              </div>

              {/* 实时组装预览 */}
              <div className="space-y-1.5">
                <span className="text-ui-label font-medium text-foreground">实时组装任务指令</span>
                <div className="max-h-44 overflow-y-auto rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-ui-label text-muted-foreground whitespace-pre-wrap leading-relaxed">
                  {renderedUserPrompt || "（模板内容为空）"}
                </div>
              </div>

              {/* 试跑按钮 */}
              <Button
                onClick={handleRunSandboxTest}
                disabled={testRunning}
                className="w-full flex items-center justify-center gap-2 text-ui-body shadow-xs"
              >
                <Play className={`size-4 ${testRunning ? "animate-spin" : ""}`} />
                {testRunning ? "模型正在推理生成中…" : "立即单测试跑 (Test Run)"}
              </Button>

              {/* 执行输出终端 */}
              {testResult ? (
                <Card className={`border ${testResult.ok ? "border-border bg-card" : "border-destructive/30 bg-destructive/5"}`}>
                  <CardHeader className="p-3 pb-2">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <Cpu className="size-3.5 text-primary" />
                        <span className="text-ui-label font-medium text-foreground">{testResult.model}</span>
                      </div>
                      <Badge variant={testResult.ok ? "success" : "destructive"} size="sm">
                        {testResult.duration_ms} ms
                      </Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="p-3 pt-0">
                    <div className={`max-h-64 overflow-y-auto rounded-lg p-3 font-mono text-ui-label whitespace-pre-wrap leading-relaxed ${
                      testResult.ok ? "bg-muted/30 text-foreground" : "text-destructive"
                    }`}>
                      {testResult.output}
                    </div>
                  </CardContent>
                </Card>
              ) : null}
            </ScrollArea>
          </aside>
        ) : null}
        </div>
      )}
    </div>
  )
}
