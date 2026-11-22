"use client"

import * as React from "react"
import { cn } from "@/lib/utils"

export interface MessageProps extends React.HTMLAttributes<HTMLDivElement> {
  align?: "start" | "end"
}

export function Message({
  className,
  align = "start",
  children,
  ...props
}: MessageProps) {
  return (
    <div
      data-slot="message"
      data-align={align}
      className={cn(
        "flex w-full flex-col gap-2",
        align === "end" ? "items-end" : "items-start",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  )
}

export function MessageContent({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      data-slot="message-content"
      className={cn("flex flex-col gap-2 max-w-full min-w-0", className)}
      {...props}
    >
      {children}
    </div>
  )
}
