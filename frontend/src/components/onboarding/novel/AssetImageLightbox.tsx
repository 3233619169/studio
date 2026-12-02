import * as React from "react"
import { Minus, Plus, RotateCcw } from "lucide-react"
import { TransformComponent, TransformWrapper, useControls } from "react-zoom-pan-pinch"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { cn } from "@/lib/utils"

export interface AssetImageLightboxPayload {
  url: string
  name: string
  subtitle?: string
}

interface AssetImageLightboxProps {
  open: boolean
  payload: AssetImageLightboxPayload | null
  onOpenChange: (open: boolean) => void
}

const MIN_ZOOM = 1
const MAX_ZOOM = 4
const ZOOM_STEP = 0.5

function AssetImageLightboxViewport({
  payload,
  scale,
}: {
  payload: AssetImageLightboxPayload
  scale: number
}) {
  const { zoomIn, zoomOut, resetTransform, instance } = useControls()

  React.useEffect(() => {
    const handleWheel = (event: WheelEvent) => {
      const target = event.target
      if (!(target instanceof Element) || !target.closest("[data-asset-lightbox]")) return
      if (instance.wrapperComponent?.contains(target)) return
      event.preventDefault()
      event.stopPropagation()
      if (event.deltaY < 0) void zoomIn(0.2, 0)
      else if (event.deltaY > 0) void zoomOut(0.2, 0)
    }
    document.addEventListener("wheel", handleWheel, { passive: false, capture: true })
    return () => document.removeEventListener("wheel", handleWheel, { capture: true })
  }, [instance, zoomIn, zoomOut])

  return (
    <>
      <TransformComponent
        wrapperClass="react-transform-wrapper min-h-0 w-full flex-1 overflow-hidden bg-stage"
        contentClass="react-transform-component flex h-fit w-fit items-center justify-center"
        wrapperProps={{
          tabIndex: 0,
          "aria-label": "图片缩放预览区域",
        }}
      >
        <img
          src={payload.url}
          alt={payload.name}
          draggable={false}
          onDragStart={(event) => event.preventDefault()}
          className={cn(
            "block max-h-[calc(100vh-12rem)] max-w-[calc(100vw-4rem)] select-none object-contain",
            scale > MIN_ZOOM ? "cursor-grab active:cursor-grabbing" : "cursor-zoom-in",
          )}
        />
      </TransformComponent>
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-border bg-card px-4 py-2">
        <p className="text-ui-micro text-muted-foreground">双击缩放 · 滚轮缩放 · 放大后拖拽</p>
        <div role="group" aria-label="图片缩放控制" className="flex items-center gap-1">
          <Button
            type="button"
            size="icon-xs"
            variant="ghost"
            aria-label="缩小图片"
            disabled={scale <= MIN_ZOOM}
            onClick={() => void zoomOut(ZOOM_STEP, 150)}
            className="size-7"
          >
            <Minus />
          </Button>
          <span aria-live="polite" className="w-12 text-center font-mono text-ui-micro tabular-nums text-foreground">
            {`${Math.round(scale * 100)}%`}
          </span>
          <Button
            type="button"
            size="icon-xs"
            variant="ghost"
            aria-label="放大图片"
            disabled={scale >= MAX_ZOOM}
            onClick={() => void zoomIn(ZOOM_STEP, 150)}
            className="size-7"
          >
            <Plus />
          </Button>
          <Button
            type="button"
            size="icon-xs"
            variant="ghost"
            aria-label="重置缩放"
            disabled={scale <= MIN_ZOOM}
            onClick={() => void resetTransform(0)}
            className="ml-1 size-7"
          >
            <RotateCcw />
          </Button>
        </div>
      </div>
    </>
  )
}

function AssetImageLightboxViewer({ payload }: { payload: AssetImageLightboxPayload }) {
  const [scale, setScale] = React.useState(MIN_ZOOM)

  return (
    <TransformWrapper
      initialScale={MIN_ZOOM}
      minScale={MIN_ZOOM}
      maxScale={MAX_ZOOM}
      limitToBounds
      centerOnInit
      centerZoomedOut
      fitOnInit="contain"
      panning={{ velocityDisabled: true }}
      autoAlignment={{ disabled: true }}
      wheel={{ step: 0.0015 }}
      doubleClick={{ mode: "toggle", step: ZOOM_STEP, animationTime: 150 }}
      keyboard={{ panStep: 48, zoomStep: ZOOM_STEP }}
      onTransform={(_, state) => setScale(state.scale)}
    >
      <AssetImageLightboxViewport payload={payload} scale={scale} />
    </TransformWrapper>
  )
}

export function AssetImageLightbox({ open, payload, onOpenChange }: AssetImageLightboxProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-asset-lightbox className="flex max-h-[calc(100vh-2rem)] w-[calc(100vw-2rem)] max-w-[1400px] flex-col overflow-hidden p-0 sm:max-w-[1400px]">
        {payload ? (
          <>
            <div className="flex shrink-0 items-center justify-between gap-3 border-b border-border bg-card px-4 py-3 pr-14">
              <DialogTitle className="min-w-0 truncate text-ui-heading font-semibold">
                {payload.name}
              </DialogTitle>
              {payload.subtitle ? (
                <span className="shrink-0 rounded-md bg-secondary px-2 py-0.5 text-ui-micro text-body-ink">
                  {payload.subtitle}
                </span>
              ) : null}
            </div>
            <DialogDescription className="sr-only">
              双击或滚轮缩放图片，放大后拖拽平移；按 Esc 关闭预览。
            </DialogDescription>
            <AssetImageLightboxViewer key={payload.url} payload={payload} />
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
