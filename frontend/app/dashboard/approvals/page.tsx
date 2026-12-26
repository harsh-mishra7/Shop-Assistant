"use client";

import { useState } from "react";
import Link from "next/link";
import { errorMessage, operatorApi } from "@/lib/api";
import type { Approval, ConvDetail } from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { MessageList, ReadOnlyActionCard } from "@/components/chat";
import { Alert, Badge, Button, Card, EmptyState, LoadingLine, PageHeader, TextAreaField } from "@/components/ui";
import { formatDateTime, formatMoney, humanize } from "@/lib/format";

type Outcome = { id: string; title: string; message: string; tone: "success" | "warning" | "info" };

function toneFor(status: string): Outcome["tone"] {
  if (/fail|error|block|denied|stale|not_|unable/i.test(status)) return "warning";
  if (/^(executed|approved|rejected|done)$/i.test(status)) return "success";
  return "info";
}

export default function ApprovalsPage() {
  const { data, error, loading, reload, hold } = usePoll("approvals", () => operatorApi.approvals(), 10_000);
  const [outcomes, setOutcomes] = useState<Outcome[]>([]);
  // Requests decided here stay hidden until the list has been loaded again.
  const [decided, setDecided] = useState<{ id: string; listAtTheTime: unknown }[]>([]);

  const approvals = (data?.approvals ?? []).filter(
    (a) => !decided.some((d) => d.id === a.id && d.listAtTheTime === data),
  );

  function onDecided(approval: Approval, verb: "Approved" | "Rejected", status: string, message: string) {
    hold();
    setDecided((list) => [...list.filter((d) => d.listAtTheTime === data), { id: approval.id, listAtTheTime: data }]);
    setOutcomes((list) => [
      {
        id: approval.id,
        title: `You ${verb.toLowerCase()} the ${humanize(approval.kind).toLowerCase()} for order ${approval.orderId}`,
        message,
        tone: toneFor(status),
      },
      ...list,
    ]);
    reload();
  }

  return (
    <>
      <PageHeader
        title="Approvals"
        description="Requests Shop Assistant may not decide alone, oldest first. Each one is checked again against the order as it is now when you approve."
      />

      {outcomes.length > 0 && (
        <div className="mb-6 space-y-2">
          {outcomes.map((o) => (
            <Alert key={o.id} tone={o.tone}>
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="font-medium">{o.title}</p>
                  <p className="mt-0.5 whitespace-pre-wrap">{o.message}</p>
                </div>
                <button
                  type="button"
                  className="shrink-0 text-xs font-medium underline"
                  onClick={() => setOutcomes((list) => list.filter((x) => x.id !== o.id))}
                >
                  Dismiss
                </button>
              </div>
            </Alert>
          ))}
        </div>
      )}

      {error && <Alert className="mb-4">{error}</Alert>}
      {loading && <LoadingLine>Loading requests…</LoadingLine>}

      {data && approvals.length === 0 && (
        <EmptyState title="Nothing is waiting for you">
          When a customer confirms a request that needs your approval, it appears here. This list refreshes by itself.
        </EmptyState>
      )}

      <ul className="space-y-4">
        {approvals.map((approval) => (
          <li key={approval.id}>
            <ApprovalCard approval={approval} onDecided={onDecided} />
          </li>
        ))}
      </ul>
    </>
  );
}

function ApprovalCard({
  approval,
  onDecided,
}: {
  approval: Approval;
  onDecided: (approval: Approval, verb: "Approved" | "Rejected", status: string, message: string) => void;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showChat, setShowChat] = useState(false);

  async function decide(choice: "approve" | "reject") {
    if (busy) return;
    setBusy(choice);
    setError(null);
    try {
      const res =
        choice === "approve"
          ? await operatorApi.approve(approval.id, note.trim())
          : await operatorApi.reject(approval.id, note.trim());
      onDecided(
        approval,
        choice === "approve" ? "Approved" : "Rejected",
        res?.status ?? "",
        res?.message || (choice === "approve" ? "The request was approved." : "The request was rejected."),
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-zinc-900">
            {humanize(approval.kind)}
            {approval.amount !== null && approval.amount !== undefined && (
              <> of {formatMoney(approval.amount, approval.currency)}</>
            )}{" "}
            · order {approval.orderId}
          </h2>
          <p className="mt-0.5 text-sm text-zinc-600">{approval.summary}</p>
        </div>
        <Badge tone="warning">Waiting since {formatDateTime(approval.createdAt)}</Badge>
      </div>

      <dl className="mt-4 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <Detail term="Customer">
          {approval.customerName ?? "Name not known"}
          <span className="block text-xs text-zinc-500">ID {approval.customerId}</span>
        </Detail>
        <Detail term="Order">{approval.orderId}</Detail>
        <Detail term="Amount">
          {approval.amount !== null && approval.amount !== undefined
            ? formatMoney(approval.amount, approval.currency)
            : "No amount"}
        </Detail>
        <Detail term="Customer's reason">{approval.reason ? humanize(approval.reason) : "None given"}</Detail>
      </dl>

      <p className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">
        <span className="font-medium">Why it needs you:</span> {approval.approvalReason}
      </p>

      <div className="mt-4">
        <button
          type="button"
          aria-expanded={showChat}
          onClick={() => setShowChat((v) => !v)}
          className="rounded text-sm font-medium text-accent hover:underline"
        >
          {showChat ? "Hide the chat" : "Show the full chat"}
        </button>
        {showChat && <ChatPreview conversationId={approval.conversationId} />}
      </div>

      <div className="mt-4 border-t border-zinc-100 pt-4">
        <TextAreaField
          label="Note to the customer (optional)"
          rows={2}
          maxLength={1000}
          value={note}
          onChange={setNote}
          hint="Shown to the customer in the chat together with your decision."
        />
        {error && <Alert className="mt-3">{error}</Alert>}
        <div className="mt-3 flex flex-wrap gap-2">
          <Button onClick={() => void decide("approve")} loading={busy === "approve"} disabled={busy !== null}>
            Approve
          </Button>
          <Button variant="danger" onClick={() => void decide("reject")} loading={busy === "reject"} disabled={busy !== null}>
            Reject
          </Button>
        </div>
      </div>
    </Card>
  );
}

function Detail({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase tracking-wide text-zinc-500">{term}</dt>
      <dd className="mt-0.5 break-words text-zinc-900">{children}</dd>
    </div>
  );
}

function ChatPreview({ conversationId }: { conversationId: string }) {
  const { data, error, loading } = usePoll<ConvDetail>(
    `approval-chat:${conversationId}`,
    () => operatorApi.conversation(conversationId),
    10_000,
  );
  return (
    <div className="mt-3 rounded-lg border border-zinc-200 bg-zinc-50 p-3">
      {loading && <LoadingLine>Loading the chat…</LoadingLine>}
      {error && !data && <Alert>{error}</Alert>}
      {data && (
        <>
          {data.messages.length === 0 ? (
            <p className="text-sm text-zinc-500">This chat has no messages.</p>
          ) : (
            <div className="max-h-96 overflow-y-auto pr-1">
              <MessageList
                messages={data.messages}
                perspective="operator"
                renderAction={(action) => <ReadOnlyActionCard action={action} />}
              />
            </div>
          )}
          <p className="mt-3 text-right">
            <Link href={`/dashboard/conversations/${encodeURIComponent(conversationId)}`} className="text-sm font-medium text-accent hover:underline">
              Open this conversation
            </Link>
          </p>
        </>
      )}
    </div>
  );
}
