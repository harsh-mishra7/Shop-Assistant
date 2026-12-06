"use client";

import { useEffect, useEffectEvent, useRef, useState } from "react";
import { errorMessage, storeApi } from "@/lib/api";
import type { Doc, DocLimits } from "@/lib/api";
import { formatBytes, formatDateTime } from "@/lib/format";
import { Alert, Button, ConfirmButton, LoadingLine, buttonClass } from "@/components/ui";

const DEFAULT_LIMITS: DocLimits = { maxDocuments: 10, maxBytes: 5 * 1024 * 1024, maxPages: 50 };

/** Upload, list, download and delete the store's PDF documents. */
export default function DocumentsManager({
  onCountChange,
  showReminder = false,
}: {
  /** Told how many documents there are whenever the list is loaded or changes. */
  onCountChange?: (count: number) => void;
  /** Show the reminder that documents never change the policy values (Settings). */
  showReminder?: boolean;
}) {
  const [docs, setDocs] = useState<Doc[] | null>(null);
  const [limits, setLimits] = useState<DocLimits>(DEFAULT_LIMITS);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [uploading, setUploading] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const fileInput = useRef<HTMLInputElement | null>(null);

  const count = docs?.length ?? null;
  const reportCount = useEffectEvent((n: number) => onCountChange?.(n));
  useEffect(() => {
    if (count !== null) reportCount(count);
  }, [count]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await storeApi.documents();
        if (cancelled) return;
        setDocs(Array.isArray(res.documents) ? res.documents : []);
        if (res.limits) setLimits({ ...DEFAULT_LIMITS, ...res.limits });
        setLoadError(null);
      } catch (err) {
        if (!cancelled) setLoadError(errorMessage(err));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const full = docs !== null && docs.length >= limits.maxDocuments;

  async function upload(files: File[]) {
    if (!docs || files.length === 0) return;
    const problems: string[] = [];
    let list = docs;
    for (const file of files) {
      if (list.length >= limits.maxDocuments) {
        problems.push(`${file.name}: you already have ${limits.maxDocuments} documents. Delete one first.`);
        continue;
      }
      if (file.type !== "application/pdf" && !file.name.toLowerCase().endsWith(".pdf")) {
        problems.push(`${file.name}: only PDF files can be uploaded.`);
        continue;
      }
      if (file.size > limits.maxBytes) {
        problems.push(`${file.name}: the file is larger than ${formatBytes(limits.maxBytes)}.`);
        continue;
      }
      setUploading(file.name);
      try {
        const doc = await storeApi.uploadDocument(file);
        list = [...list, doc];
        setDocs(list);
      } catch (err) {
        problems.push(`${file.name}: ${errorMessage(err)}`);
      }
    }
    setUploading(null);
    setErrors(problems);
  }

  async function remove(doc: Doc) {
    setDeleting(doc.id);
    setErrors([]);
    try {
      await storeApi.deleteDocument(doc.id);
      setDocs((list) => (list ? list.filter((d) => d.id !== doc.id) : list));
    } catch (err) {
      setErrors([`${doc.fileName}: ${errorMessage(err)}`]);
    } finally {
      setDeleting(null);
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-zinc-600">
        PDF only. Up to {limits.maxDocuments} documents, each up to {formatBytes(limits.maxBytes)} and {limits.maxPages}{" "}
        pages. The PDF must contain real text; a scan that is only images is rejected. To replace a document, delete it
        and upload the new one. A new document is used in answers within a minute.
      </p>

      {showReminder && (
        <Alert tone="info">
          Documents inform, policy values decide. Uploading or deleting a document never changes the policy values.
        </Alert>
      )}

      {loadError && (
        <Alert>
          {loadError}{" "}
          <button type="button" className="font-medium underline" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </Alert>
      )}

      {docs === null && !loadError && <LoadingLine>Loading documents…</LoadingLine>}

      {docs !== null && (
        <>
          {docs.length === 0 ? (
            <p className="rounded-lg border border-dashed border-zinc-300 px-4 py-6 text-center text-sm text-zinc-500">
              No documents yet.
            </p>
          ) : (
            <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200">
              {docs.map((doc) => (
                <li key={doc.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-zinc-900">{doc.fileName}</p>
                    <p className="text-xs text-zinc-500">
                      {doc.pageCount} {doc.pageCount === 1 ? "page" : "pages"} · {formatBytes(doc.sizeBytes)}
                      {formatDateTime(doc.uploadedAt) && ` · uploaded ${formatDateTime(doc.uploadedAt)}`}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <a
                      href={storeApi.documentFileUrl(doc.id)}
                      download={doc.fileName}
                      className={buttonClass("secondary", "sm")}
                    >
                      Download
                    </a>
                    <ConfirmButton
                      label="Delete"
                      confirmLabel="Delete document"
                      loading={deleting === doc.id}
                      disabled={deleting !== null || uploading !== null}
                      onConfirm={() => void remove(doc)}
                    />
                  </div>
                </li>
              ))}
            </ul>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <input
              ref={fileInput}
              type="file"
              accept="application/pdf,.pdf"
              multiple
              className="sr-only"
              tabIndex={-1}
              aria-hidden="true"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                void upload(files);
              }}
            />
            <Button
              variant="secondary"
              loading={uploading !== null}
              disabled={full || deleting !== null}
              onClick={() => fileInput.current?.click()}
            >
              {uploading ? `Uploading ${uploading}…` : "Upload PDF"}
            </Button>
            <span className="text-sm text-zinc-500">
              {docs.length} of {limits.maxDocuments} used
            </span>
          </div>
        </>
      )}

      {errors.length > 0 && (
        <Alert>
          <ul className="space-y-1">
            {errors.map((e, i) => (
              <li key={i} className="break-words">
                {e}
              </li>
            ))}
          </ul>
        </Alert>
      )}
    </div>
  );
}
