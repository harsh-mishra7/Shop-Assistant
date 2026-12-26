"use client";

import { useEffect, useEffectEvent, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ApiError, chatApi, errorMessage } from "@/lib/api";
import type { ActionCard, ChatSession, ChatStore, Conversation, Message } from "@/lib/api";
import {
  ChatUnavailableError,
  isGone,
  normalizeOrigin,
  openConversation,
  startNewConversation,
} from "@/lib/chat-session";
import type { OpenResult } from "@/lib/chat-session";
import { MessageList, TypingBubble } from "@/components/chat";
import { Spinner } from "@/components/ui";
import { cx } from "@/lib/format";

const IDENTITY_WAIT_MS = 1500;
const POLL_MS = 4000;
const MAX_MESSAGE_LENGTH = 2000;

type Phase = "loading" | "unavailable" | "failed" | "ready";

const customerMessageCount = (c: Conversation | null) =>
  c ? c.messages.filter((m) => m.role === "customer").length : 0;

export default function WidgetChat() {
  const params = useSearchParams();
  const publicId = params.get("store") ?? "";
  const embedOrigin = params.get("origin") ?? "";
  const validUrl = publicId !== "" && normalizeOrigin(embedOrigin) !== null;

  const [phase, setPhase] = useState<Phase>("loading");
  const [attempt, setAttempt] = useState(0);
  const [store, setStore] = useState<ChatStore | null>(null);
  const [embedded, setEmbedded] = useState(false);
  const [conv, setConv] = useState<Conversation | null>(null);
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [acting, setActing] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [panelOpen, setPanelOpen] = useState(true);
  const [now, setNow] = useState<number | null>(null);

  const sessionRef = useRef<ChatSession | null>(null);
  const tokenRef = useRef<string | null>(null);
  // Goes up whenever the conversation is changed from here, so that a poll
  // that was already on its way cannot overwrite a newer reply.
  const epochRef = useRef(0);
  const syncRef = useRef<Promise<void> | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  function apply(result: OpenResult) {
    epochRef.current += 1;
    sessionRef.current = result.session;
    setConv(result.conversation);
  }

  /* ---------- Start: store, identity, conversation ---------- */

  useEffect(() => {
    if (!validUrl) return;
    let cancelled = false;
    let allowedOrigin: string | null = null;
    let resolveIdentity: ((token: string | null) => void) | null = null;
    let identityTimer: ReturnType<typeof setTimeout> | undefined;
    const isEmbedded = window.parent !== window;

    // The customer signed in or out on the store's page while the panel existed.
    function resync(token: string | null) {
      tokenRef.current = token;
      if (!sessionRef.current || syncRef.current) return;
      const epoch = epochRef.current;
      const run = (async () => {
        try {
          const result = await openConversation(publicId, embedOrigin, token);
          if (cancelled) return;
          if (epochRef.current === epoch || result.session.conversationId !== sessionRef.current?.conversationId) {
            apply(result);
          }
        } catch {
          // keep what is on screen; the next poll or message will show any problem
        }
      })();
      syncRef.current = run;
      void run.finally(() => {
        if (syncRef.current === run) syncRef.current = null;
      });
    }

    function onMessage(event: MessageEvent) {
      if (!allowedOrigin || event.origin !== allowedOrigin || event.source !== window.parent) return;
      const data: unknown = event.data;
      if (!data || typeof data !== "object") return;
      const msg = data as { type?: unknown; token?: unknown; open?: unknown };
      if (msg.type === "shopassistant:identity") {
        const token = typeof msg.token === "string" && msg.token ? msg.token : null;
        if (resolveIdentity) {
          const resolve = resolveIdentity;
          resolveIdentity = null;
          resolve(token);
        } else {
          resync(token);
        }
      } else if (msg.type === "shopassistant:visibility") {
        setPanelOpen(msg.open !== false);
      }
    }

    function askIdentity(target: string): Promise<string | null> {
      if (!isEmbedded) return Promise.resolve(null);
      return new Promise((resolve) => {
        resolveIdentity = resolve;
        identityTimer = setTimeout(() => {
          if (resolveIdentity) {
            resolveIdentity = null;
            resolve(null);
          }
        }, IDENTITY_WAIT_MS);
        window.parent.postMessage({ type: "shopassistant:ready" }, target);
      });
    }

    window.addEventListener("message", onMessage);

    (async () => {
      let info: ChatStore;
      try {
        info = await chatApi.store(publicId);
      } catch {
        if (!cancelled) setPhase("unavailable");
        return;
      }
      if (cancelled) return;
      const allowed = normalizeOrigin(info.allowedOrigin);
      if (!allowed || allowed !== normalizeOrigin(embedOrigin)) {
        setPhase("unavailable");
        return;
      }
      allowedOrigin = allowed;
      setStore(info);
      setEmbedded(isEmbedded);

      const token = await askIdentity(allowed);
      if (cancelled) return;
      tokenRef.current = token;

      try {
        const result = await openConversation(publicId, embedOrigin, token);
        if (cancelled) return;
        apply(result);
        setPhase("ready");
        // An answer about who is signed in that arrived after we stopped waiting.
        if (tokenRef.current !== token) resync(tokenRef.current);
      } catch (err) {
        if (!cancelled) setPhase(err instanceof ChatUnavailableError ? "unavailable" : "failed");
      }
    })();

    return () => {
      cancelled = true;
      clearTimeout(identityTimer);
      window.removeEventListener("message", onMessage);
    };
  }, [publicId, embedOrigin, validUrl, attempt]);

  /* ---------- Changes made from here ---------- */

  async function refresh(): Promise<Conversation | null> {
    const session = sessionRef.current;
    if (!session) return null;
    try {
      const fresh = await chatApi.get(session);
      epochRef.current += 1;
      setConv(fresh);
      return fresh;
    } catch {
      return null;
    }
  }

  async function startFresh(): Promise<boolean> {
    epochRef.current += 1;
    try {
      apply(await startNewConversation(publicId, embedOrigin, tokenRef.current));
      return true;
    } catch (err) {
      if (err instanceof ChatUnavailableError) setPhase("unavailable");
      else setNotice(errorMessage(err));
      return false;
    }
  }

  async function send() {
    const text = draft.trim();
    if (!text || sending || acting || restarting || conv?.status === "closed") return;
    const before = customerMessageCount(conv);
    setDraft("");
    setNotice(null);
    setPending(text);
    setSending(true);
    epochRef.current += 1;
    try {
      if (syncRef.current) await syncRef.current;
      const session = sessionRef.current;
      if (!session) throw new ApiError(0, "no_conversation", "The chat is not ready yet. Please try again.");
      const updated = await chatApi.send(session, text);
      epochRef.current += 1;
      setConv(updated);
    } catch (err) {
      epochRef.current += 1;
      if (isGone(err)) {
        // The conversation no longer exists on the server: start another one.
        const ok = await startFresh();
        setDraft(text);
        if (ok) setNotice("That chat had ended, so a new one was started. Please send your message again.");
      } else if (err instanceof ApiError && err.code === "busy") {
        setDraft(text);
        setNotice("Still working on your previous message. Please wait a moment and send this again.");
        await refresh();
      } else {
        // A timeout or a dropped connection does not say whether the message arrived. Look.
        const fresh = await refresh();
        if (fresh && customerMessageCount(fresh) > before) {
          setNotice("Your message was received. The reply is taking longer than usual and will appear here.");
        } else {
          setDraft(text);
          setNotice(errorMessage(err));
        }
      }
    } finally {
      setPending(null);
      setSending(false);
      inputRef.current?.focus();
    }
  }

  async function decide(action: ActionCard, choice: "confirm" | "decline") {
    const session = sessionRef.current;
    if (!session || sending || acting || restarting) return;
    setNotice(null);
    setActing(action.id);
    epochRef.current += 1;
    try {
      const updated = choice === "confirm" ? await chatApi.confirm(session, action.id) : await chatApi.decline(session, action.id);
      epochRef.current += 1;
      setConv(updated);
    } catch (err) {
      epochRef.current += 1;
      // A 404 here means either the conversation is gone or only this card is.
      // Reading the conversation tells which.
      let conversationGone = false;
      try {
        const fresh = await chatApi.get(session);
        epochRef.current += 1;
        setConv(fresh);
      } catch (readErr) {
        conversationGone = isGone(err) && isGone(readErr);
      }
      if (!conversationGone) setNotice(errorMessage(err));
      else if (await startFresh()) setNotice("That chat had ended, so a new one was started.");
    } finally {
      setActing(null);
    }
  }

  async function newChat() {
    if (sending || acting || restarting) return;
    setNotice(null);
    setRestarting(true);
    try {
      await startFresh();
    } finally {
      setRestarting(false);
    }
  }

  /* ---------- Keeping up with the operator and with approvals ---------- */

  const onConversationGone = useEffectEvent(() => {
    void newChat();
  });

  const pollable = phase === "ready" && panelOpen && !sending && acting === null && !restarting;

  useEffect(() => {
    if (!pollable) return;
    let cancelled = false;
    let inFlight = false;
    const timer = setInterval(async () => {
      const session = sessionRef.current;
      if (inFlight || !session || syncRef.current || document.visibilityState === "hidden") return;
      inFlight = true;
      const epoch = epochRef.current;
      try {
        const fresh = await chatApi.get(session);
        if (!cancelled && epochRef.current === epoch) setConv(fresh);
      } catch (err) {
        if (!cancelled && epochRef.current === epoch && isGone(err)) onConversationGone();
      } finally {
        inFlight = false;
      }
    }, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [pollable]);

  /* ---------- Small things: card expiry clock, scrolling ---------- */

  const hasOpenCard = conv?.messages.some((m) => m.action?.status === "proposed") ?? false;

  useEffect(() => {
    if (!hasOpenCard) return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [hasOpenCard]);

  const last = conv?.messages[conv.messages.length - 1];
  const scrollKey = `${conv?.messages.length ?? 0}:${last?.id ?? ""}:${last?.action?.status ?? ""}:${pending ? 1 : 0}:${sending ? 1 : 0}`;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [scrollKey, panelOpen]);

  /* ---------- Render ---------- */

  function closePanel() {
    const target = normalizeOrigin(store?.allowedOrigin);
    if (target) window.parent.postMessage({ type: "shopassistant:close" }, target);
  }

  if (!validUrl || phase === "unavailable") {
    return <Centered>Chat is not available.</Centered>;
  }

  if (phase === "loading") {
    return (
      <Centered>
        <span className="flex items-center gap-2" role="status">
          <Spinner /> Loading chat…
        </span>
      </Centered>
    );
  }

  if (phase === "failed" || !conv) {
    return (
      <Centered>
        <span>We couldn&apos;t open the chat just now.</span>
        <button
          type="button"
          className="mt-3 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm font-medium text-zinc-800 hover:bg-zinc-50"
          onClick={() => {
            setPhase("loading");
            setAttempt((n) => n + 1);
          }}
        >
          Try again
        </button>
      </Centered>
    );
  }

  const closed = conv.status === "closed";
  const busy = sending || acting !== null || restarting;
  const messages: Message[] = pending
    ? [...conv.messages, { id: -1, role: "customer", text: pending, createdAt: "" }]
    : conv.messages;

  return (
    <div className="flex h-dvh flex-col bg-zinc-50 text-zinc-900">
      <header className="flex items-center justify-between gap-3 bg-accent px-4 py-3 text-white">
        <div className="min-w-0">
          <h1 className="truncate text-sm font-semibold">{store?.name ?? "Support"}</h1>
          <p className="truncate text-xs text-white/80">
            {conv.verified && conv.customerName ? `Chatting as ${conv.customerName}` : "Support chat"}
          </p>
        </div>
        {embedded && (
          <button
            type="button"
            onClick={closePanel}
            aria-label="Close chat"
            className="rounded-md p-1.5 text-white/90 hover:bg-white/15 focus-visible:outline-white"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </button>
        )}
      </header>

      {conv.status === "needs_human" && (
        <p className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900" role="status">
          A member of our team will reply here.
        </p>
      )}

      <div className="flex-1 overflow-y-auto px-3 py-4" aria-live="polite" aria-relevant="additions">
        {messages.length === 0 && (
          <p className="mx-auto mt-6 max-w-[80%] text-center text-sm text-zinc-500">
            {conv.customerName ? `Hi ${conv.customerName}. ` : "Hi. "}
            Ask about an order, a refund, or anything else you need help with.
          </p>
        )}
        <MessageList
          messages={messages}
          perspective="customer"
          renderAction={(action) => (
            <ConfirmationCard
              action={action}
              now={now}
              disabled={busy || closed}
              working={acting === action.id}
              onConfirm={() => void decide(action, "confirm")}
              onDecline={() => void decide(action, "decline")}
            />
          )}
        />
        {sending && (
          <div className="mt-3">
            <TypingBubble label="Writing a reply" />
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      {notice && (
        <p className="border-t border-red-200 bg-red-50 px-4 py-2 text-xs text-red-800" role="alert">
          {notice}
        </p>
      )}

      {closed ? (
        <div className="flex items-center justify-between gap-3 border-t border-zinc-200 bg-white px-4 py-3">
          <p className="text-sm text-zinc-600">This chat has been closed.</p>
          <button
            type="button"
            onClick={() => void newChat()}
            disabled={restarting}
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-3 py-2 text-sm font-medium text-white hover:bg-accent-dark disabled:opacity-50"
          >
            {restarting && <Spinner />} Start a new chat
          </button>
        </div>
      ) : (
        <form
          className="flex items-end gap-2 border-t border-zinc-200 bg-white px-3 py-3"
          onSubmit={(e) => {
            e.preventDefault();
            void send();
          }}
        >
          <label htmlFor="shop-assistant-message" className="sr-only">
            Your message
          </label>
          <textarea
            id="shop-assistant-message"
            ref={inputRef}
            rows={1}
            value={draft}
            maxLength={MAX_MESSAGE_LENGTH}
            placeholder="Type your message…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void send();
              }
            }}
            className="max-h-32 min-h-[42px] flex-1 resize-none rounded-xl border border-zinc-300 bg-white px-3 py-2.5 text-sm text-zinc-900 placeholder:text-zinc-400 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
          />
          <button
            type="submit"
            disabled={busy || draft.trim() === ""}
            aria-label="Send message"
            className="inline-flex h-[42px] w-[42px] shrink-0 items-center justify-center rounded-xl bg-accent text-white hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-40"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M4 12l16-8-6 16-3-7-7-1z" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" />
            </svg>
          </button>
        </form>
      )}
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-dvh flex-col items-center justify-center bg-white px-6 text-center text-sm text-zinc-600">
      {children}
    </div>
  );
}

const CARD_STATUS_LINE: Record<string, string> = {
  executed: "Done",
  pending_approval: "Sent for review",
  cancelled: "Declined",
  expired: "Expired",
  failed: "Failed",
  rejected: "Not approved",
};

function ConfirmationCard({
  action,
  now,
  disabled,
  working,
  onConfirm,
  onDecline,
}: {
  action: ActionCard;
  now: number | null;
  disabled: boolean;
  working: boolean;
  onConfirm: () => void;
  onDecline: () => void;
}) {
  const expiresAt = Date.parse(action.expiresAt);
  const expired = action.status === "proposed" && now !== null && Number.isFinite(expiresAt) && now >= expiresAt;
  const usable = action.status === "proposed" && !expired;
  const statusLine = expired ? "Expired" : (CARD_STATUS_LINE[action.status] ?? null);

  return (
    <div className="rounded-xl border border-zinc-200 bg-white p-3 shadow-sm">
      <p className="whitespace-pre-wrap break-words text-sm text-zinc-800">{action.summary}</p>
      {usable ? (
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={onConfirm}
            disabled={disabled}
            className="inline-flex items-center gap-2 rounded-lg bg-accent px-3 py-2 text-sm font-medium text-white hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-50"
          >
            {working && <Spinner />}
            {action.confirmLabel}
          </button>
          <button
            type="button"
            onClick={onDecline}
            disabled={disabled}
            className="rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm font-medium text-zinc-800 hover:bg-zinc-50 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {action.declineLabel}
          </button>
        </div>
      ) : (
        statusLine && (
          <p
            className={cx(
              "mt-2 text-xs font-medium",
              action.status === "executed" && "text-emerald-700",
              (action.status === "failed" || action.status === "rejected") && "text-red-700",
              action.status !== "executed" && action.status !== "failed" && action.status !== "rejected" && "text-zinc-500",
            )}
          >
            {statusLine}
          </p>
        )
      )}
    </div>
  );
}
