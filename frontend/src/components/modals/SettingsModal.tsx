import * as React from "react"
import {
  Check,
  ChevronDown,
  Cpu,
  Image as ImageIcon,
  KeyRound,
  Moon,
  Monitor,
  RefreshCw,
  Sliders,
  Sun,
  SunMoon,
} from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { useTheme, type Theme } from "@/components/theme-provider"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { Switch } from "@/components/ui/switch"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { api } from "@/api/actions"
import { isLLMRequestCancelled } from "@/api/llmCancellation"
import { useLLMOperation } from "@/hooks/useLLMOperation"
import { LLMCancelControl } from "@/components/common/LLMCancelControl"
import { toast } from "@/components/ui/sonner"

/** 设置响应信封：后端字段在 openapi 契约里均为可选宽松值，这里按前端消费面收窄。 */
interface SettingsCfg {
  provider?: string
  base_url?: string
  api_base?: string
  model?: string
  models?: { text?: string; script?: string; reasoning?: string; image?: string }
  script_reasoning_effort?: string
  reasoning_profile?: string
  reasoning_wire?: string
  has_api_key?: unknown
  has_image_api_key?: unknown
  image_api_base?: string
  image_api_format?: string
  image_size_mode?: string
  image_resolution?: string
  image_size?: string
  image_quality?: string
  image_stream?: boolean
  image_partial_images?: number | string
  disable_image_model?: boolean
  comfy_url?: string
  comfyui?: {
    workflow?: Record<string, unknown>
    prompt_node?: string
    image_nodes?: unknown
  }
}

interface SettingsModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  projectPath?: string
  projectName?: string
}

const PROVIDERS = [
  { value: "siliconflow", label: "硅基流动 SiliconFlow" },
  { value: "deepseek", label: "DeepSeek 官方 API" },
  { value: "zhipu", label: "智谱 AI GLM-4" },
  { value: "dashscope", label: "阿里百炼 Qwen" },
  { value: "custom", label: "自定义 OpenAI 兼容" },
]

function AdvancedSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className="group rounded-lg border border-border/60 bg-muted/15">
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-ui-label font-medium text-muted-foreground">
        <ChevronDown className="size-3.5 transition-transform group-open:rotate-180" />
        {title}
      </summary>
      <div className="space-y-4 border-t border-border/50 p-3">{children}</div>
    </details>
  )
}

export const SettingsModal: React.FC<SettingsModalProps> = ({
  open,
  onOpenChange,
  projectPath,
  projectName,
}) => {
  const [provider, setProvider] = React.useState("siliconflow")
  const [apiKey, setApiKey] = React.useState("")
  const [hasApiKey, setHasApiKey] = React.useState(false)
  const [baseUrl, setBaseUrl] = React.useState("")
  const [model, setModel] = React.useState("")
  // 剧本链路可单独指定模型：留空沿用 text；要深度推理就填推理模型
  const [scriptModel, setScriptModel] = React.useState("")
  // 剧本思考深度（openai_reasoning_effort）：深度推理模型思考与正文共享输出预算，低档压思考更快出文
  const [scriptReasoningEffort, setScriptReasoningEffort] = React.useState("")
  const [reasoningModel, setReasoningModel] = React.useState("deepseek-ai/DeepSeek-R1")
  const [reasoningProfile, setReasoningProfile] = React.useState<"deep" | "standard" | "auto">("deep")
  // 推理参数风格：auto 自适应；自定义端点认不出时可强制某种线上字段
  const [reasoningWire, setReasoningWire] = React.useState("auto")
  const [imageModel, setImageModel] = React.useState(
    "black-forest-labs/FLUX.1-dev"
  )
  const [imageApiKey, setImageApiKey] = React.useState("")
  const [hasImageApiKey, setHasImageApiKey] = React.useState(false)
  const [imageBaseUrl, setImageBaseUrl] = React.useState("")
  const [imageApiFormat, setImageApiFormat] = React.useState("auto")
  const [imageSizeMode, setImageSizeMode] = React.useState("auto")
  const [imageResolution, setImageResolution] = React.useState("4k")
  const [imageSize, setImageSize] = React.useState("3840x2160")
  const [imageQuality, setImageQuality] = React.useState("auto")
  const [imageStream, setImageStream] = React.useState(true)
  const [imagePartials, setImagePartials] = React.useState("2")
  const [imageEnabled, setImageEnabled] = React.useState(true)
  const [comfyUrl, setComfyUrl] = React.useState("http://127.0.0.1:8188")
  const [comfyWorkflow, setComfyWorkflow] = React.useState("")
  const [comfyPromptNode, setComfyPromptNode] = React.useState("")
  const [comfyImageNodes, setComfyImageNodes] = React.useState("")
  const [testingLLM, setTestingLLM] = React.useState(false)
  const [testingComfy, setTestingComfy] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const llmOperation = useLLMOperation(projectPath || "")
  // 主题三态（浅色 / 深色 / 跟随系统）：即刻生效并写入 localStorage
  const { theme, setTheme } = useTheme()

  const loadSettings = async () => {
    try {
      const res = await api.getSettings(projectPath)
      const cfg = (res.config || res.settings) as unknown as SettingsCfg
      if (res.ok && cfg) {
        const models = cfg.models
        setProvider(cfg.provider || "siliconflow")
        setHasApiKey(Boolean(cfg.has_api_key))
        setApiKey("")
        setBaseUrl(cfg.base_url || cfg.api_base || "")
        setModel(models?.text || cfg.model || "")
        setScriptModel(models?.script || "")
        setScriptReasoningEffort(typeof cfg.script_reasoning_effort === "string" ? cfg.script_reasoning_effort : "")
        setReasoningModel(models?.reasoning || "deepseek-ai/DeepSeek-R1")
        setReasoningProfile(
          cfg.reasoning_profile === "standard"
            ? "standard"
            : cfg.reasoning_profile === "auto"
              ? "auto"
              : "deep",
        )
        setReasoningWire(cfg.reasoning_wire || "auto")
        const img = models?.image || "black-forest-labs/FLUX.1-dev"
        setImageModel(img)
        setHasImageApiKey(Boolean(cfg.has_image_api_key))
        setImageApiKey("")
        setImageBaseUrl(cfg.image_api_base || "")
        setImageApiFormat(cfg.image_api_format || "auto")
        setImageSizeMode(cfg.image_size_mode === "fixed" ? "fixed" : "auto")
        setImageResolution(
          ["1k", "2k", "4k"].includes(cfg.image_resolution ?? "")
            ? (cfg.image_resolution as string)
            : "4k"
        )
        const savedSize = String(cfg.image_size || "").trim()
        setImageSize(
          /^\d{3,5}x\d{3,5}$/.test(savedSize) ? savedSize : "3840x2160"
        )
        setImageQuality(cfg.image_quality || "auto")
        setImageStream(cfg.image_stream !== false)
        setImagePartials(String(cfg.image_partial_images ?? 2))
        setImageEnabled(
          !cfg.disable_image_model &&
            !["", "disabled", "off", "none"].includes(
              img.trim().toLowerCase()
            )
        )
        setComfyUrl(cfg.comfy_url || "http://127.0.0.1:8188")
        const comfy = cfg.comfyui
        const workflow = comfy?.workflow
        setComfyWorkflow(
          workflow && Object.keys(workflow).length > 0
            ? JSON.stringify(workflow, null, 2)
            : ""
        )
        setComfyPromptNode(String(comfy?.prompt_node || ""))
        const imageNodes = comfy?.image_nodes
        setComfyImageNodes(
          Array.isArray(imageNodes)
            ? imageNodes.join(", ")
            : String(imageNodes || "")
        )
      }
    } catch (e) {
      console.warn("获取配置异常:", e)
    }
  }

  React.useEffect(() => {
    if (open) loadSettings()
  }, [open, projectPath])

  const handleTestLLM = async () => {
    setTestingLLM(true)
    toast.info("正在向大模型服务发送探测请求…")
    try {
      const res = await llmOperation.run((request) =>
        api.testLLM(provider, apiKey, baseUrl, model, request),
      )
      if (res.ok) {
        toast.success(
          `连通正常，响应耗时 ${res.latency_ms || res.latency || "280"}ms`
        )
      } else {
        toast.error(`连通失败：${res.error || "API Key 或地址错误"}`)
      }
    } catch (e) {
      if (isLLMRequestCancelled(e)) {
        toast.info(e.message)
        return
      }
      toast.error(`测试异常：${e instanceof Error ? e.message : "网络或接口故障"}`)
    } finally {
      setTestingLLM(false)
    }
  }

  const handleTestComfy = async () => {
    setTestingComfy(true)
    toast.info("正在探测 ComfyUI 端点…")
    try {
      const res = await api.probeComfyUI(comfyUrl)
      if (res.ok) {
        toast.success("ComfyUI 节点连通正常")
      } else {
        toast.error(`无法连通：${res.error || "连接被拒绝"}`)
      }
    } catch (e) {
      toast.error(`探测异常：${e instanceof Error ? e.message : "网络连接失败"}`)
    } finally {
      setTestingComfy(false)
    }
  }

  const handleSave = async () => {
    const imgModel = imageModel.trim()
    if (imageEnabled && ["", "disabled", "off", "none"].includes(imgModel.toLowerCase())) {
      toast.error("请填写图像模型名称，或在「云端生图」中选择关闭")
      return
    }
    const size = imageSize.trim() || "auto"
    if (
      imageSizeMode === "fixed" &&
      (size === "auto" || !/^\d{3,5}x\d{3,5}$/.test(size))
    ) {
      toast.error("固定尺寸需填 宽x高，例如 3840x2160")
      return
    }
    const sizeMatch = /^(\d{3,5})x(\d{3,5})$/.exec(size)
    if (imageSizeMode === "fixed" && sizeMatch && /gpt-image-2/i.test(imgModel)) {
      const w = Number(sizeMatch[1])
      const h = Number(sizeMatch[2])
      if (
        w % 16 !== 0 ||
        h % 16 !== 0 ||
        Math.max(w, h) > 3840 ||
        w * h > 8294400
      ) {
        toast.error(
          "gpt-image-2 尺寸需宽高为 16 的倍数、最长边 ≤3840、总像素 ≤8.3MP"
        )
        return
      }
    }
    let workflowObject: Record<string, unknown> = {}
    if (comfyWorkflow.trim()) {
      try {
        const parsed = JSON.parse(comfyWorkflow)
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("顶层必须是对象")
        }
        workflowObject = parsed
      } catch (e) {
        toast.error(`ComfyUI 工作流不是合法 workflow_api.json：${e instanceof Error ? e.message : String(e)}`)
        return
      }
    }
    const imageNodeList = comfyImageNodes
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    setSaving(true)
    try {
      const payload: Record<string, unknown> = {
        project: projectPath,
        provider,
        base_url: baseUrl,
        api_base: baseUrl,
        model,
        models: { text: model, script: scriptModel.trim(), image: imgModel, reasoning: reasoningModel.trim() },
        script_reasoning_effort: scriptReasoningEffort,
        reasoning_profile: reasoningProfile,
        reasoning_wire: reasoningWire === "auto" ? "" : reasoningWire,
        image_api_base: imageBaseUrl.trim(),
        image_api_format: imageApiFormat,
        image_size_mode: imageSizeMode,
        image_resolution: imageResolution,
        image_size: size,
        image_quality: imageQuality,
        image_stream: imageStream,
        image_partial_images: Number(imagePartials),
        disable_image_model: !imageEnabled,
        comfy_url: comfyUrl,
        comfyui: {
          enabled: true,
          base_url: comfyUrl,
          workflow: workflowObject,
          prompt_node: comfyPromptNode.trim(),
          image_nodes: imageNodeList,
        },
      }
      if (apiKey && apiKey.trim() && !apiKey.includes("****")) {
        payload.api_key = apiKey.trim()
      }
      if (imageApiKey.trim() && !imageApiKey.includes("****")) {
        payload.image_api_key = imageApiKey.trim()
      }
      const res = await api.saveSettings(payload)
      if (res.ok) {
        toast.success((res.message as string | undefined) || "配置已保存并热生效")
        onOpenChange(false)
      } else {
        toast.error(`保存失败：${res.error || "服务内部错误"}`)
      }
    } catch (e) {
      toast.error(`保存异常：${e instanceof Error ? e.message : "请求失败"}`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl surface-inset">
        <DialogHeader className="pb-1">
          <div className="flex items-center gap-3">
            <div className="bg-primary/10 text-primary flex size-9 shrink-0 items-center justify-center rounded-lg border border-primary/20 shadow-2xs">
              <Sliders className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-ui-title">模型与算力配置</DialogTitle>
              <DialogDescription className="text-ui-label mt-0.5">
                端点、密钥、模型与生图参数全局生效，所有剧目共用，即刻生效无需重启。
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        {/* 界面主题：本地即时生效，不走后端配置；token 层见 index.css 的 .dark */}
        <div className="flex items-center justify-between gap-2 rounded-xl border border-border/60 bg-muted/20 px-4 py-2.5">
          <div className="flex items-center gap-1.5 text-ui-label font-medium text-foreground">
            <SunMoon className="size-3.5 text-muted-foreground" />
            界面主题
          </div>
          <ToggleGroup
            type="single"
            size="sm"
            variant="outline"
            spacing={0}
            value={theme}
            onValueChange={(val) => {
              if (val) setTheme(val as Theme)
            }}
          >
            <ToggleGroupItem value="light" className="h-7 gap-1 px-2.5 text-ui-label">
              <Sun className="size-3" />
              浅色
            </ToggleGroupItem>
            <ToggleGroupItem value="dark" className="h-7 gap-1 px-2.5 text-ui-label">
              <Moon className="size-3" />
              深色
            </ToggleGroupItem>
            <ToggleGroupItem value="system" className="h-7 gap-1 px-2.5 text-ui-label">
              <Monitor className="size-3" />
              跟随系统
            </ToggleGroupItem>
          </ToggleGroup>
        </div>

        <Tabs defaultValue="llm" className="gap-3">
          <TabsList className="grid w-full grid-cols-3">
            <TabsTrigger value="llm" className="gap-1.5 dark:data-[state=active]:bg-secondary">
              <KeyRound className="size-3.5" />
              <span>大模型</span>
            </TabsTrigger>
            <TabsTrigger value="image" className="gap-1.5 dark:data-[state=active]:bg-secondary">
              <ImageIcon className="size-3.5" />
              <span>生图</span>
            </TabsTrigger>
            <TabsTrigger value="render" className="gap-1.5 dark:data-[state=active]:bg-secondary">
              <Cpu className="size-3.5" />
              <span>渲染</span>
            </TabsTrigger>
          </TabsList>

          <div className="max-h-[52vh] overflow-y-auto px-0.5 pt-1">
            <TabsContent value="llm" className="mt-1">
              <FieldGroup className="gap-4">
                <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-4">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field>
                      <FieldLabel htmlFor="provider">API 提供商</FieldLabel>
                      <Select value={provider} onValueChange={setProvider}>
                        <SelectTrigger id="provider" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {PROVIDERS.map((p) => (
                            <SelectItem key={p.value} value={p.value}>
                              {p.label}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="model">模型型号</FieldLabel>
                      <Input
                        id="model"
                        value={model}
                        onChange={(e) => setModel(e.target.value)}
                        placeholder="例如：provider/model-id"
                        className="text-ui-label"
                      />
                    </Field>
                  </div>

                  <Field>
                    <FieldLabel htmlFor="script-model">剧本模型（可选）</FieldLabel>
                    <Input
                      id="script-model"
                      value={scriptModel}
                      onChange={(e) => setScriptModel(e.target.value)}
                      placeholder="留空沿用上面的文本模型；要深度推理请填推理模型"
                      className="text-ui-label"
                    />
                    <FieldDescription>
                      只影响写剧本 / 分镜这类大产出调用；深度推理是否生效由模型能力决定，不支持会在生成时明确提示。
                    </FieldDescription>
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="script-reasoning-effort">剧本思考深度</FieldLabel>
                    <Select value={scriptReasoningEffort || "default"} onValueChange={(value) => setScriptReasoningEffort(value === "default" ? "" : value)}>
                      <SelectTrigger id="script-reasoning-effort" className="w-full"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="default">跟随网关默认</SelectItem>
                        <SelectItem value="low">低 · 更快出文（推荐）</SelectItem>
                        <SelectItem value="medium">中</SelectItem>
                        <SelectItem value="high">高 · 思考更深更慢</SelectItem>
                      </SelectContent>
                    </Select>
                    <FieldDescription>
                      深度推理模型（如 spark-x2.6）的思考与正文共用输出额度：思考越深越慢、越容易顶到上限。写剧本建议「低」。
                    </FieldDescription>
                  </Field>

                  <Field>
                    <FieldLabel htmlFor="api-key">
                      <span>API Key</span>
                      {hasApiKey && (
                        <Badge variant="success" size="sm">
                          已配置
                        </Badge>
                      )}
                    </FieldLabel>
                    <Input
                      id="api-key"
                      type="password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={
                        hasApiKey ? "留空保持不变，输入新密钥覆盖" : "sk-…"
                      }
                      className="text-ui-label"
                    />
                  </Field>

                  <AdvancedSection title="高级端点与兼容参数">
                  <Field>
                    <FieldLabel htmlFor="base-url">自定义 Base URL（可选）</FieldLabel>
                    <Input
                      id="base-url"
                      value={baseUrl}
                      onChange={(e) => setBaseUrl(e.target.value)}
                      placeholder="https://api.siliconflow.cn/v1"
                      className="text-ui-label"
                    />
                    <FieldDescription>留空则使用所选提供商的默认端点。</FieldDescription>
                  </Field>
                  </AdvancedSection>
                </div>

                <AdvancedSection title="章节规划与推理参数">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field>
                      <FieldLabel htmlFor="reasoning-model">章节规划推理模型</FieldLabel>
                      <Input
                        id="reasoning-model"
                        value={reasoningModel}
                        onChange={(event) => setReasoningModel(event.target.value)}
                        placeholder="deepseek-ai/DeepSeek-R1"
                        className="text-ui-label"
                      />
                      <FieldDescription>只用于按章规划原文；模型不可用时保留进度，不自动切换。</FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="reasoning-profile">推理模式</FieldLabel>
                      <Select value={reasoningProfile} onValueChange={(value: "deep" | "standard" | "auto") => setReasoningProfile(value)}>
                        <SelectTrigger id="reasoning-profile" className="w-full"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="auto">跟随模型能力（推荐）</SelectItem>
                          <SelectItem value="deep">深度推理</SelectItem>
                          <SelectItem value="standard">标准（关闭思考）</SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>对写剧本、按章规划等文本调用都生效；模型不支持时会在生成里明确提示，不静默改档。</FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="reasoning-wire">推理参数格式</FieldLabel>
                      <Select value={reasoningWire} onValueChange={setReasoningWire}>
                        <SelectTrigger id="reasoning-wire" className="w-full"><SelectValue /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="auto">自适应（推荐）</SelectItem>
                          <SelectItem value="none">不发送参数</SelectItem>
                          <SelectItem value="thinking">thinking 开关</SelectItem>
                          <SelectItem value="enable_thinking">enable_thinking</SelectItem>
                          <SelectItem value="reasoning_effort">reasoning_effort</SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>自定义 OpenAI 兼容端点认不出模型时会自动不发参数；参数风格特殊时在这里指定，不必改代码。</FieldDescription>
                    </Field>
                  </div>
                </AdvancedSection>

                <div className="inline-flex flex-wrap items-center gap-2 pt-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={handleTestLLM}
                    disabled={testingLLM}
                    className="w-fit gap-1.5 shadow-2xs"
                  >
                    {testingLLM ? (
                      <Spinner className="size-3.5" />
                    ) : (
                      <RefreshCw className="size-3.5" />
                    )}
                    测试连通性
                  </Button>
                  <LLMCancelControl
                    active={llmOperation.active}
                    status={llmOperation.status}
                    statusText={llmOperation.statusText}
                    onCancel={() => void llmOperation.cancel()}
                  />
                </div>
              </FieldGroup>
            </TabsContent>

            <TabsContent value="image" className="mt-1">
              <FieldGroup className="gap-4">
                <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-4">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field>
                      <FieldLabel htmlFor="image-model">模型型号</FieldLabel>
                      <Input
                        id="image-model"
                        value={imageModel}
                        onChange={(e) => setImageModel(e.target.value)}
                        placeholder="black-forest-labs/FLUX.1-dev"
                        className="text-ui-label"
                      />
                      <FieldDescription>
                        OpenAI 兼容网关（如 a6api）填其路由/模型名，模型名即选路参数。
                      </FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="image-mode">云端生图</FieldLabel>
                      {/* 两态布尔用 Switch：状态直接可见，不再收进下拉 */}
                      <div className="flex items-center gap-2.5 pt-1">
                        <Switch
                          id="image-mode"
                          checked={imageEnabled}
                          onCheckedChange={setImageEnabled}
                        />
                        <span className="text-ui-label text-muted-foreground">
                          {imageEnabled ? "启用：调用图像模型出图" : "关闭：仅手动上传"}
                        </span>
                      </div>
                      <FieldDescription>
                        关闭后生图被拒绝，资产图改为拖拽或上传。
                      </FieldDescription>
                    </Field>
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field>
                      <FieldLabel htmlFor="image-api-key">
                        <span>图像 API Key</span>
                        {hasImageApiKey && (
                          <Badge variant="success" size="sm">
                            已单独配置
                          </Badge>
                        )}
                      </FieldLabel>
                      <Input
                        id="image-api-key"
                        type="password"
                        value={imageApiKey}
                        onChange={(e) => setImageApiKey(e.target.value)}
                        placeholder={
                          hasImageApiKey
                            ? "留空保持不变，输入新密钥覆盖"
                            : "留空沿用文本模型 API Key"
                        }
                        className="text-ui-label"
                      />
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="image-base-url">
                        图像 Base URL（可选）
                      </FieldLabel>
                      <Input
                        id="image-base-url"
                        value={imageBaseUrl}
                        onChange={(e) => setImageBaseUrl(e.target.value)}
                        placeholder="https://api.siliconflow.cn/v1"
                        className="text-ui-label"
                      />
                      <FieldDescription>留空则沿用文本模型的 Base URL。</FieldDescription>
                    </Field>
                  </div>

                  <AdvancedSection title="高级图像接口格式">
                  <Field>
                    <FieldLabel htmlFor="image-api-format">接口格式</FieldLabel>
                    <Select
                      value={imageApiFormat}
                      onValueChange={setImageApiFormat}
                    >
                      <SelectTrigger id="image-api-format" className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">自动识别（推荐）</SelectItem>
                        <SelectItem value="openai">OpenAI 兼容</SelectItem>
                        <SelectItem value="siliconflow">硅基流动</SelectItem>
                      </SelectContent>
                    </Select>
                    <FieldDescription>
                      自动识别按端点判断，失败会换另一种格式重试；a6api 等聚合网关选「OpenAI 兼容」。
                    </FieldDescription>
                  </Field>
                  </AdvancedSection>
                </div>

                <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-4">
                  <div className="grid gap-4 sm:grid-cols-3">
                    <Field>
                      <FieldLabel htmlFor="image-size-mode">输出尺寸</FieldLabel>
                      <Select
                        value={imageSizeMode}
                        onValueChange={setImageSizeMode}
                      >
                        <SelectTrigger id="image-size-mode" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="auto">
                            按资产画幅自动（推荐）
                          </SelectItem>
                          <SelectItem value="fixed">
                            固定尺寸（所有资产一致）
                          </SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>
                        {imageSizeMode === "auto"
                          ? "画幅在生成提示词时与大模型返回的比例绑定；未绑定时回退角色 3:4、群像与场景 16:9、道具 1:1。"
                          : "比例不符的资产会被拉伸或裁切，只在网关限制尺寸时使用。"}
                      </FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="image-resolution">分辨率档位</FieldLabel>
                      <Select
                        value={imageResolution}
                        onValueChange={setImageResolution}
                      >
                        <SelectTrigger id="image-resolution" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="1k">1K（长边约 1024）</SelectItem>
                          <SelectItem value="2k">2K（长边约 2048）</SelectItem>
                          <SelectItem value="4k">4K（长边约 3840）</SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>
                        按画幅比例换算宽高；4K 方图会自动压到 2880×2880 以内。
                      </FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="image-quality">画质</FieldLabel>
                      <Select
                        value={imageQuality}
                        onValueChange={setImageQuality}
                      >
                        <SelectTrigger id="image-quality" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="auto">auto（由模型决定）</SelectItem>
                          <SelectItem value="low">low（快、便宜）</SelectItem>
                          <SelectItem value="medium">medium</SelectItem>
                          <SelectItem value="high">high（精细）</SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>
                        仅 OpenAI 兼容格式生效；auto 时不额外传 quality。
                      </FieldDescription>
                    </Field>
                  </div>

                  {imageSizeMode === "fixed" && (
                    <Field>
                      <FieldLabel htmlFor="image-size">固定尺寸</FieldLabel>
                      <Input
                        id="image-size"
                        value={imageSize}
                        onChange={(e) => setImageSize(e.target.value)}
                        placeholder="3840x2160"
                        className="text-ui-label"
                      />
                      <FieldDescription>
                        宽高需为 16 的倍数、最长边 ≤3840、总像素 ≤8.3MP，例如
                        3840x2160。
                      </FieldDescription>
                    </Field>
                  )}

                  <AdvancedSection title="高级流式出图参数">
                  <div className="grid gap-4 sm:grid-cols-2">
                    <Field>
                      <FieldLabel htmlFor="image-stream">流式出图</FieldLabel>
                      <div className="flex items-center gap-2.5 pt-1">
                        <Switch
                          id="image-stream"
                          checked={imageStream}
                          onCheckedChange={setImageStream}
                        />
                        <span className="text-ui-label text-muted-foreground">
                          {imageStream ? "启用：生成中推送预览帧" : "关闭：只在完成后出图"}
                        </span>
                      </div>
                      <FieldDescription>
                        网关不支持流式时会自动回退为普通出图，不会中断。
                      </FieldDescription>
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="image-partials">流式预览帧数</FieldLabel>
                      <Select
                        value={imagePartials}
                        onValueChange={setImagePartials}
                        disabled={!imageStream}
                      >
                        <SelectTrigger id="image-partials" className="w-full">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="0">0（不推送预览帧）</SelectItem>
                          <SelectItem value="1">1 帧</SelectItem>
                          <SelectItem value="2">2 帧（推荐）</SelectItem>
                          <SelectItem value="3">3 帧（更贵）</SelectItem>
                        </SelectContent>
                      </Select>
                      <FieldDescription>
                        OpenAI 每帧预览计入输出 token；0 帧时会等最终图一次返回。
                      </FieldDescription>
                    </Field>
                  </div>
                  </AdvancedSection>
                </div>
              </FieldGroup>
            </TabsContent>

            <TabsContent value="render" className="mt-1">
              <FieldGroup className="gap-4">
                <div className="rounded-xl border border-border/60 bg-muted/20 p-4 space-y-4">
                  <Field>
                    <FieldLabel htmlFor="comfy-url">ComfyUI 服务地址</FieldLabel>
                    <div className="flex gap-2">
                      <Input
                        id="comfy-url"
                        value={comfyUrl}
                        onChange={(e) => setComfyUrl(e.target.value)}
                        placeholder="http://127.0.0.1:8188"
                        className="text-ui-label"
                      />
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={handleTestComfy}
                        disabled={testingComfy}
                        className="shrink-0 gap-1.5 shadow-2xs"
                      >
                        {testingComfy ? (
                          <Spinner className="size-3.5" />
                        ) : (
                          <RefreshCw className="size-3.5" />
                        )}
                        探测
                      </Button>
                    </div>
                    <FieldDescription>
                      支持本地实例或云端 GPU 隧道地址，视频渲染任务会实时显示排队与执行进度。
                    </FieldDescription>
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="comfy-workflow">workflow_api.json</FieldLabel>
                    <Textarea
                      id="comfy-workflow"
                      rows={9}
                      value={comfyWorkflow}
                      onChange={(e) => setComfyWorkflow(e.target.value)}
                      placeholder='粘贴 ComfyUI「保存（API 格式）」导出的 JSON；包含 LoadImage / 提示词 / SaveVideo 节点'
                      className="font-mono text-ui-micro"
                    />
                    <FieldDescription>
                      必须使用 API 格式。参考图会按资产顺序上传到 LoadImage；提示词会写入
                      标题含 prompt/positive 的文本节点。没有 LoadImage 的 workflow 会被拒绝。
                    </FieldDescription>
                  </Field>
                  <AdvancedSection title="高级 ComfyUI 节点映射">
                  <div className="grid grid-cols-2 gap-3">
                    <Field>
                      <FieldLabel htmlFor="comfy-prompt-node">提示词节点 id</FieldLabel>
                      <Input
                        id="comfy-prompt-node"
                        value={comfyPromptNode}
                        onChange={(e) => setComfyPromptNode(e.target.value)}
                        placeholder="如 6（留空自动找）"
                        className="text-ui-label"
                      />
                    </Field>
                    <Field>
                      <FieldLabel htmlFor="comfy-image-nodes">参考图节点 id</FieldLabel>
                      <Input
                        id="comfy-image-nodes"
                        value={comfyImageNodes}
                        onChange={(e) => setComfyImageNodes(e.target.value)}
                        placeholder="如 10, 11（留空自动找 LoadImage）"
                        className="text-ui-label"
                      />
                    </Field>
                  </div>
                  </AdvancedSection>
                </div>
              </FieldGroup>
            </TabsContent>
          </div>
        </Tabs>

        <DialogFooter className="-mx-6 -mb-6 mt-3 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-between items-center">
          <span className="text-muted-foreground truncate text-ui-label">
            保存到：《{projectName || "当前剧目"}》
          </span>
          <div className="flex items-center gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)}>
              取消
            </Button>
            <Button onClick={handleSave} disabled={saving} className="gap-1.5 shadow-xs">
              {saving ? <Spinner className="size-4" /> : <Check className="size-4" />}
              {saving ? "保存中…" : "保存配置"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
