"use client";

import type { ReactNode } from "react";
import type { ActionCard, Message } from "@/lib/api";
import { ACTION_STATUS_LABEL, cx, formatDateTime, formatTime, humanize } from "@/lib/format";

type Perspective = "customer" | "operator";

/**
 * The messages of one conversation. In the chat panel the customer's own
 * messages sit on the right; on the dashboard the store's side (agent and
 * operator) sits on the right. Text is always rendered as plain text.
 */
export function MessageList({
  messages,
  perspective,
  renderAction,
}: {
  messages: Message[];
  perspective: Perspective;
  renderAction?: (action: ActionCard, message: Message) => ReactNode;
}) {
  return (
    <ol className="flex flex-col gap-3">
      {messages.map((m) => (
        <li key={m.id}>
          <MessageRow message={m} perspective={perspective} />
          {m.action && renderAction && (
            <div className={cx("mt-2 flex", sideOf(m, perspective) === "right" ? "justify-end" : "justify-start")}>
              <div className="w-full max-w-[85%]">{renderAction(m.action, m)}</div>
            </div>
          )}
        </li>
      ))}
    </ol>
  );
}

function sideOf(message: Message, perspective: Perspective): "left" | "right" | "centre" {
  if (message.role === "system") return "centre";
  const isCustomer = message.role === "customer";
  if (perspective === "customer") return isCustomer ? "right" : "left";
  return isCustomer ? "left" : "right";
}

function labelOf(message: Message, perspective: Perspective): string | null {
  if (perspective === "customer") return message.role === "operator" ? "Support team" : null;
  if (message.role === "customer") return "Customer";
  if (message.role === "agent") return "Shop Assistant";
  if (message.role === "operator") return "You";
  return null;
}

function MessageRow({ message, perspective }: { message: Message; perspective: Perspective }) {
  const side = sideOf(message, perspective);
  if (side === "centre") {
    return (
      <p className="mx-auto max-w-[90%] whitespace-pre-wrap break-words text-center text-xs text-zinc-500">
        {message.text}
      </p>
    );
  }
  const label = labelOf(message, perspective);
  const mine = side === "right";
  const time = perspective === "operator" ? formatDateTime(message.createdAt) : formatTime(message.createdAt);
  return (
    <div className={cx("flex flex-col", mine ? "items-end" : "items-start")}>
      {label && <span className="mb-1 px-1 text-xs font-medium text-zinc-500">{label}</span>}
      <div
        className={cx(
          "max-w-[85%] whitespace-pre-wrap break-words rounded-2xl px-3.5 py-2 text-sm leading-relaxed",
          mine && (perspective === "operator" && message.role === "agent"
            ? "rounded-br-md bg-accent-soft text-zinc-900"
            : "rounded-br-md bg-accent text-white"),
          !mine && (message.role === "operator"
            ? "rounded-bl-md border border-accent/20 bg-accent-soft text-zinc-900"
            : "rounded-bl-md border border-zinc-200 bg-white text-zinc-900"),
        )}
      >
        {message.text}
      </div>
      {time && <span className="mt-1 px-1 text-[11px] text-zinc-400">{time}</span>}
    </div>
  );
}

/** A confirmation card as the operator sees it: what was proposed and where it stands. No buttons. */
export function ReadOnlyActionCard({ action }: { action: ActionCard }) {
  return (
    <div className="rounded-xl border border-zinc-200 bg-zinc-50 px-3.5 py-3 text-sm">
      <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">
        Confirmation card · {humanize(action.kind)}
      </p>
      <p className="mt-1 whitespace-pre-wrap break-words text-zinc-800">{action.summary}</p>
      <p className="mt-2 text-xs text-zinc-600">
        Status: <span className="font-medium text-zinc-800">{ACTION_STATUS_LABEL[action.status] ?? humanize(action.status)}</span>
      </p>
    </div>
  );
}

export function TypingBubble({ label = "Typing" }: { label?: string }) {
  return (
    <div className="flex justify-start" role="status" aria-label={label}>
      <div className="flex items-center gap-1 rounded-2xl rounded-bl-md border border-zinc-200 bg-white px-3.5 py-3">
        {[0, 1, 2].map((i) => (
          <span
            key={i}
            className="typing-dot h-1.5 w-1.5 rounded-full bg-zinc-500"
            style={{ animationDelay: `${i * 0.15}s` }}
          />
        ))}
      </div>
    </div>
  );
}
