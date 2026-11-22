import * as React from "react"
import { FolderPlus, Sparkles } from "lucide-react"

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
import { api } from "@/api/client"
import { toast } from "sonner"

interface NewDramaModalProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSuccess: (newPath: string) => void
}

/**
 * 第一步只建剧目本身：只要一个名字，不再在同一弹窗里粘贴整本小说。
 * 建好后由 App 直接打开这本剧的「原著与分集」页，章节在那边上传。
 */
export const NewDramaModal: React.FC<NewDramaModalProps> = ({
  open,
  onOpenChange,
  onSuccess,
}) => {
  const [name, setName] = React.useState("")
  const [creating, setCreating] = React.useState(false)

  const handleCreate = async () => {
    if (!name.trim()) {
      toast.error("请输入剧目名称")
      return
    }
    setCreating(true)
    toast.info("正在创建剧目…")
    try {
      // 正文先留空：后端允许空正文建剧目，章节稍后在「原著与分集」页上传
      const res = await api.createDrama({
        name: name.trim(),
        novel_text: "",
      })
      if (res.ok) {
        toast.success(res.message || "剧目已创建")
        onSuccess(res.active_path)
        onOpenChange(false)
        setName("")
      } else {
        toast.error(res.error || "创建剧目失败")
      }
    } catch {
      toast.error("请求异常")
    } finally {
      setCreating(false)
    }
  }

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
                先建一本剧，建好后直接进去上传小说章节。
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
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：万道天尊"
                autoFocus
                className="text-ui-label mt-1"
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !creating && name.trim()) {
                    void handleCreate()
                  }
                }}
              />
            </Field>
          </FieldGroup>
        </div>

        <DialogFooter className="-mx-6 -mb-6 mt-2 border-t border-border/60 bg-muted/20 px-6 py-3.5 rounded-b-2xl sm:justify-end items-center gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          <Button onClick={handleCreate} disabled={creating} className="gap-1.5 shadow-xs">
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