import { SEGMENT_NOTICE_TITLES, splitSegmentNotices } from "@/lib/videoModel"

export function SystemNoticeList({
  warnings,
  title = "校验与待处理项",
}: {
  warnings: readonly string[]
  title?: string
}) {
  if (!warnings || warnings.length === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5 rounded-md border border-border bg-muted/30 p-2.5">
      <p className="text-ui-label font-medium text-muted-foreground">{title}</p>
      {warnings.map((warning, index) => (
        <p key={index} className="text-ui-label min-w-0 break-words text-muted-foreground">
          {`· ${warning}`}
        </p>
      ))}
    </div>
  )
}

function SegmentNoticeGroup({ title, items }: { title: string; items: readonly string[] }) {
  if (!items || items.length === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-0.5">
      <p className="text-ui-label font-medium text-muted-foreground">{title}</p>
      {items.map((item, index) => (
        <p key={index} className="text-ui-label min-w-0 break-words text-muted-foreground">
          {`· ${item}`}
        </p>
      ))}
    </div>
  )
}

export function SegmentNoticeBlock({
  notices,
}: {
  notices: { readonly warnings: readonly string[]; readonly errors: readonly string[] }
}) {
  if (!notices) return null
  const groups = splitSegmentNotices({
    warnings: [...notices.warnings],
    errors: [...notices.errors],
  })
  const total = groups.mustSplit.length + groups.tooShort.length + groups.tooFragmentary.length
  if (total === 0) return null
  return (
    <div className="flex w-full min-w-0 flex-col gap-1 rounded-md border border-border bg-muted/30 p-2.5">
      <p className="text-ui-label font-medium text-muted-foreground">段长提醒 · 按当前出片模型</p>
      <SegmentNoticeGroup title={SEGMENT_NOTICE_TITLES.mustSplit} items={groups.mustSplit} />
      <SegmentNoticeGroup title={SEGMENT_NOTICE_TITLES.tooShort} items={groups.tooShort} />
      <SegmentNoticeGroup
        title={SEGMENT_NOTICE_TITLES.tooFragmentary}
        items={groups.tooFragmentary}
      />
    </div>
  )
}
