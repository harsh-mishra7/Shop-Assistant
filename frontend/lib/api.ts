// Typed helpers for the Shop Assistant backend. Every call goes to a relative /api/...
// URL on this origin; next.config.ts forwards it to the backend.

/* ---------- Types: chat ---------- */

export type ConversationStatus = "open" | "needs_human" | "closed";

export type ActionStatus =
  | "proposed"
  | "executed"
  | "failed"
  | "cancelled"
  | "expired"
  | "pending_approval"
  | "rejected";

export type ActionCard = {
  id: string;
  kind: "refund" | "cancel" | "address_change";
  status: ActionStatus;
  summary: string;
  confirmLabel: string;
  declineLabel: string;
  expiresAt: string;
};

export type Message = {
  id: number;
  role: "customer" | "agent" | "operator" | "system";
  text: string;
  createdAt: string;
  action?: ActionCard | null;
};

export type Conversation = {
  status: ConversationStatus;
  verified: boolean;
  verifiedBy: "token" | "email_order" | null;
  customerName: string | null;
  messages: Message[];
};

export type NewConversation = Conversation & { conversationId: string; secret: string };

export type ChatStore = { name: string; currency: string; allowedOrigin: string };

export type ChatSession = { conversationId: string; secret: string };

/* ---------- Types: auth and store ---------- */

export type StoreStatus = "setup" | "active";

export type Me = {
  operator: { name: string; email: string };
  store: { name: string; status: StoreStatus; publicId: string };
};

export type RegisterBody = {
  name: string;
  email: string;
  password: string;
  storeName: string;
  website: string;
  currency: string;
  apiBaseUrl: string;
  apiKey: string;
};

export type Policy = {
  refund: { enabled: boolean; windowDays: number; approvalAbove: number; reasons: string[] };
  cancel: { enabled: boolean; allowedStatuses: string[] };
  addressChange: { enabled: boolean; allowedStatuses: string[] };
  undelivered: { handoffAfterDaysShipped: number };
};

export type FieldKey =
  | "refund.enabled"
  | "refund.windowDays"
  | "refund.approvalAbove"
  | "refund.reasons"
  | "cancel.enabled"
  | "addressChange.enabled"
  | "undelivered.handoffAfterDaysShipped";

export type PolicyValue = boolean | number | string[];

export type SuggestionOption = { value: PolicyValue; quote: string; page: number; documentName: string };

export type FieldSuggestion =
  | ({ status: "found" } & SuggestionOption)
  | { status: "conflict"; options: SuggestionOption[] }
  | { status: "not_found" };

export type Suggestions = {
  generatedAt: string;
  note: string | null;
  fields: Partial<Record<FieldKey, FieldSuggestion>>;
};

export type PolicySource = {
  origin: "document" | "corrected" | "manual";
  documentName?: string;
  page?: number;
  quote?: string;
};

export type ReasonOption = { value: string; label: string };

export type Store = {
  name: string;
  website: string;
  currency: string;
  status: StoreStatus;
  publicId: string;
  apiBaseUrl: string;
  widgetSnippet: string;
  policy: Policy | null;
  policySources: Partial<Record<FieldKey, PolicySource>> | null;
  suggestions: Suggestions | null;
  options: { reasons: ReasonOption[]; currencies: string[] };
};

export type Doc = { id: number; fileName: string; sizeBytes: number; pageCount: number; uploadedAt: string };

export type DocLimits = { maxDocuments: number; maxBytes: number; maxPages: number };

/* ---------- Types: operator ---------- */

export type Approval = {
  id: string;
  conversationId: string;
  customerId: string;
  customerName: string | null;
  orderId: string;
  kind: string;
  amount: number | null;
  currency: string;
  reason: string | null;
  approvalReason: string;
  summary: string;
  createdAt: string;
};

export type DecisionResult = { status: string; message: string };

export type ConvSummary = {
  id: string;
  status: ConversationStatus;
  customerName: string | null;
  customerId: string | null;
  lastMessage: string | null;
  updatedAt: string;
  handoffSummary: string | null;
};

export type ConvAction = {
  id: string;
  kind: string;
  orderId: string;
  status: string;
  summary: string;
  createdAt: string;
};

export type ConvDetail = {
  id: string;
  status: ConversationStatus;
  customerId: string | null;
  customerName: string | null;
  verifiedBy: string | null;
  handoffSummary: string | null;
  messages: Message[];
  actions: ConvAction[];
};

export type Activity = {
  id: number;
  createdAt: string;
  conversationId: string | null;
  customerId: string | null;
  tool: string;
  inputs: unknown;
  decision: string | null;
  result: string | null;
};

/* ---------- Errors ---------- */

export class ApiError extends Error {
  status: number;
  code: string;
  field?: string;

  constructor(status: number, code: string, message: string, field?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.field = field;
  }
}

/** The text to show a person for anything thrown by these helpers. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error && err.message) return err.message;
  return "Something went wrong. Please try again.";
}

// The dashboard registers a handler here so that any 401 sends the operator to
// the log in page. The log in call itself is excluded (a 401 there is a wrong password).
let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null) {
  unauthorizedHandler = handler;
}

/* ---------- Request ---------- */

type RequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  form?: FormData;
  headers?: Record<string, string>;
  /** Do not call the unauthorized handler for a 401 from this call. */
  quiet401?: boolean;
};

function fallbackMessage(status: number): string {
  if (status === 401) return "Please log in again.";
  if (status === 403) return "You are not allowed to do that.";
  if (status === 404) return "Not found.";
  if (status === 413) return "That file is too large.";
  if (status === 429) return "Too many attempts. Please wait a little and try again.";
  if (status === 502 || status === 503 || status === 504 || status === 500) {
    return "The server is not responding right now. Please try again in a moment.";
  }
  return `Something went wrong (${status}). Please try again.`;
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...options.headers };
  let body: BodyInit | undefined;
  if (options.form) {
    body = options.form; // the browser sets the multipart boundary
  } else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method: options.method ?? "GET",
      headers,
      body,
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "network", "Could not reach the server. Check your connection and try again.");
  }

  if (res.ok) {
    if (res.status === 204) return undefined as T;
    const text = await res.text();
    if (!text) return undefined as T;
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new ApiError(res.status, "bad_response", "The server sent a reply that could not be read.");
    }
  }

  let code = "error";
  let message = fallbackMessage(res.status);
  let field: string | undefined;
  try {
    const data: unknown = await res.json();
    const err = (data as { error?: { code?: unknown; message?: unknown; field?: unknown } } | null)?.error;
    if (err && typeof err === "object") {
      if (typeof err.code === "string") code = err.code;
      if (typeof err.message === "string" && err.message) message = err.message;
      if (typeof err.field === "string" && err.field) field = err.field;
    }
  } catch {
    // not JSON: keep the fallback message
  }

  if (res.status === 401 && !options.quiet401 && unauthorizedHandler) unauthorizedHandler();
  throw new ApiError(res.status, code, message, field);
}

const enc = encodeURIComponent;

/* ---------- Chat (no cookie; a per-conversation secret) ---------- */

const secretHeader = (s: ChatSession) => ({ "X-Conversation-Secret": s.secret });
const convPath = (s: ChatSession) => `/api/chat/conversations/${enc(s.conversationId)}`;

export const chatApi = {
  store: (publicId: string) => request<ChatStore>(`/api/chat/stores/${enc(publicId)}`),

  create: (storeId: string, embedOrigin: string, identityToken: string | null) =>
    request<NewConversation>("/api/chat/conversations", {
      method: "POST",
      body: identityToken ? { storeId, embedOrigin, identityToken } : { storeId, embedOrigin },
    }),

  get: (s: ChatSession) => request<Conversation>(convPath(s), { headers: secretHeader(s) }),

  send: (s: ChatSession, text: string) =>
    request<Conversation>(`${convPath(s)}/messages`, { method: "POST", body: { text }, headers: secretHeader(s) }),

  confirm: (s: ChatSession, actionId: string) =>
    request<Conversation>(`${convPath(s)}/actions/${enc(actionId)}/confirm`, {
      method: "POST",
      headers: secretHeader(s),
    }),

  decline: (s: ChatSession, actionId: string) =>
    request<Conversation>(`${convPath(s)}/actions/${enc(actionId)}/decline`, {
      method: "POST",
      headers: secretHeader(s),
    }),

  identify: (s: ChatSession, identityToken: string) =>
    request<Conversation>(`${convPath(s)}/identify`, {
      method: "POST",
      body: { identityToken },
      headers: secretHeader(s),
    }),
};

/* ---------- Auth (cookie) ---------- */

export const authApi = {
  register: (body: RegisterBody) => request<Me>("/api/auth/register", { method: "POST", body, quiet401: true }),
  login: (email: string, password: string) =>
    request<Me>("/api/auth/login", { method: "POST", body: { email, password }, quiet401: true }),
  logout: () => request<void>("/api/auth/logout", { method: "POST", quiet401: true }),
  me: (quiet401 = false) => request<Me>("/api/auth/me", { quiet401 }),
  changePassword: (currentPassword: string, newPassword: string) =>
    // quiet401: a wrong current password must show as an error on the form, not as a logged-out session
    request<void>("/api/auth/password", { method: "POST", body: { currentPassword, newPassword }, quiet401: true }),
};

/* ---------- Store settings (cookie) ---------- */

export const storeApi = {
  get: () => request<Store>("/api/store"),
  update: (body: { name?: string; website?: string; currency?: string }) =>
    request<Store>("/api/store", { method: "PATCH", body }),
  setConnection: (apiBaseUrl: string, apiKey: string) =>
    request<Store>("/api/store/connection", { method: "PUT", body: { apiBaseUrl, apiKey } }),

  documents: () => request<{ documents: Doc[]; limits: DocLimits }>("/api/store/documents"),
  uploadDocument: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<Doc>("/api/store/documents", { method: "POST", form });
  },
  deleteDocument: (id: number) => request<void>(`/api/store/documents/${id}`, { method: "DELETE" }),
  documentFileUrl: (id: number) => `/api/store/documents/${id}/file`,

  suggestPolicy: () => request<{ suggestions: Suggestions }>("/api/store/policy/suggest", { method: "POST" }),
  confirmPolicy: (policy: Policy) =>
    request<{ store: Store; identitySecret?: string }>("/api/store/policy", { method: "PUT", body: policy }),
  replaceIdentitySecret: () => request<{ identitySecret: string }>("/api/store/identity-secret", { method: "POST" }),
};

/* ---------- Operator (cookie) ---------- */

export const operatorApi = {
  approvals: () => request<{ approvals: Approval[] }>("/api/operator/approvals"),
  approve: (id: string, note: string) =>
    request<DecisionResult>(`/api/operator/approvals/${enc(id)}/approve`, {
      method: "POST",
      body: note ? { note } : {},
    }),
  reject: (id: string, note: string) =>
    request<DecisionResult>(`/api/operator/approvals/${enc(id)}/reject`, {
      method: "POST",
      body: note ? { note } : {},
    }),

  conversations: (filter: "all" | "needs_human") =>
    request<{ conversations: ConvSummary[] }>(`/api/operator/conversations?filter=${filter}`),
  conversation: (id: string) => request<ConvDetail>(`/api/operator/conversations/${enc(id)}`),
  reply: (id: string, text: string) =>
    request<ConvDetail>(`/api/operator/conversations/${enc(id)}/reply`, { method: "POST", body: { text } }),
  close: (id: string) => request<ConvDetail>(`/api/operator/conversations/${enc(id)}/close`, { method: "POST" }),

  activity: (limit: number, before?: number) =>
    request<{ entries: Activity[] }>(
      `/api/operator/activity?limit=${limit}${before !== undefined ? `&before=${before}` : ""}`,
    ),
};
