"use client"

import * as React from "react"
import { cn } from "@/lib/utils"

export interface CodeBlockProps extends React.HTMLAttributes<HTMLDivElement> {
  size?: "sm" | "default" | "lg"
  variant?: "default" | "destructive"
}

export function CodeBlock({
  className,
  size = "default",
  variant = "default",
  children,
  ...props
}: CodeBlockProps) {
  return (
    <div
      data-slot="code-block"
      className={cn(
        "rounded-2xl border font-mono text-xs overflow-hidden leading-relaxed",
        variant === "default" && "bg-neutral-50 dark:bg-neutral-900/60 border-neutral-200/70 dark:border-neutral-800 text-neutral-800 dark:text-neutral-200",
        variant === "destructive" && "bg-destructive/10 border-destructive/30 text-destructive",
        size === "sm" && "p-3 text-[11px]",
        size === "default" && "p-3.5 text-xs",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  )
}

export interface CodeBlockContentProps extends React.HTMLAttributes<HTMLPreElement> {
  wrap?: boolean
}

export function CodeBlockContent({
  className,
  wrap = true,
  children,
  ...props
}: CodeBlockContentProps) {
  return (
    <pre
      data-slot="code-block-content"
      className={cn(
        "overflow-x-auto overflow-y-auto font-mono",
        wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre",
        className,
      )}
      {...props}
    >
      {children}
    </pre>
  )
}
