"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { errorMessage, operatorApi } from "@/lib/api";
import type { Activity } from "@/lib/api";
import { Alert, Button, Card, EmptyState, LoadingLine, PageHeader } from "@/components/ui";
import { formatDateTime } from "@/lib/format";

const PAGE_SIZE = 100;

function compactJson(value: unknown): string {
  if (value === null || value === undefined) return "";
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

export default function ActivityPage() {
  const [entries, setEntries] = useState<Activity[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [round, setRound] = useState(0);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await operatorApi.activity(PAGE_SIZE);
        if (cancelled) return;
        const list = Array.isArray(res.entries) ? res.entries : [];
        setEntries(list);
        setHasMore(list.length >= PAGE_SIZE);
        setError(null);
      } catch (err) {
        if (!cancelled) setError(errorMessage(err));
      } finally {
        if (!cancelled) setRefreshing(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [round]);

  async function loadMore() {
    if (!entries || entries.length === 0 || loadingMore) return;
    setLoadingMore(true);
    setError(null);
    try {
      const res = await operatorApi.activity(PAGE_SIZE, entries[entries.length - 1].id);
      const more = Array.isArray(res.entries) ? res.entries : [];
      setEntries((current) => {
        const seen = new Set((current ?? []).map((e) => e.id));
        return [...(current ?? []), ...more.filter((e) => !seen.has(e.id))];
      });
      setHasMore(more.length >= PAGE_SIZE);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Activity log"
        description="Every action Shop Assistant attempted: what, for whom, which rule allowed or blocked it, and the result. Newest first."
        actions={
          <Button
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => {
              setRefreshing(true);
              setRound((n) => n + 1);
            }}
          >
            Refresh
          </Button>
        }
      />

      {error && <Alert className="mb-4">{error}</Alert>}
      {entries === null && !error && <LoadingLine>Loading the activity log…</LoadingLine>}

      {entries !== null && entries.length === 0 && (
        <EmptyState title="Nothing has happened yet">Each thing Shop Assistant looks up or attempts is recorded here.</EmptyState>
      )}

      {entries !== null && entries.length > 0 && (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[56rem] border-collapse text-left text-sm">
              <caption className="sr-only">Activity log, newest first</caption>
              <thead className="border-b border-zinc-200 bg-zinc-50 text-xs uppercase tracking-wide text-zinc-500">
                <tr>
                  <th scope="col" className="px-4 py-2.5 font-medium">Time</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Tool</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Customer</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Inputs</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Decision</th>
                  <th scope="col" className="px-4 py-2.5 font-medium">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 align-top">
                {entries.map((e) => (
                  <tr key={e.id}>
                    <td className="whitespace-nowrap px-4 py-2.5 text-zinc-600">
                      {e.conversationId ? (
                        <Link
                          href={`/dashboard/conversations/${encodeURIComponent(e.conversationId)}`}
                          className="hover:text-accent hover:underline"
                          title="Open the conversation"
                        >
                          {formatDateTime(e.createdAt)}
                        </Link>
                      ) : (
                        formatDateTime(e.createdAt)
                      )}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-xs text-zinc-900">{e.tool}</td>
                    <td className="px-4 py-2.5 text-zinc-700">{e.customerId ?? <span className="text-zinc-400">Not verified</span>}</td>
                    <td className="max-w-xs px-4 py-2.5">
                      <code className="block whitespace-pre-wrap break-all font-mono text-xs text-zinc-700">
                        {compactJson(e.inputs)}
                      </code>
                    </td>
                    <td className="max-w-[14rem] break-words px-4 py-2.5 text-zinc-700">{e.decision ?? ""}</td>
                    <td className="max-w-xs whitespace-pre-wrap break-words px-4 py-2.5 text-zinc-700">{e.result ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {entries !== null && entries.length > 0 && (
        <div className="mt-4 flex justify-center">
          {hasMore ? (
            <Button variant="secondary" onClick={() => void loadMore()} loading={loadingMore}>
              Load more
            </Button>
          ) : (
            <p className="text-sm text-zinc-500">That is everything.</p>
          )}
        </div>
      )}
    </>
  );
}
