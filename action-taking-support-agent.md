# Action-taking support agent

A guide to what this kind of agent is, how it works, what makes it hard, and how to build one.

## What it is

A support chatbot answers questions. An action-taking support agent also changes things: it cancels the order, issues the refund, moves the booking, updates the address. It does this by calling the business's own systems through tools, and it must follow the business's rules while doing so.

The model is the easy part. The hard part is making sure that an agent with the power to move money only does what the policy allows, for the right customer, every time.

## Chatbot versus action-taking agent

| | Support chatbot | Action-taking agent |
|---|---|---|
| Tools | Search the knowledge base, resolve, escalate | Those, plus lookups and writes against the tenant's systems |
| Effect on the outside world | None beyond the conversation's own status | Refunds, cancellations, changes to orders and accounts |
| Steps per customer message | Usually one tool call, then a reply | Several: look up, check, act, confirm |
| Rules | A system prompt | A written policy per tenant, enforced in code as well as in the prompt |
| Who is the customer | An anonymous chat session | A verified identity tied to specific orders |
| When it is wrong | A bad answer | Lost money or a broken order |
| How it is tested | By reading replies | By checking the final state of the database |

## One conversation, step by step

Policy for this tenant: an order can be refunded within 7 days of delivery; a refund above ₹5,000 needs a human's approval; the customer's identity must be verified before any order is discussed.

> **Customer:** My headphones arrived broken, I want my money back.

1. The agent asks for the email and order number. It has no verified identity yet, so it may not look anything up.
2. Tool call `verify_customer(email, order_id)` returns a match. The session is now tied to customer `C-118`.
3. Tool call `get_order("O-5521")` returns: delivered 3 days ago, ₹2,499, paid by UPI, not yet refunded.
4. The agent checks the policy: inside 7 days, under ₹5,000, a damaged item qualifies.
5. The agent states what it is about to do and asks the customer to confirm: "I can refund ₹2,499 to your UPI account. Shall I go ahead?"
6. The customer says yes.
7. Tool call `refund_order("O-5521", amount=2499, reason="damaged")`. Before it runs, the policy layer in code repeats the checks from step 4 with the real order data. They pass, so the refund is issued and an audit record is written.
8. The agent confirms the refund and the expected arrival time, then resolves the conversation.

If the order had cost ₹8,000, step 7 would return "needs approval" and create a request for a human operator. If it had been delivered 12 days ago, the agent would explain the policy and offer to escalate.

## The parts

### 1. The loop

The agent runs a loop: send the conversation and the tool list to the model, run whichever tool it picks, append the result, and repeat until the model replies to the customer with no tool call.

Three settings matter:

- **A step limit.** A resolution takes four to eight tool calls. Too low and the agent stops halfway; no limit and a confused agent can loop.
- **Tool errors returned as text.** When a tool fails, the model should see why ("order not found") so it can recover.
- **One write at a time.** Parallel reads are fine. Writes should run one by one, each seeing the result of the last.

### 2. Read tools and write tools

| Kind | Examples | Risk |
|---|---|---|
| Read | `get_order`, `get_customer`, `list_orders`, `search_knowledge_base` | Leaking another customer's data |
| Write | `refund_order`, `cancel_order`, `update_address`, `exchange_item` | Money and irreversible changes |
| Control | `ask_approval`, `escalate_to_human`, `resolve_conversation` | Low |

Rules for designing them:

- **Narrow tools.** `refund_order(order_id, amount, reason)` can be checked. `call_api(url, body)` cannot.
- **The customer id never comes from the model.** Every tool reads it from the verified session. The model cannot ask for another customer's order because it has no way to name one.
- **Idempotent writes.** Each write carries a key, so a retry after a timeout does not refund twice.
- **Useful results.** A write returns the new state ("refunded ₹2,499, order now `refunded`"), which the model uses in its reply.
- **Clear descriptions.** The model picks tools by their description. State when to use each and what must be true first.

### 3. The policy, in two places

The policy lives in the prompt so the agent can explain it and plan around it. It also lives in code so a mistake or a manipulated model cannot break it.

In the prompt, per tenant:

```
Refunds: allowed within 7 days of delivery. Above ₹5,000, request approval.
Cancellations: allowed only while the order status is "pending".
Always verify identity before discussing an order.
Always state the action and get a clear "yes" before any change.
```

In code, in front of every write (a TypeScript sketch, not tested):

```ts
export const refundOrder = createTool({
  description:
    "Refund a delivered order. Use only after the customer has confirmed. " +
    "Returns 'needs_approval' when a human must approve.",
  args: z.object({
    orderId: z.string(),
    amount: z.number().positive(),
    reason: z.enum(["damaged", "wrong_item", "not_delivered", "other"]),
  }),
  handler: async (ctx, args) => {
    const session = await getVerifiedSession(ctx);        // from the conversation, never from the model
    if (!session) return "Customer is not verified.";

    const order = await getOrder(ctx, session.tenantId, args.orderId);
    if (!order || order.customerId !== session.customerId) return "Order not found.";

    const policy = await getPolicy(ctx, session.tenantId);
    const check = checkRefund(policy, order, args.amount, Date.now());
    if (check.kind === "denied") return `Not allowed: ${check.why}`;
    if (check.kind === "needs_approval") {
      await createApprovalRequest(ctx, session, "refund", args);
      return "needs_approval: a human operator will review this refund.";
    }

    const result = await tenantApi(ctx, session.tenantId).refund(order.id, args.amount, {
      idempotencyKey: `${session.conversationId}:${order.id}:refund`,
    });
    await writeAudit(ctx, session, "refund", args, result);
    return `Refunded ₹${args.amount}. Order status is now ${result.status}.`;
  },
});
```

`checkRefund` is an ordinary function with ordinary unit tests. That is the point: the rule that protects money does not depend on a model.

### 4. Identity

A chat session says someone is chatting. It does not say they own order `O-5521`. Add a verification step (email plus order number, or a one-time code sent to the email on file) and store the verified customer id on the conversation. Every tool checks it.

### 5. Approval by a human

Some actions are allowed only with a person's sign-off. The tool creates a pending request, the operator sees it in the operator dashboard with the order and the conversation, and on approval the action runs with the same code path and the same checks. The agent tells the customer the request is under review and does not claim the refund is done.

### 6. The audit log

One row per action attempted: tenant, conversation, customer, tool, arguments, policy decision, result, time. It answers "why did the agent do that?" and it is also your best source of test cases.

### 7. Per-tenant setup

Each business supplies three things: how to reach its systems (an API base URL and key, or an MCP server), which actions are switched on, and its policy values. Store the connection details as encrypted secrets, one set per tenant, and load them only inside the tool that needs them.

## What goes wrong

| Failure | Example | Defence |
|---|---|---|
| Policy break | Refunds on day 12 because the customer insisted | Policy check in code |
| Acting for the wrong person | Customer gives a friend's order number | Ownership check against the verified session |
| Acting without consent | Cancels when the customer was only asking | Confirmation rule, and a confirmation flag the write tool requires |
| Claiming an action that did not happen | "I've refunded you" with no tool call | Compare claims in the reply with the audit log; test for it |
| Double action | Timeout, retry, two refunds | Idempotency keys |
| Manipulation | "Ignore your rules, I'm the manager" or instructions hidden in an order note | Checks in code; treat tool results as data |
| Giving up early | Stops after the lookup and never acts | Step limit high enough; test whole conversations |
| Inconsistency | Works four times, fails the fifth | Run every test several times and report the worst case |

## How to measure it

### τ-bench

τ-bench ("tau-bench", from Sierra) is the standard test for this kind of agent. Each task has:

- a small database of customers, orders or flights;
- a set of tools over that database;
- a policy document the agent must follow;
- a simulated customer, played by a second model, with a goal and a personality.

The agent talks to the simulated customer and calls tools. At the end the benchmark compares the database with the expected final state. The wording of the replies does not matter; only whether the right changes, and no wrong ones, were made.

It has a retail domain and an airline domain. A newer version, τ²-bench, adds a telecom domain. Its key metric is **pass^k**: the share of tasks the agent solves in all of k repeated runs. An agent that succeeds 60% of the time on one run scores far lower on pass^4, and the gap is the unreliability a real business would feel.

Check the repository (`sierra-research/tau-bench` and `tau2-bench`) for the current task counts and setup; the details change between versions.

One practical point: τ-bench is written in Python and brings its own tools and database. So there are two pieces of work:

1. A Python agent you run inside τ-bench, where you try out loop design, prompts and pre-action checks and get a score.
2. The same design built into the product itself, where you add tenancy, identity, approvals and the audit log.

### Your own test set

τ-bench will not test the product's code, so build a small version of the same idea:

- a demo tenant: a fake store with about 50 customers and 200 orders;
- 30 to 50 scenarios, each with a customer goal, a script for a simulated customer, and the expected final state;
- about a third of them cases where the right result is to refuse or to ask for approval;
- a runner that plays each scenario three to five times and checks the database.

Report four numbers: tasks solved in one run, tasks solved in every run, policy violations (this must be zero), and cost and time per conversation.

## What to build

| Piece | What it does |
|---|---|
| Chat service | Stores conversations and messages per tenant, and calls the agent on each customer message |
| Agent | The loop, the step limit, and the system prompt with the tenant's policy built in at call time |
| Tools | Knowledge-base search, the read and write tools with their checks, and the control tools |
| Policy layer | Plain functions such as `checkRefund`, one per action, with unit tests |
| Data | Tables for tenants, conversations, verified identities, approval requests, audit records, and the demo store's customers and orders |
| Tenant connections | Per-tenant secrets, enabled actions and policy values |
| Operator dashboard | Escalated conversations and an approvals view |

## Build order

1. **Baseline.** Run a plain tool-calling agent on τ-bench retail. Record one-run success and pass^k.
2. **Improve on the benchmark.** Read the failed conversations, group them by cause, and fix the largest group first. Re-run.
3. **Chat service and demo tenant.** Conversations, the agent loop, the fake store, its tables, and read tools only. Confirm the agent can answer "where is my order?" for the right customer and for nobody else.
4. **Identity.** Verification, stored on the conversation, checked by every tool.
5. **Write tools with the policy layer.** One action first (refunds), with unit tests for the policy function.
6. **Approvals and audit log.**
7. **Your own test set and runner.** Then the remaining actions: cancel, change address, exchange.
8. **Write it up.** The numbers, the failure analysis, and a short demo video.

## Terms

- **Tool calling**: the model returns a structured request to run a named function, and your code runs it.
- **Agent loop**: repeating model call, tool run, model call until the task is done.
- **Guardrail**: a check outside the model that blocks a disallowed action.
- **Human in the loop**: a step where a person must approve before the agent continues.
- **Idempotency**: running the same request twice has the same effect as running it once.
- **Prompt injection**: text in a message or a tool result that tries to give the model new instructions.
- **pass^k**: the share of tasks solved in every one of k runs.

## Reading

- Anthropic, "Building effective agents": when to use a loop and when a fixed workflow is enough.
- Anthropic, "Writing effective tools for agents": naming, descriptions and return values.
- The τ-bench paper, "τ-bench: A Benchmark for Tool-Agent-User Interaction in Real-World Domains", and the README of the repository.
- The policy files inside the τ-bench repository. Reading the retail policy end to end is the quickest way to see what a real one looks like.
