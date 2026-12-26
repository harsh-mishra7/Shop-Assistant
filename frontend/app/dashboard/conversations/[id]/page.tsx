"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { errorMessage, operatorApi } from "@/lib/api";
import type { ConvDetail } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { MessageList, ReadOnlyActionCard } from "@/components/chat";
import { Alert, Badge, Button, Card, ConfirmButton, LoadingLine } from "@/components/ui";
import { ACTION_STATUS_LABEL, CONVERSATION_STATUS_LABEL, formatDateTime, humanize } from "@/lib/format";

export default function ConversationPage() {
  return (
    <Suspense fallback={<LoadingLine />}>
      <ConversationFromUrl />
    </Suspense>
  );
}

function ConversationFromUrl() {
  const params = useParams<{ id: string }>();
  const id = typeof params.id === "string" ? decodeURIComponent(params.id) : "";
  return <ConversationView key={id} id={id} />;
}

const VERIFIED_BY: Record<string, string> = {
  token: "Signed in to the store",
  email_order: "Verified by email and order number",
};

function ConversationView({ id }: { id: string }) {
  const { data, error, loading, setData, hold } = usePoll<ConvDetail>(
    `conversation:${id}`,
    () => operatorApi.conversation(id),
    4000,
  );
  const [reply, setReply] = useState("");
  const [sending, setSending] = useState(false);
  const [closing, setClosing] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const messageCount = data?.messages.length ?? 0;
  useEffect(() => {
    if (messageCount > 0) bottomRef.current?.scrollIntoView({ block: "nearest" });
  }, [messageCount]);

  async function sendReply() {
    const text = reply.trim();
    if (!text || sending || data?.status !== "needs_human") return;
    setSending(true);
    setActionError(null);
    hold();
    try {
      setData(await operatorApi.reply(id, text));
      setReply("");
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setSending(false);
    }
  }

  async function close() {
    if (closing) return;
    setClosing(true);
    setActionError(null);
    hold();
    try {
      setData(await operatorApi.close(id));
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setClosing(false);
    }
  }

  const back = (
    <Link href="/dashboard/conversations" className="text-sm font-medium text-accent hover:underline">
      ← All conversations
    </Link>
  );

  if (!data) {
    return (
      <div className="space-y-4">
        {back}
        {loading && <LoadingLine>Loading the conversation…</LoadingLine>}
        {error && <Alert>{error}</Alert>}
      </div>
    );
  }

  const canReply = data.status === "needs_human";
  const closed = data.status === "closed";

  return (
    <div className="space-y-4">
      {back}

      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-zinc-900">
              {data.customerName ?? (data.customerId ? `Customer ${data.customerId}` : "Visitor (not verified)")}
            </h1>
            <Badge tone={canReply ? "warning" : closed ? "neutral" : "accent"}>
              {CONVERSATION_STATUS_LABEL[data.status] ?? data.status}
            </Badge>
          </div>
          <p className="mt-1 text-sm text-zinc-600">
            {data.customerId ? `Customer ID ${data.customerId} · ` : ""}
            {data.verifiedBy ? (VERIFIED_BY[data.verifiedBy] ?? humanize(data.verifiedBy)) : "Not verified"}
          </p>
        </div>
        {!closed && (
          <ConfirmButton
            label="Close conversation"
            confirmLabel="Close it"
            variant="secondary"
            size="md"
            loading={closing}
            onConfirm={() => void close()}
          />
        )}
      </div>

      {error && <Alert tone="warning">Could not refresh: {error}</Alert>}

      {data.handoffSummary && (
        <Card className="border-amber-200 bg-amber-50 p-4 shadow-none">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-amber-900">Handoff summary from Shop Assistant</h2>
          <p className="mt-1 whitespace-pre-line text-sm text-amber-950">{data.handoffSummary}</p>
        </Card>
      )}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <Card className="flex flex-col">
          <div className="max-h-[60vh] min-h-48 overflow-y-auto bg-zinc-50 p-4" aria-live="polite">
            {data.messages.length === 0 ? (
              <p className="text-sm text-zinc-500">No messages yet.</p>
            ) : (
              <MessageList
                messages={data.messages}
                perspective="operator"
                renderAction={(action) => <ReadOnlyActionCard action={action} />}
              />
            )}
            <div ref={bottomRef} />
          </div>

          <form
            className="border-t border-zinc-200 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              void sendReply();
            }}
          >
            <label htmlFor="operator-reply" className="mb-1.5 block text-sm font-medium text-zinc-800">
              Reply to the customer
            </label>
            <textarea
              id="operator-reply"
              rows={3}
              maxLength={2000}
              value={reply}
              disabled={!canReply || sending}
              onChange={(e) => setReply(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  void sendReply();
                }
              }}
              aria-describedby="operator-reply-hint"
              placeholder={canReply ? "Write your reply…" : ""}
              className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2.5 text-sm text-zinc-900 placeholder:text-zinc-400 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:bg-zinc-100 disabled:text-zinc-500"
            />
            <p id="operator-reply-hint" className="mt-1.5 text-xs text-zinc-500">
              {canReply
                ? "Your message appears in the customer's chat panel, labelled “Support team”. Ctrl+Enter sends."
                : closed
                  ? "This conversation is closed."
                  : "Shop Assistant is handling this chat. You can reply once it has been handed off to a person."}
            </p>
            {actionError && <Alert className="mt-3">{actionError}</Alert>}
            <div className="mt-3 flex justify-end">
              <Button type="submit" loading={sending} disabled={!canReply || reply.trim() === ""}>
                Send reply
              </Button>
            </div>
          </form>
        </Card>

        <Card className="h-fit p-4">
          <h2 className="text-sm font-semibold text-zinc-900">Actions in this chat</h2>
          {(data.actions ?? []).length === 0 ? (
            <p className="mt-2 text-sm text-zinc-500">Shop Assistant has not proposed any change in this chat.</p>
          ) : (
            <ul className="mt-3 space-y-3">
              {data.actions.map((a) => (
                <li key={a.id} className="rounded-lg border border-zinc-200 p-3 text-sm">
                  <p className="font-medium text-zinc-900">
                    {humanize(a.kind)} · {a.orderId}
                  </p>
                  <p className="mt-0.5 break-words text-zinc-600">{a.summary}</p>
                  <p className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-500">
                    <Badge
                      tone={
                        a.status === "executed"
                          ? "success"
                          : a.status === "failed" || a.status === "rejected"
                            ? "danger"
                            : a.status === "pending_approval"
                              ? "warning"
                              : "neutral"
                      }
                    >
                      {ACTION_STATUS_LABEL[a.status] ?? humanize(a.status)}
                    </Badge>
                    {formatDateTime(a.createdAt)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </div>
  );
}
