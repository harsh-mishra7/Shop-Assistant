export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** An amount in the store's currency, e.g. ₹2,499. */
export function formatMoney(amount: number, currency: string): string {
  const digits = Number.isInteger(amount) ? 0 : 2;
  try {
    return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "en-US", {
      style: "currency",
      currency,
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(amount);
  } catch {
    // an unknown currency code
    return `${currency} ${amount.toLocaleString("en-US")}`.trim();
  }
}

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatDateTime(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return "";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(d);
}

export function formatTime(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return "";
  return new Intl.DateTimeFormat(undefined, { timeStyle: "short" }).format(d);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  const mb = bytes / (1024 * 1024);
  return `${Number.isInteger(mb) ? mb : mb.toFixed(1)} MB`;
}

/** "size_or_fit" becomes "Size or fit". */
export function humanize(value: string | null | undefined): string {
  if (!value) return "";
  const s = value.replace(/[_-]+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export const CONVERSATION_STATUS_LABEL: Record<string, string> = {
  open: "Open",
  needs_human: "Needs a human",
  closed: "Closed",
};

/** How an action's status reads on the operator's screens. */
export const ACTION_STATUS_LABEL: Record<string, string> = {
  proposed: "Waiting for the customer",
  executed: "Done",
  failed: "Failed",
  cancelled: "Declined",
  expired: "Expired",
  pending_approval: "Waiting for approval",
  rejected: "Not approved",
};
