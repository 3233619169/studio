import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cn } from "@/lib/utils"

export interface TypographyProps extends React.HTMLAttributes<HTMLElement> {
  asChild?: boolean
}

const TypographyH1 = React.forwardRef<HTMLHeadingElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "h1"
    return (
      <Comp
        ref={ref}
        data-slot="typography-h1"
        className={cn(
          "scroll-m-20 text-4xl font-extrabold tracking-tight lg:text-5xl text-foreground",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyH1.displayName = "TypographyH1"

const TypographyH2 = React.forwardRef<HTMLHeadingElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "h2"
    return (
      <Comp
        ref={ref}
        data-slot="typography-h2"
        className={cn(
          "scroll-m-20 border-b border-border/60 pb-2 text-3xl font-semibold tracking-tight first:mt-0 text-foreground",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyH2.displayName = "TypographyH2"

const TypographyH3 = React.forwardRef<HTMLHeadingElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "h3"
    return (
      <Comp
        ref={ref}
        data-slot="typography-h3"
        className={cn(
          "scroll-m-20 text-2xl font-semibold tracking-tight text-foreground",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyH3.displayName = "TypographyH3"

const TypographyH4 = React.forwardRef<HTMLHeadingElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "h4"
    return (
      <Comp
        ref={ref}
        data-slot="typography-h4"
        className={cn(
          "scroll-m-20 text-xl font-semibold tracking-tight text-foreground",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyH4.displayName = "TypographyH4"

const TypographyP = React.forwardRef<HTMLParagraphElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "p"
    return (
      <Comp
        ref={ref}
        data-slot="typography-p"
        className={cn("leading-7 [&:not(:first-child)]:mt-6 text-foreground", className)}
        {...props}
      />
    )
  }
)
TypographyP.displayName = "TypographyP"

const TypographyBlockquote = React.forwardRef<HTMLQuoteElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "blockquote"
    return (
      <Comp
        ref={ref}
        data-slot="typography-blockquote"
        className={cn(
          "mt-6 border-l-2 border-border/80 pl-6 italic text-muted-foreground",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyBlockquote.displayName = "TypographyBlockquote"

const TypographyLead = React.forwardRef<HTMLParagraphElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "p"
    return (
      <Comp
        ref={ref}
        data-slot="typography-lead"
        className={cn("text-xl text-muted-foreground leading-relaxed", className)}
        {...props}
      />
    )
  }
)
TypographyLead.displayName = "TypographyLead"

const TypographyLarge = React.forwardRef<HTMLDivElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "div"
    return (
      <Comp
        ref={ref}
        data-slot="typography-large"
        className={cn("text-lg font-semibold text-foreground", className)}
        {...props}
      />
    )
  }
)
TypographyLarge.displayName = "TypographyLarge"

const TypographySmall = React.forwardRef<HTMLElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "small"
    return (
      <Comp
        ref={ref}
        data-slot="typography-small"
        className={cn("text-sm font-medium leading-none text-foreground", className)}
        {...props}
      />
    )
  }
)
TypographySmall.displayName = "TypographySmall"

const TypographyMuted = React.forwardRef<HTMLParagraphElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "p"
    return (
      <Comp
        ref={ref}
        data-slot="typography-muted"
        className={cn("text-sm text-muted-foreground", className)}
        {...props}
      />
    )
  }
)
TypographyMuted.displayName = "TypographyMuted"

const TypographyInlineCode = React.forwardRef<HTMLElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "code"
    return (
      <Comp
        ref={ref}
        data-slot="typography-code"
        className={cn(
          "relative rounded-md bg-muted px-[0.35rem] py-[0.2rem] font-mono text-sm font-semibold text-foreground border border-border/40",
          className
        )}
        {...props}
      />
    )
  }
)
TypographyInlineCode.displayName = "TypographyInlineCode"

const TypographyList = React.forwardRef<HTMLUListElement, TypographyProps>(
  ({ className, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : "ul"
    return (
      <Comp
        ref={ref}
        data-slot="typography-list"
        className={cn("my-6 ml-6 list-disc [&>li]:mt-2 text-foreground", className)}
        {...props}
      />
    )
  }
)
TypographyList.displayName = "TypographyList"

export const Typography = {
  H1: TypographyH1,
  H2: TypographyH2,
  H3: TypographyH3,
  H4: TypographyH4,
  P: TypographyP,
  Blockquote: TypographyBlockquote,
  Lead: TypographyLead,
  Large: TypographyLarge,
  Small: TypographySmall,
  Muted: TypographyMuted,
  Code: TypographyInlineCode,
  List: TypographyList,
}

export {
  TypographyH1,
  TypographyH2,
  TypographyH3,
  TypographyH4,
  TypographyP,
  TypographyBlockquote,
  TypographyLead,
  TypographyLarge,
  TypographySmall,
  TypographyMuted,
  TypographyInlineCode,
  TypographyList,
}
