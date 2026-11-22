"use client"

import * as React from "react"
import { cn } from "@/lib/utils"

export interface BubbleProps extends React.HTMLAttributes<HTMLDivElement> {
  align?: "start" | "end"
  variant?: "default" | "muted" | "primary"
}

export function Bubble({
  className,
  align = "start",
  variant = "default",
  children,
  ...props
}: BubbleProps) {
  return (
    <div
      data-slot="bubble"
      data-align={align}
      className={cn(
        "rounded-2xl px-4 py-2.5 text-sm transition-colors",
        variant === "default" && "bg-card border border-border/80 text-foreground",
        variant === "muted" && "bg-neutral-100 dark:bg-neutral-800 border border-neutral-200/60 dark:border-neutral-700/60 text-foreground",
        variant === "primary" && "bg-primary text-primary-foreground",
        align === "end" && "rounded-br-sm",
        align === "start" && "rounded-bl-sm",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  )
}

export function BubbleContent({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      data-slot="bubble-content"
      className={cn("whitespace-pre-wrap break-words", className)}
      {...props}
    >
      {children}
    </div>
  )
}
