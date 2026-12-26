"use client";

import { useState } from "react";
import Link from "next/link";
import { operatorApi } from "@/lib/api";
import type { ConvSummary } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { Alert, Badge, Card, EmptyState, LoadingLine, PageHeader } from "@/components/ui";
import { CONVERSATION_STATUS_LABEL, cx, formatDateTime } from "@/lib/format";

type Filter = "all" | "needs_human";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "needs_human", label: "Needs a human" },
];

function StatusBadge({ status }: { status: string }) {
  const tone = status === "needs_human" ? "warning" : status === "open" ? "accent" : "neutral";
  return <Badge tone={tone}>{CONVERSATION_STATUS_LABEL[status] ?? status}</Badge>;
}

export default function ConversationsPage() {
  const [filter, setFilter] = useState<Filter>("all");
  const { data, error, loading } = usePoll(`conversations:${filter}`, () => operatorApi.conversations(filter), 10_000);
  const conversations: ConvSummary[] = data?.conversations ?? [];

  return (
    <>
      <PageHeader
        title="Conversations"
        description="Every chat. You can read any of them and reply in the ones handed off to you."
        actions={
          <div role="group" aria-label="Filter conversations" className="inline-flex rounded-lg border border-zinc-300 bg-white p-0.5">
            {FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                aria-pressed={filter === f.value}
                onClick={() => setFilter(f.value)}
                className={cx(
                  "rounded-md px-3 py-1.5 text-sm font-medium transition-colors",
                  filter === f.value ? "bg-accent text-white" : "text-zinc-600 hover:text-zinc-900",
                )}
              >
                {f.label}
              </button>
            ))}
          </div>
        }
      />

      {error && <Alert className="mb-4">{error}</Alert>}
      {loading && <LoadingLine>Loading conversations…</LoadingLine>}

      {data && conversations.length === 0 && (
        <EmptyState title={filter === "needs_human" ? "No chat is waiting for a person" : "No conversations yet"}>
          {filter === "needs_human"
            ? "Chats that Shop Assistant hands off appear here."
            : "Chats appear here once customers start using the chat button on your site."}
        </EmptyState>
      )}

      {conversations.length > 0 && (
        <Card className="overflow-hidden">
          <ul className="divide-y divide-zinc-100">
            {conversations.map((c) => (
              <li key={c.id}>
                <Link
                  href={`/dashboard/conversations/${encodeURIComponent(c.id)}`}
                  className="block px-4 py-3.5 transition-colors hover:bg-zinc-50 focus-visible:bg-zinc-50 sm:px-5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span className="truncate text-sm font-medium text-zinc-900">
                        {c.customerName ?? (c.customerId ? `Customer ${c.customerId}` : "Visitor (not verified)")}
                      </span>
                      <StatusBadge status={c.status} />
                    </div>
                    <span className="text-xs text-zinc-500">{formatDateTime(c.updatedAt)}</span>
                  </div>
                  {c.status === "needs_human" && c.handoffSummary ? (
                    <p className="mt-1 line-clamp-2 whitespace-pre-line text-sm text-zinc-700">{c.handoffSummary}</p>
                  ) : (
                    <p className="mt-1 truncate text-sm text-zinc-500">{c.lastMessage ?? "No messages yet"}</p>
                  )}
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}
