// Which conversation this browser is in, for one store. The browser holds only
// a conversation id and its secret; who the customer is lives on the server.

import { ApiError, chatApi } from "./api";
import type { ChatSession, Conversation } from "./api";

const storageKey = (publicId: string) => `agentx:${publicId}`;

// Used when the browser refuses storage to an embedded page (some privacy modes do).
const memory = new Map<string, ChatSession>();

export function loadSession(publicId: string): ChatSession | null {
  try {
    const raw = window.localStorage.getItem(storageKey(publicId));
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      const p = parsed as { conversationId?: unknown; secret?: unknown } | null;
      if (p && typeof p.conversationId === "string" && typeof p.secret === "string") {
        return { conversationId: p.conversationId, secret: p.secret };
      }
    }
  } catch {
    // fall through to memory
  }
  return memory.get(publicId) ?? null;
}

function saveSession(publicId: string, session: ChatSession) {
  memory.set(publicId, session);
  try {
    window.localStorage.setItem(storageKey(publicId), JSON.stringify(session));
  } catch {
    // kept in memory only
  }
}

export function clearSession(publicId: string) {
  memory.delete(publicId);
  try {
    window.localStorage.removeItem(storageKey(publicId));
  } catch {
    // nothing stored
  }
}

/** The store is unknown, not active, or this website may not embed its chat. */
export class ChatUnavailableError extends Error {}

/** The stored conversation no longer exists or its secret is not accepted. */
export function isGone(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 404 || err.status === 403);
}

export type OpenResult = { session: ChatSession; conversation: Conversation };

async function create(publicId: string, embedOrigin: string, token: string | null): Promise<OpenResult> {
  const attempt = async (t: string | null): Promise<OpenResult> => {
    const { conversationId, secret, ...conversation } = await chatApi.create(publicId, embedOrigin, t);
    const session = { conversationId, secret };
    saveSession(publicId, session);
    return { session, conversation };
  };
  try {
    return await attempt(token);
  } catch (err) {
    if (err instanceof ApiError) {
      if (err.code === "origin_not_allowed" || err.code === "store_not_found" || err.status === 404) {
        throw new ChatUnavailableError(err.message);
      }
      // A token the server will not accept (expired, say) must not stop the chat:
      // start without it, and the agent verifies the customer by asking.
      if (token && err.status >= 400 && err.status < 500 && err.status !== 403 && err.status !== 429) {
        try {
          return await attempt(null);
        } catch (second) {
          if (second instanceof ApiError && (second.code === "origin_not_allowed" || second.code === "store_not_found")) {
            throw new ChatUnavailableError(second.message);
          }
          throw second;
        }
      }
      if (err.status === 403) throw new ChatUnavailableError(err.message);
    }
    throw err;
  }
}

/**
 * Returns the conversation to show: the stored one when it is still good for
 * the customer who is here now, otherwise a new one.
 *
 * `token` is the identity token from the store's page (null when nobody is signed in).
 */
export async function openConversation(publicId: string, embedOrigin: string, token: string | null): Promise<OpenResult> {
  const stored = loadSession(publicId);
  if (stored) {
    let keep: Conversation | null = null;
    try {
      const conversation = await chatApi.get(stored);
      if (conversation.verifiedBy === "token" && !token) {
        // The customer who was signed in has signed out: their chat must not stay on screen.
        keep = null;
      } else if (token) {
        // Tell the server who is signed in now. For a conversation that is not
        // verified yet this verifies it. For one that already is, the server
        // answers different_customer when someone else has signed in on this browser.
        try {
          keep = await chatApi.identify(stored, token);
        } catch (err) {
          const different = err instanceof ApiError && err.code === "different_customer";
          const missing = err instanceof ApiError && err.status === 404;
          keep = different || missing ? null : conversation;
        }
      } else {
        keep = conversation;
      }
    } catch (err) {
      if (!isGone(err)) throw err; // a network or server problem: do not throw the chat away
    }
    if (keep) return { session: stored, conversation: keep };
    clearSession(publicId);
  }
  return create(publicId, embedOrigin, token);
}

/** Forgets the stored conversation and starts a new one. */
export async function startNewConversation(publicId: string, embedOrigin: string, token: string | null): Promise<OpenResult> {
  clearSession(publicId);
  return create(publicId, embedOrigin, token);
}

export function normalizeOrigin(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return url.origin;
  } catch {
    return null;
  }
}
