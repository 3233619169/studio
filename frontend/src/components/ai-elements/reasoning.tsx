"use client";

import { useControllableState } from "@radix-ui/react-use-controllable-state";
import { CircleCheckIcon, LoaderCircleIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { createContext, memo, useContext, useEffect, useState } from "react";
import { Streamdown } from "streamdown";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";

/**
 * 官方 AI Elements Reasoning（ui.shadcn.com/docs/ai-elements/radix/reasoning.md）：
 * 建在 Trace 原语上。开合走官方 `open ?? running` 语义——
 * 用户没碰过就跟随着流式状态（思考时展开、结束即收起），一旦点过就归用户（?? 短路），
 * 不再需要组件内部的定时器 / isControlled 旁路 / hasAutoClosed 机关。
 * 导出名与 props 与旧版 AI SDK Elements wrapper 完全一致，调用方无需改动。
 */

type ReasoningContextValue = {
  isStreaming: boolean;
  isOpen: boolean;
  setIsOpen: (open: boolean) => void;
  duration: number | undefined;
};

const ReasoningContext = createContext<ReasoningContextValue | null>(null);

export const useReasoning = () => {
  const context = useContext(ReasoningContext);
  if (!context) {
    throw new Error("Reasoning components must be used within Reasoning");
  }
  return context;
};

export type ReasoningProps = ComponentProps<typeof Trace> & {
  isStreaming?: boolean;
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  duration?: number;
};

const MS_IN_S = 1000;

export const Reasoning = memo(
  ({
    className,
    isStreaming = false,
    open,
    defaultOpen = true,
    onOpenChange,
    duration: durationProp,
    children,
    ...props
  }: ReasoningProps) => {
    const [duration, setDuration] = useControllableState({
      prop: durationProp,
      defaultProp: undefined,
    });

    // undefined = 用户还没碰过开合
    const [userOpen, setUserOpen] = useState<boolean | undefined>(undefined);

    // 官方口径：reasoning 计时应在服务端测量后随消息元数据下发；
    // 调用方没传 duration 且后端暂未下发时，这里兜底计时，只为触发器文案服务。
    const [startTime, setStartTime] = useState<number | null>(null);
    useEffect(() => {
      if (isStreaming) {
        if (startTime === null) {
          setStartTime(Date.now());
        }
      } else if (startTime !== null) {
        setDuration(Math.ceil((Date.now() - startTime) / MS_IN_S));
        setStartTime(null);
      }
    }, [isStreaming, startTime, setDuration]);

    const isOpen = open ?? (userOpen ?? (defaultOpen ? isStreaming : false));

    const handleOpenChange = (next: boolean) => {
      setUserOpen(next);
      onOpenChange?.(next);
    };

    return (
      <ReasoningContext.Provider
        value={{ isStreaming, isOpen, setIsOpen: handleOpenChange, duration }}
      >
        <Trace className={className} {...props}>
          <TraceCollapsible open={isOpen} onOpenChange={handleOpenChange}>
            {children}
          </TraceCollapsible>
        </Trace>
      </ReasoningContext.Provider>
    );
  }
);

export type ReasoningTriggerProps = ComponentProps<
  typeof TraceCollapsibleTrigger
> & {
  getThinkingMessage?: (isStreaming: boolean, duration?: number) => ReactNode;
};

const defaultGetThinkingMessage = (isStreaming: boolean, duration?: number) => {
  if (isStreaming) {
    return "正在思考";
  }
  if (duration === undefined) {
    return "思考完成";
  }
  return `思考完成 · ${duration}s`;
};

export const ReasoningTrigger = memo(
  ({
    className,
    children,
    getThinkingMessage = defaultGetThinkingMessage,
    ...props
  }: ReasoningTriggerProps) => {
    const { isStreaming, duration } = useReasoning();

    return (
      <TraceCollapsibleTrigger className={className} {...props}>
        {children ?? (
          <TraceLine status={isStreaming ? "running" : undefined}>
            <TraceIcon>
              {isStreaming ? (
                <LoaderCircleIcon className="animate-spin" />
              ) : (
                <CircleCheckIcon />
              )}
            </TraceIcon>
            <TraceTitle>{getThinkingMessage(isStreaming, duration)}</TraceTitle>
          </TraceLine>
        )}
      </TraceCollapsibleTrigger>
    );
  }
);

export type ReasoningContentProps = Omit<
  ComponentProps<typeof TraceCollapsibleContent>,
  "children"
> & {
  children: string;
};

export const ReasoningContent = memo(
  ({ className, children, ...props }: ReasoningContentProps) => (
    <TraceCollapsibleContent className={className} {...props}>
      <Streamdown>{children}</Streamdown>
    </TraceCollapsibleContent>
  )
);

Reasoning.displayName = "Reasoning";
ReasoningTrigger.displayName = "ReasoningTrigger";
ReasoningContent.displayName = "ReasoningContent";
