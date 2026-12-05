import * as React from "react"
import { FileText, FolderPlus, Sparkles, Upload } from "lucide-react"
import { useForm } from "react-hook-form"
import { zodResolver } from "@hookform/resolvers/zod"
import { z } from "zod"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { api } from "@/api/actions"
import { toast } from "@/components/ui/sonner"

interface NewDramaModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSuccess: (newPath: string) => void
}

const dramaSchema = z.object({
  name: z.string().trim().min(1, "请输入剧目名称").max(80, "剧目名称最多 80 个字"),
})
type DramaForm = z.infer<typeof dramaSchema>

/**
 * 第一步只建剧目本身：只要一个名字，不再在同一弹窗里粘贴整本小说。
 * 建好后由 App 直接打开这本剧的「原著与章节」页，章节在那边上传。
 */
export const NewDramaModal: React.FC<NewDramaModalProps> = ({
  open,
  onOpenChange,
  onSuccess,
}) => {
  const [creating, setCreating] = React.useState(false)
  const [novelFile, setNovelFile] = React.useState<File | null>(null)
  const [dragging, setDragging] = React.useState(false)
  const fileInputRef = React.useRef<HTMLInputElement>(null)
  const form = useForm<DramaForm>({
    resolver: zodResolver(dramaSchema),
    defaultValues: { name: "" },
  })
  const nameError = form.formState.errors.name

  React.useEffect(() => {
    if (!open) {
      form.reset()
      setNovelFile(null)
      setDragging(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  const acceptFile = (file: File | undefined) => {
    if (!file) return
    if (!/\.(txt|docx|md)$/i.test(file.name)) {
      toast.error("请选择 .txt、.docx 或 .md 小说文件")
      return
    }
    setNovelFile(file)
  }

  const handleCreate = form.handleSubmit(async ({ name }) => {
    setCreating(true)
    toast.info("正在创建剧目…")
    try {
      // 正文先留空：后端允许空正文建剧目，章节稍后在「原著与章节」页上传
      const res = (await api.createDrama({ name, novel_text: "" })) as {
        ok?: boolean
        path?: string
        active_path?: string
        active?: { path?: string }
        message?: string
        error?: string
      }
      const createdPath = res.path || res.active_path || res.active?.path
      if (res.ok && createdPath) {
        if (novelFile) {
          toast.info("剧目已创建，正在导入小说并切分章节…")
          try {
            const uploaded = await api.uploadNovel(novelFile, createdPath, "replace")
            if (!uploaded.ok) throw new Error(uploaded.error || uploaded.message || "小说导入失败")
            const novelText = uploaded.text ?? (await novelFile.text())
            const parsed = await api.parseChapters(novelText, createdPath)
            if (!parsed.ok) throw new Error(parsed.error || "章节切分失败")
            toast.success(res.message || "剧目已创建，小说已导入")
          } catch (error) {
            toast.error(error instanceof Error ? error.message : "小说导入失败，请进入剧目后重试")
          }
        } else {
          toast.success(res.message || "剧目已创建")
        }
        onSuccess(createdPath)
        onOpenChange(false)
        form.reset()
      } else if (res.ok) {
        toast.info("剧目已创建，请在列表中选择")
        onOpenChange(false)
        form.reset()
      } else {
        toast.error(res.error || "创建剧目失败")
      }
    } catch {
      toast.error("请求异常")
    } finally {
      setCreating(false)
    }
  })

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader className="pb-1">
          <div className="flex items-center gap-3">
            <div className="bg-primary/10 text-primary flex size-9 shrink-0 items-center justify-center rounded-lg border border-primary/20 shadow-2xs">
              <FolderPlus className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <DialogTitle className="text-ui-title">新增剧目</DialogTitle>
              <DialogDescription className="text-ui-label mt-0.5">
                填好剧名即可创建，也可以直接带上小说一起导入。
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="rounded-xl border border-border/60 bg-muted/20 p-4 shadow-2xs">
          <FieldGroup className="gap-3">
            <Field>
              <FieldLabel htmlFor="drama-name" className="text-ui-label font-medium">
                剧目名称 <span className="text-destructive-strong">*</span>
              </FieldLabel>
              <Input
                id="drama-name"
                {...form.register("name")}
                placeholder="例如：万道天尊"
                autoFocus
                aria-invalid={nameError ? true : undefined}
                className="text-ui-label mt-1"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !creating) void handleCreate()
                }}
              />
              {nameError ? (
                <p className="text-destructive-strong text-ui-label mt-1">{nameError.message}</p>
              ) : null}
            </Field>
            <Field>
              <FieldLabel className="text-ui-label font-medium">小说文件（可选）</FieldLabel>
              <input
                ref={fileInputRef}
                type="file"
                accept=".txt,.docx,.md"
                className="hidden"
                onChange={(event) => {
                  acceptFile(event.target.files?.[0])
                  event.currentTarget.value = ""
                }}
              />
              <div
                onDragOver={(event) => {
                  event.preventDefault()
                  setDragging(true)
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => {
                  event.preventDefault()
                  setDragging(false)
                  acceptFile(event.dataTransfer.files[0])
                }}
                className={`flex cursor-pointer flex-col items-center gap-1.5 rounded-lg border border-dashed px-3 py-3 text-center ${
                  dragging ? "border-primary bg-primary/5" : "border-border bg-background/60"
                }`}
                role="button"
                tabIndex={0}
                aria-label={novelFile ? `已选择小说 ${novelFile.name}，点击更换` : "选择小说文件"}
                onClick={() => fileInputRef.current?.click()}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault()
                    fileInputRef.current?.click()
                  }
                }}
              >
                {novelFile ? <FileText className="text-primary size-5" /> : <Upload className="text-muted-foreground size-5" />}
                <span className="text-ui-label max-w-full truncate font-medium">
                  {novelFile ? novelFile.name : "拖入小说，或点击选择文件"}
                </span>
                <span className="text-ui-micro text-muted-foreground">支持 .txt / .docx / .md；留空则稍后上传</span>
                {novelFile ? (
                  <span className="text-ui-micro font-medium text-primary">点击更换文件</span>
                ) : null}
              </div>
            </Field>
          </FieldGroup>
        </div>

        <DialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <Button variant="ghost" type="button" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button type="button" onClick={() => void handleCreate()} disabled={creating} className="gap-1.5 shadow-xs">
            {creating ? (
              <Spinner className="size-4" />
            ) : (
              <Sparkles className="size-4" />
            )}
            {creating ? "创建中…" : "创建剧目"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
