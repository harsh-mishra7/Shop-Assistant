"use client";

import { useId, useState } from "react";
import type { ReactNode } from "react";
import { ApiError, errorMessage } from "@/lib/api";
import type {
  FieldKey,
  FieldSuggestion,
  Policy,
  PolicySource,
  PolicyValue,
  ReasonOption,
  Suggestions,
  SuggestionOption,
} from "@/lib/api";
import { cx, formatDateTime, formatMoney } from "@/lib/format";
import { Alert, Button } from "@/components/ui";

/*
 * The policy values every store must have. Used in registration (step 5) and in Settings.
 *
 * - `current` is the confirmed policy. When it is given the form starts from it,
 *   and anything in `suggestions` is shown next to the values without changing them.
 * - Without `current` (a store still being set up) the form starts from the values
 *   found in the documents, and is empty where nothing was found or documents disagree.
 *
 * Nothing is saved until the operator presses the confirm button, and that
 * button works only when every value is filled in.
 *
 * Give the component a new `key` to make it start again from its props.
 */

type Values = {
  refundEnabled: boolean | null;
  cancelEnabled: boolean | null;
  addressEnabled: boolean | null;
  windowDays: string;
  approvalAbove: string;
  reasons: string[];
  handoffDays: string;
};

const RANGE = {
  windowDays: { min: 1, max: 365 },
  approvalAbove: { min: 0, max: Number.MAX_SAFE_INTEGER },
  handoffDays: { min: 1, max: 90 },
} as const;

const FIELD_LABEL: Record<FieldKey, string> = {
  "refund.enabled": "Refunds",
  "cancel.enabled": "Cancellations",
  "addressChange.enabled": "Address changes",
  "refund.windowDays": "Refund window",
  "refund.approvalAbove": "Approval amount",
  "refund.reasons": "Accepted refund reasons",
  "undelivered.handoffAfterDaysShipped": "Days before an undelivered order goes to a person",
};

function parseWhole(text: string, range: { min: number; max: number }): number | null {
  const t = text.trim();
  if (!/^\d{1,15}$/.test(t)) return null;
  const n = Number(t);
  return n >= range.min && n <= range.max ? n : null;
}

function asBool(v: unknown): boolean | null {
  return typeof v === "boolean" ? v : null;
}

function asWhole(v: unknown, range: { min: number; max: number }): number | null {
  return typeof v === "number" && Number.isInteger(v) && v >= range.min && v <= range.max ? v : null;
}

function asReasons(v: unknown, options: ReasonOption[]): string[] | null {
  if (!Array.isArray(v)) return null;
  const known = options.map((o) => o.value).filter((value) => v.includes(value));
  return known.length > 0 ? known : null;
}

function foundValue(suggestions: Suggestions | null, key: FieldKey): unknown {
  const s = suggestions?.fields?.[key];
  return s && s.status === "found" ? s.value : undefined;
}

function startingValues(current: Policy | null, suggestions: Suggestions | null, reasons: ReasonOption[]): Values {
  if (current) {
    return {
      refundEnabled: current.refund.enabled,
      cancelEnabled: current.cancel.enabled,
      addressEnabled: current.addressChange.enabled,
      windowDays: String(current.refund.windowDays),
      approvalAbove: String(current.refund.approvalAbove),
      reasons: asReasons(current.refund.reasons, reasons) ?? [],
      handoffDays: String(current.undelivered.handoffAfterDaysShipped),
    };
  }
  const whole = (key: FieldKey, range: { min: number; max: number }) => {
    const n = asWhole(foundValue(suggestions, key), range);
    return n === null ? "" : String(n);
  };
  return {
    refundEnabled: asBool(foundValue(suggestions, "refund.enabled")),
    cancelEnabled: asBool(foundValue(suggestions, "cancel.enabled")),
    addressEnabled: asBool(foundValue(suggestions, "addressChange.enabled")),
    windowDays: whole("refund.windowDays", RANGE.windowDays),
    approvalAbove: whole("refund.approvalAbove", RANGE.approvalAbove),
    reasons: asReasons(foundValue(suggestions, "refund.reasons"), reasons) ?? [],
    handoffDays: whole("undelivered.handoffAfterDaysShipped", RANGE.handoffDays),
  };
}

type Props = {
  options: { reasons: ReasonOption[] };
  currency: string;
  current: Policy | null;
  sources?: Partial<Record<FieldKey, PolicySource>> | null;
  suggestions: Suggestions | null;
  submitLabel?: string;
  onConfirm: (policy: Policy) => Promise<void>;
  /** Extra buttons shown next to the confirm button. */
  extraActions?: ReactNode;
};

export default function PolicyForm({
  options,
  currency,
  current,
  sources,
  suggestions,
  submitLabel = "Confirm policy",
  onConfirm,
  extraActions,
}: Props) {
  const [values, setValues] = useState<Values>(() => startingValues(current, suggestions, options.reasons));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<{ message: string; field?: string } | null>(null);

  const set = <K extends keyof Values>(key: K, value: Values[K]) => {
    setValues((v) => ({ ...v, [key]: value }));
    setError(null);
  };

  const windowDays = parseWhole(values.windowDays, RANGE.windowDays);
  const approvalAbove = parseWhole(values.approvalAbove, RANGE.approvalAbove);
  const handoffDays = parseWhole(values.handoffDays, RANGE.handoffDays);

  const missing: FieldKey[] = [];
  if (values.refundEnabled === null) missing.push("refund.enabled");
  if (values.cancelEnabled === null) missing.push("cancel.enabled");
  if (values.addressEnabled === null) missing.push("addressChange.enabled");
  if (windowDays === null) missing.push("refund.windowDays");
  if (approvalAbove === null) missing.push("refund.approvalAbove");
  if (values.reasons.length === 0) missing.push("refund.reasons");
  if (handoffDays === null) missing.push("undelivered.handoffAfterDaysShipped");
  const complete = missing.length === 0;

  const reasonLabel = (value: string) => options.reasons.find((o) => o.value === value)?.label ?? value;

  /** How a suggested value reads, per field. Null when the value is not usable for that field. */
  const describe: Record<FieldKey, (v: PolicyValue) => string | null> = {
    "refund.enabled": (v) => (asBool(v) === null ? null : v ? "Yes" : "No"),
    "cancel.enabled": (v) => (asBool(v) === null ? null : v ? "Yes" : "No"),
    "addressChange.enabled": (v) => (asBool(v) === null ? null : v ? "Yes" : "No"),
    "refund.windowDays": (v) => {
      const n = asWhole(v, RANGE.windowDays);
      return n === null ? null : `${n} ${n === 1 ? "day" : "days"}`;
    },
    "refund.approvalAbove": (v) => {
      const n = asWhole(v, RANGE.approvalAbove);
      return n === null ? null : formatMoney(n, currency);
    },
    "refund.reasons": (v) => {
      const r = asReasons(v, options.reasons);
      return r === null ? null : r.map(reasonLabel).join(", ");
    },
    "undelivered.handoffAfterDaysShipped": (v) => {
      const n = asWhole(v, RANGE.handoffDays);
      return n === null ? null : `${n} ${n === 1 ? "day" : "days"}`;
    },
  };

  /** Puts a suggested value into the form. */
  const use: Record<FieldKey, (v: PolicyValue) => void> = {
    "refund.enabled": (v) => set("refundEnabled", asBool(v)),
    "cancel.enabled": (v) => set("cancelEnabled", asBool(v)),
    "addressChange.enabled": (v) => set("addressEnabled", asBool(v)),
    "refund.windowDays": (v) => set("windowDays", String(asWhole(v, RANGE.windowDays) ?? "")),
    "refund.approvalAbove": (v) => set("approvalAbove", String(asWhole(v, RANGE.approvalAbove) ?? "")),
    "refund.reasons": (v) => set("reasons", asReasons(v, options.reasons) ?? []),
    "undelivered.handoffAfterDaysShipped": (v) => set("handoffDays", String(asWhole(v, RANGE.handoffDays) ?? "")),
  };

  /** Whether the form already holds this suggested value. */
  const holds: Record<FieldKey, (v: PolicyValue) => boolean> = {
    "refund.enabled": (v) => values.refundEnabled === v,
    "cancel.enabled": (v) => values.cancelEnabled === v,
    "addressChange.enabled": (v) => values.addressEnabled === v,
    "refund.windowDays": (v) => windowDays === v,
    "refund.approvalAbove": (v) => approvalAbove === v,
    "refund.reasons": (v) => {
      const r = asReasons(v, options.reasons);
      return r !== null && r.length === values.reasons.length && r.every((x) => values.reasons.includes(x));
    },
    "undelivered.handoffAfterDaysShipped": (v) => handoffDays === v,
  };

  const note = (key: FieldKey) => (
    <SourceNote
      suggestion={suggestions ? (suggestions.fields?.[key] ?? { status: "not_found" }) : null}
      source={suggestions ? null : (sources?.[key] ?? null)}
      comparing={current !== null}
      describe={describe[key]}
      holds={holds[key]}
      onUse={use[key]}
    />
  );

  const fieldError = (key: FieldKey) => (error?.field === key ? error.message : null);

  async function submit() {
    if (!complete || saving) return;
    if (
      values.refundEnabled === null ||
      values.cancelEnabled === null ||
      values.addressEnabled === null ||
      windowDays === null ||
      approvalAbove === null ||
      handoffDays === null
    ) {
      return;
    }
    const policy: Policy = {
      refund: {
        enabled: values.refundEnabled,
        windowDays,
        approvalAbove,
        reasons: options.reasons.map((o) => o.value).filter((v) => values.reasons.includes(v)),
      },
      cancel: { enabled: values.cancelEnabled, allowedStatuses: ["pending"] },
      addressChange: { enabled: values.addressEnabled, allowedStatuses: ["pending"] },
      undelivered: { handoffAfterDaysShipped: handoffDays },
    };
    setSaving(true);
    setError(null);
    try {
      await onConfirm(policy);
    } catch (err) {
      setError({ message: errorMessage(err), field: err instanceof ApiError ? err.field : undefined });
    } finally {
      setSaving(false);
    }
  }

  const errorOnKnownField = error?.field !== undefined && error.field in FIELD_LABEL;

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      className="space-y-8"
    >
      {suggestions && (
        <Alert tone="info">
          {current
            ? "These suggestions were read from your documents. Your current values have not changed, and nothing changes until you confirm."
            : "The values below were read from your documents. Check each one against the sentence it came from, correct what is wrong and fill in what is empty."}
          {suggestions.generatedAt && formatDateTime(suggestions.generatedAt) && (
            <span className="text-zinc-500"> Read on {formatDateTime(suggestions.generatedAt)}.</span>
          )}
          {suggestions.note && <span className="mt-1 block font-medium text-zinc-800">{suggestions.note}</span>}
        </Alert>
      )}

      <Group title="What Shop Assistant may do">
        <YesNo
          label="Refunds"
          question="May Shop Assistant refund orders?"
          value={values.refundEnabled}
          onChange={(v) => set("refundEnabled", v)}
          error={fieldError("refund.enabled")}
          note={note("refund.enabled")}
        />
        <YesNo
          label="Cancellations"
          question="May Shop Assistant cancel orders that have not shipped?"
          value={values.cancelEnabled}
          onChange={(v) => set("cancelEnabled", v)}
          error={fieldError("cancel.enabled")}
          note={note("cancel.enabled")}
        />
        <YesNo
          label="Address changes"
          question="May Shop Assistant change the delivery address of orders that have not shipped?"
          value={values.addressEnabled}
          onChange={(v) => set("addressEnabled", v)}
          error={fieldError("addressChange.enabled")}
          note={note("addressChange.enabled")}
        />
      </Group>

      <Group title="Refunds">
        <WholeNumber
          label="Refund window"
          question="How many days after delivery can an order be refunded?"
          suffix="days"
          value={values.windowDays}
          onChange={(v) => set("windowDays", v)}
          invalid={values.windowDays.trim() !== "" && windowDays === null}
          invalidText="Enter a whole number from 1 to 365."
          error={fieldError("refund.windowDays")}
          note={note("refund.windowDays")}
        />
        <WholeNumber
          label="Refunds above this amount need your approval"
          question="A refund up to this amount is issued by Shop Assistant. A larger one waits for you."
          prefix={currency}
          value={values.approvalAbove}
          onChange={(v) => set("approvalAbove", v)}
          invalid={values.approvalAbove.trim() !== "" && approvalAbove === null}
          invalidText="Enter a whole number, 0 or more."
          preview={approvalAbove !== null ? formatMoney(approvalAbove, currency) : null}
          error={fieldError("refund.approvalAbove")}
          note={note("refund.approvalAbove")}
        />
        <Reasons
          options={options.reasons}
          value={values.reasons}
          onChange={(v) => set("reasons", v)}
          error={fieldError("refund.reasons")}
          note={note("refund.reasons")}
        />
      </Group>

      <Group title="Orders that have not arrived">
        <WholeNumber
          label="Days after shipping before an undelivered order is handed to a person"
          question="Until then Shop Assistant asks the customer to wait a little longer."
          suffix="days"
          value={values.handoffDays}
          onChange={(v) => set("handoffDays", v)}
          invalid={values.handoffDays.trim() !== "" && handoffDays === null}
          invalidText="Enter a whole number from 1 to 90."
          error={fieldError("undelivered.handoffAfterDaysShipped")}
          note={note("undelivered.handoffAfterDaysShipped")}
        />
      </Group>

      <div className="space-y-3 border-t border-zinc-200 pt-5">
        {error && !errorOnKnownField && <Alert>{error.message}</Alert>}
        {error && errorOnKnownField && <Alert>One of the values was not accepted. See the message next to it.</Alert>}
        {!complete && (
          <p className="text-sm text-zinc-600" role="status">
            Every value must be filled in before you can confirm. Still needed:{" "}
            <span className="font-medium text-zinc-800">{missing.map((k) => FIELD_LABEL[k]).join(", ")}</span>.
          </p>
        )}
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={!complete} loading={saving}>
            {submitLabel}
          </Button>
          {extraActions}
        </div>
      </div>
    </form>
  );
}

/* ---------- Pieces ---------- */

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="text-sm font-semibold uppercase tracking-wide text-zinc-500">{title}</h3>
      <div className="mt-3 divide-y divide-zinc-100 rounded-lg border border-zinc-200 bg-white">{children}</div>
    </div>
  );
}

function Row({ children }: { children: ReactNode }) {
  return <div className="px-4 py-4">{children}</div>;
}

function FieldError({ text }: { text: string | null }) {
  if (!text) return null;
  return (
    <p className="mt-1.5 text-sm text-red-700" role="alert">
      {text}
    </p>
  );
}

function YesNo({
  label,
  question,
  value,
  onChange,
  error,
  note,
}: {
  label: string;
  question: string;
  value: boolean | null;
  onChange: (value: boolean) => void;
  error: string | null;
  note: ReactNode;
}) {
  const name = useId();
  const choice = (v: boolean, text: string) => (
    <label
      className={cx(
        "cursor-pointer rounded-lg border px-4 py-2 text-sm font-medium transition-colors",
        "has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-accent",
        value === v ? "border-accent bg-accent text-white" : "border-zinc-300 bg-white text-zinc-700 hover:border-zinc-400",
      )}
    >
      <input type="radio" name={name} className="sr-only" checked={value === v} onChange={() => onChange(v)} />
      {text}
    </label>
  );
  return (
    <Row>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm">
          <span id={`${name}-label`} className="block font-medium text-zinc-900">
            {label}
          </span>
          <span id={`${name}-q`} className="block text-zinc-600">
            {question}
          </span>
        </div>
        <div
          role="radiogroup"
          aria-labelledby={`${name}-label`}
          aria-describedby={`${name}-q`}
          className="flex items-center gap-2"
        >
          {choice(true, "Yes")}
          {choice(false, "No")}
          {value === null && <span className="text-xs text-amber-700">Not chosen yet</span>}
        </div>
      </div>
      <FieldError text={error} />
      {note}
    </Row>
  );
}

function WholeNumber({
  label,
  question,
  value,
  onChange,
  prefix,
  suffix,
  invalid,
  invalidText,
  preview,
  error,
  note,
}: {
  label: string;
  question: string;
  value: string;
  onChange: (value: string) => void;
  prefix?: string;
  suffix?: string;
  invalid: boolean;
  invalidText: string;
  preview?: string | null;
  error: string | null;
  note: ReactNode;
}) {
  const id = useId();
  return (
    <Row>
      <label htmlFor={id} className="block text-sm font-medium text-zinc-900">
        {label}
      </label>
      <p id={`${id}-q`} className="text-sm text-zinc-600">
        {question}
      </p>
      <div className="mt-2 flex items-center gap-2">
        {prefix && <span className="text-sm text-zinc-500">{prefix}</span>}
        <input
          id={id}
          type="text"
          inputMode="numeric"
          autoComplete="off"
          value={value}
          onChange={(e) => onChange(e.target.value.replace(/[^\d]/g, ""))}
          aria-describedby={`${id}-q`}
          aria-invalid={invalid || !!error || undefined}
          className={cx(
            "w-32 rounded-lg border bg-white px-3 py-2 text-sm text-zinc-900 focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20",
            invalid || error ? "border-red-400" : "border-zinc-300",
          )}
        />
        {suffix && <span className="text-sm text-zinc-500">{suffix}</span>}
        {preview && <span className="text-sm text-zinc-500">= {preview}</span>}
      </div>
      {invalid && <FieldError text={invalidText} />}
      <FieldError text={error} />
      {note}
    </Row>
  );
}

function Reasons({
  options,
  value,
  onChange,
  error,
  note,
}: {
  options: ReasonOption[];
  value: string[];
  onChange: (value: string[]) => void;
  error: string | null;
  note: ReactNode;
}) {
  return (
    <Row>
      <fieldset>
        <legend className="text-sm font-medium text-zinc-900">Accepted refund reasons</legend>
        <p className="text-sm text-zinc-600">Shop Assistant asks the customer for a reason and refunds only for these. Choose at least one.</p>
        <div className="mt-2 flex flex-wrap gap-x-5 gap-y-2">
          {options.length === 0 && <p className="text-sm text-zinc-500">No reasons are available.</p>}
          {options.map((o) => (
            <label key={o.value} className="flex items-center gap-2 text-sm text-zinc-800">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-zinc-300 accent-[var(--color-accent)]"
                checked={value.includes(o.value)}
                onChange={(e) =>
                  onChange(e.target.checked ? [...value, o.value] : value.filter((v) => v !== o.value))
                }
              />
              {o.label}
            </label>
          ))}
        </div>
      </fieldset>
      <FieldError text={error} />
      {note}
    </Row>
  );
}

/* ---------- Where a value came from ---------- */

function Quote({ quote, documentName, page }: { quote?: string; documentName?: string; page?: number }) {
  const where = [documentName, typeof page === "number" ? `page ${page}` : null].filter(Boolean).join(", ");
  if (!quote && !where) return null;
  return (
    <span>
      {quote && <em>&ldquo;{quote}&rdquo;</em>}
      {where && <span> ({where})</span>}
    </span>
  );
}

function SourceNote({
  suggestion,
  source,
  comparing,
  describe,
  holds,
  onUse,
}: {
  suggestion: FieldSuggestion | null;
  source: PolicySource | null;
  comparing: boolean;
  describe: (v: PolicyValue) => string | null;
  holds: (v: PolicyValue) => boolean;
  onUse: (v: PolicyValue) => void;
}) {
  const box = "mt-3 rounded-md bg-zinc-50 px-3 py-2 text-xs leading-relaxed text-zinc-600";

  const applyButton = (option: SuggestionOption) =>
    describe(option.value) !== null && !holds(option.value) ? (
      <button
        type="button"
        onClick={() => onUse(option.value)}
        className="ml-2 rounded font-medium text-accent underline-offset-2 hover:underline"
      >
        Use this value
      </button>
    ) : null;

  if (suggestion) {
    if (suggestion.status === "found") {
      const text = describe(suggestion.value);
      if (text === null) {
        return <p className={cx(box, "bg-amber-50 text-amber-900")}>Not found in your documents.</p>;
      }
      return (
        <p className={box}>
          <span className="font-medium text-zinc-800">
            {comparing ? "Your documents suggest" : "From your documents"}: {text}.
          </span>{" "}
          <Quote {...suggestion} />
          {holds(suggestion.value) ? (
            comparing && <span className="ml-2 text-emerald-700">Same as your current value.</span>
          ) : (
            applyButton(suggestion)
          )}
        </p>
      );
    }
    if (suggestion.status === "conflict") {
      const optionsList = Array.isArray(suggestion.options) ? suggestion.options : [];
      return (
        <div className={cx(box, "bg-amber-50 text-amber-900")}>
          <p className="font-medium">
            {comparing
              ? "Your documents disagree about this value:"
              : "Your documents disagree, so this was left empty. Choose the right value:"}
          </p>
          <ul className="mt-1 space-y-1">
            {optionsList.map((option, i) => (
              <li key={i}>
                <span className="font-medium">{describe(option.value) ?? "Unreadable value"}:</span> <Quote {...option} />
                {applyButton(option)}
              </li>
            ))}
          </ul>
        </div>
      );
    }
    return (
      <p className={cx(box, "bg-amber-50 text-amber-900")}>
        Not found in your documents.{!comparing && " Please fill this in."}
      </p>
    );
  }

  if (source) {
    if (source.origin === "document") {
      return (
        <p className={box}>
          <span className="font-medium text-zinc-800">From your documents.</span> <Quote {...source} />
        </p>
      );
    }
    if (source.origin === "corrected") {
      return (
        <p className={box}>
          <span className="font-medium text-zinc-800">Corrected by you.</span>
          {(source.quote || source.documentName) && (
            <>
              {" "}
              Your documents said: <Quote {...source} />
            </>
          )}
        </p>
      );
    }
    return (
      <p className={box}>
        <span className="font-medium text-zinc-800">Entered by hand.</span>
      </p>
    );
  }

  return null;
}
