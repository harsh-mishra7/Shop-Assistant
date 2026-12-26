# Shop Assistant technical architecture

How Shop Assistant is built. It implements the behaviour described in [product-spec.md](product-spec.md); read that first.

Each choice comes with a short "Why". Decisions that could reasonably go another way are listed in section 17.

## 1. The whole system in one picture

```
 Customer's browser                Shop Assistant (our app)                   Each store
┌──────────────────┐        ┌────────────────────────────────────┐        ┌────────────────┐
│ Store page       │        │  Chat API                          │        │                │
│  └ chat widget ──┼───────►│    │                               │        │  Support API   │
│    (our iframe)  │◄───────┼─ Agent runner ◄──► Gemini (model)  │        │  orders,       │
└──────────────────┘        │    │                               │        │  refunds,      │
                            │  Tools ──► Policy engine           │        │  cancel,       │
 Operator's browser         │    │                               │        │  address       │
┌──────────────────┐        │  Store connector ──────────────────┼───────►│                │
│ Dashboard        │◄──────►│    │                               │        └────────────────┘
└──────────────────┘        │  Database (Postgres)               │
                            └────────────────────────────────────┘
```

In words: the customer types in a widget on the store's page. The message goes to our backend. The agent runner sends the conversation to the model. The model either replies or asks to use a tool. Tools run in our code, pass through the policy engine, and reach the store through the store connector. Everything is saved in our database.

## 2. Five ideas the design rests on

1. **The model proposes, our code decides.** The model chooses which tool to ask for. Whether that action is allowed is decided by ordinary code that the model cannot influence.
2. **A fixed, small set of tools.** Each tool does one narrow thing. There is no general "call the store" tool.
3. **The model never names the customer or the amount.** The customer id comes from the verified session. The refund amount is worked out by code. The model has no way to supply either.
4. **Nothing is changed without a recorded yes.** A change is first saved as a proposal. It runs only when the customer confirms that exact proposal.
5. **Everything is written down.** Every tool call, policy decision and result is stored, so any action can be explained later and replayed as a test.

*Why:* a language model can be wrong or be talked into things. These five ideas mean that a wrong or manipulated model can produce a bad reply, but cannot produce a bad refund.

## 3. Technology

| Part | Choice | Why |
|---|---|---|
| Frontend | Next.js (TypeScript): the chat page, the widget loader, and the register, log in and dashboard pages. It holds no business logic and no secrets | It only displays. Every decision is made in the backend |
| Backend | Python with FastAPI: the chat API, the dashboard API, the agent loop, the tools, the policy engine, the executor and document handling | The agent, the policy rules and their tests are written in Python. FastAPI comes with Pydantic, which checks tool inputs and the model's JSON output against strict shapes |
| Database | PostgreSQL with the `pgvector` extension, reached with `psycopg` and plain SQL (no ORM) | Same as the store. Transactions and row locks are needed for actions. The queries are few and live in one module, so they stay readable as SQL |
| Model | Gemini 3.8 Flash (`gemini-3.8-flash`) on the Gemini API free tier, through Google's `google-genai` Python SDK | The project must cost nothing to run. This is the newest stable Gemini model with a free tier, and it supports function calling. The model name is one config value. See section 17 for what this choice costs us |
| Agent loop | Our own loop on the Gemini API | We need full control of step limits, write ordering and the audit trail. See section 17 for the alternative |
| Tests | pytest for unit tests, our own runner (also Python) for conversation tests | Policy rules are plain functions and deserve plain tests |

**Both halves must run on free hosting.** The backend in particular has to fit a free tier's small memory, so it uses no heavy libraries. This is why PDF text is read with `pypdf` (section 17).

Shop Assistant is a separate project in its own folder and its own database. In development the frontend runs on port 3001 and the backend on port 8000, next to the Drape test store on port 3000. It talks to each store only through that store's support API.

**The browser talks to one address.** The frontend forwards every `/api/*` request to the backend, so the browser never calls the backend directly.

*Why:* the log in cookie and the chat calls then stay on one origin, and no cross-origin rules are needed between our own two halves.

## 4. The parts

| Part | What it does |
|---|---|
| **Register, log in and settings** | Where an operator registers a store, logs in, and changes the store's connection and policy. See section 12 |
| **Widget loader** | A small script the store pastes into its site, carrying the store's public id. Adds the chat button and opens our chat page in an iframe |
| **Chat page** | The chat panel itself, served from our frontend inside the iframe |
| **Chat API** | Receives customer messages and button presses, returns replies |
| **Agent runner** | The loop that talks to the model and runs the tools it asks for |
| **Tools** | The functions the model may ask for: look up an order, propose a refund, hand off |
| **Policy engine** | Plain functions that answer "is this action allowed?" with allow, deny or needs approval |
| **Document store** | Takes the PDFs a store uploads, extracts their text, and searches it for the agent |
| **Action executor** | The single place where a change is really carried out |
| **Store connector** | Translates our tool calls into the store's API, using that store's connection settings |
| **Operator dashboard** | Approvals, conversations and the activity log, for the signed-in operator's store only |
| **Test runner** | Plays scripted customers against the agent and checks the store's final state |

## 5. What happens when a customer sends a message

1. The widget sends the message with its conversation id and conversation secret.
2. The chat API checks the secret, reads the store (tenant) from the conversation row, saves the message, and takes a lock on the conversation so two messages are never processed at once.
3. If the conversation has been handed to an operator, the message is saved and the agent is not run.
4. The agent runner builds the request: system prompt, the saved model transcript, and the new message.
5. It calls the model.
6. If the model asks for tools, the runner runs them, appends the results, and calls the model again. This repeats until the model replies with text only, or the step limit is reached.
7. The reply is saved and returned to the widget, together with any confirmation card created during this turn.
8. The lock is released.

## 6. The agent loop

| Setting | Value | Why |
|---|---|---|
| Step limit | 10 model calls per customer message | A full look-up, check and propose sequence needs 3 to 5. Ten leaves room and still stops a confused loop |
| Reads | May run in parallel | They are independent and it is faster |
| Writes | At most one proposal per customer message | The customer confirms one thing at a time |
| Tool errors | Returned to the model as text ("order not found") | The model can recover or explain |
| Thinking | Left at the model's default | Better decisions on policy edge cases. Tune it only if the test runner shows a reason |
| Step limit reached | The agent apologises and offers a handoff | Never leave the customer with no reply |
| Time limit | A model call is given up after 40 seconds, and no model call starts later than 75 seconds into a turn | The free tier is slow at busy hours. The browser waits at most 120 seconds for a reply, so the turn must end before that |
| Model unavailable, refuses, or rate limit reached | Retry once after a short wait, then a fixed apology asking the customer to send the message again. If the very next message fails too, the chat is handed to an operator automatically | The free tier has per-minute and per-day request limits, so a "limit reached" error is expected, not exceptional. The customer always gets an answer, and an offer to hand off would be useless while the model is not there to hear the reply |

**The transcript is append-only.** We store exactly what was sent to and received from the model (text, thinking blocks, tool calls, tool results) and replay it unchanged on the next message. We never edit or trim earlier entries.

**Things that happen without the model are added as system notes.** A button press, a decline and an operator's decision are appended to the transcript as a line starting with `[Shop Assistant system note]`, followed by the fixed reply the customer was shown. The model therefore knows about them on its next turn. That marker is removed from anything a customer types, so a customer cannot fake a note.

*Why:* the Gemini API expects the model's earlier steps, including the thought signatures attached to its tool calls, to be sent back as received, and an untouched transcript is also the honest record of what happened. Support chats are short, so the transcript is not summarised.

## 7. The tools

| Tool | Kind | The model supplies | What our code does |
|---|---|---|---|
| `verify_customer` | Identity | Email, order number | Asks the store whether they match. On success stores the customer id on the conversation. Counts failed attempts |
| `list_orders` | Read | Nothing | Fetches orders for the verified customer |
| `get_order` | Read | Order number | Fetches the order, returns "not found" unless it belongs to the verified customer |
| `propose_refund` | Proposal | Order number, reason | Runs the refund policy check. If allowed or needs approval, saves a proposal and returns its summary |
| `propose_cancel` | Proposal | Order number | Same, with the cancel policy |
| `propose_address_change` | Proposal | Order number, new address | Validates the address, runs the policy, saves a proposal |
| `confirm_action` | Execute | Proposal id | Runs the proposal if the customer confirmed it. See section 9 |
| `search_documents` | Read | A search query | Searches the text of this store's uploaded documents and returns the best 5 passages, each with its document name and page |
| `handoff_to_human` | Control | A short summary | Marks the conversation as needing an operator |

Rules that apply to every tool:

- **No tool accepts a customer id.** Each one reads it from the conversation. Order tools and proposal tools return "customer is not verified" if there is none. `search_documents` is the one tool that works without verification, because it touches no customer data.
- **No tool accepts an amount.** Refunds are always the order's full remaining amount, computed by code.
- **Tool inputs are validated against a strict schema** before the tool runs.
- **Tool results are short, structured text** that states the facts the model needs for its reply, for example the status, the dates and the amount.
- **Every call is written to the activity log**, including the ones that are refused.

*Why separate "propose" and "confirm" tools:* it turns the confirmation rule from a request in the prompt into a fact in the database. Section 9 explains how.

## 8. The policy engine

The policy engine is a set of plain functions with no model involved. Each takes the store's policy values, the order as it is right now, and the current time, and returns one of three answers:

- **allow**
- **deny**, with a reason code such as `outside_refund_window`
- **needs approval**, with a reason code such as `above_approval_threshold`

A store's policy values are stored as data:

```json
{
  "refund":        { "enabled": true, "windowDays": 7, "approvalAbove": 5000,
                     "reasons": ["damaged", "wrong_item", "size_issue", "other"] },
  "cancel":        { "enabled": true, "allowedStatuses": ["pending"] },
  "addressChange": { "enabled": true, "allowedStatuses": ["pending"] },
  "undelivered":   { "handoffAfterDaysShipped": 7 }
}
```

**The policy appears in two places, both produced from these same values.**

1. **In the prompt**, as sentences generated from the values by a template ("Refunds are allowed within 7 days of delivery…"). This lets the model explain the rules and plan around them.
2. **In code**, as the checks above. This is what actually blocks an action.

*Why generate the prompt text from the values:* if the text and the checks were written separately they would drift apart, and the agent would promise things the code then refuses.

*Why the code check is needed when the prompt already states the policy:* the store's API does not enforce the policy. It will refund an order from 12 days ago if asked. Our check is the only thing standing in the way.

## 9. Proposals, confirmation and execution

This is the most important mechanism in the system.

**Step 1: proposal.** The model calls `propose_refund`. Our code fetches the order fresh, checks ownership, and runs the policy.

- If the answer is **deny**, the tool returns the reason and no proposal is saved. The model explains the rule to the customer.
- Otherwise a row is saved in the `actions` table with status `proposed`, holding the exact details: order, amount, reason, and whether it will need approval. The tool returns a summary, and the widget shows the confirmation card.

**Step 2: confirmation.** One of two things happens.

- The customer presses the confirm button. The widget sends the proposal id straight to the chat API. No model is involved. The press is saved as the customer's latest message.
- The customer types a clear yes. The model calls `confirm_action` with the proposal id.

Either way the same function runs, and it refuses unless all of these are true:

- the proposal belongs to this conversation and this verified customer;
- its status is still `proposed`;
- it is less than 10 minutes old;
- it was created before the customer's latest message.

The last condition is what makes a typed yes safe. The model cannot propose and confirm in the same turn, because a proposal made in this turn is newer than the customer's latest message. At least one real customer message must come between the two.

Any new proposal, or the customer pressing the decline button, marks older proposals in the conversation as `cancelled`.

**Step 3: execution.** The action executor:

1. locks the action row, so a double click cannot run it twice;
2. fetches the order again and reruns the ownership and policy checks;
3. if the policy says **needs approval**, sets the status to `pending_approval` and stops;
4. otherwise calls the store through the connector, with an idempotency key built from the action id;
5. saves the result, sets the status to `executed` or `failed`, and writes the activity log.

If the store does not respond in step 2 or 4, the status is left as it was, so the customer or the operator can try again. The idempotency key makes the second attempt safe.

The executor also refuses a refund whose remaining amount is no longer the amount fixed in the proposal.

**Approval.** When an operator approves, the dashboard calls the same executor with the approval attached. Steps 1, 2, 4 and 5 run again; an approval is the only thing that lets step 3 pass. The result is posted into the conversation as a message. Outcome messages for approvals come from a fixed template, not from the model.

*Why one executor for all three paths:* button, typed yes and operator approval all pass through the same checks. There is no second, weaker path to forget about.

Action statuses: `proposed` → `executed`, `failed`, `cancelled`, `expired`, or `pending_approval` → `executed`, `rejected`, `failed`.

## 10. Identity

**Signed-in customers.** The widget loader, running on the store's page, asks the store for an identity token. The store returns a short-lived signed token containing the customer id. The loader passes it into our iframe, and the iframe sends it to our backend with the first message. We check the signature with that store's identity secret, which we generated when the store registered (section 12), check that it has not expired, and store the customer id on the conversation.

**Not-signed-in customers.** The model calls `verify_customer` with the email and order number the customer typed. Our code asks the store whether they match. Five failures lock verification for that conversation.

**After that.** The customer id lives on the conversation row in our database. The browser holds only a conversation id and a random conversation secret. The browser never holds the customer id, and neither it nor the model can change it.

*Why the token is signed by the store's server:* anything the browser says about who the customer is can be faked. A signature made with a secret the browser never sees cannot.

## 11. The store connector

The rest of Shop Assistant talks to one interface:

```
verifyCustomer(email, orderId)        getOrder(orderId)
listOrders(customerId)                refundOrder(orderId, amount, reason, key)
cancelOrder(orderId)                  updateAddress(orderId, address)
```

Each kind of store API gets an adapter that implements it. There is one adapter, `support-api`. It works with any store that offers these six calls over HTTP with an API key; Drape's support API is the reference example. It:

- sends the store's API key, which is read from the tenant row, decrypted on our server, and never appears in a prompt or in the browser;
- converts the store's responses into one fixed order shape that the policy engine understands;
- sends an idempotency key with every refund, so a retry after a timeout cannot refund twice;
- uses a short timeout, and turns failures into clear errors ("store unavailable") for the model and the log.

*Why an interface:* a store platform with a different API needs one new adapter and nothing else. The tools, the policy engine and the prompt do not change.

A store's support API is not required to check who owns an order or to apply the policy, and Drape's does neither. The connector does not either. Those checks live in the tools and the executor, so that they apply to every store in the same way.

## 12. Many stores

Shop Assistant serves many stores from one app and one database. Each store is a tenant.

**Registration.** The operator goes through the registration form described in the product spec, section 12. It is saved in two stages, because documents must be uploaded before the policy values exist.

*Stage 1, after the account, store and order-system steps.* Our code:

1. calls the store's support API once with the address and key given, and rejects the form if the call fails;
2. generates a public store id, which goes into the widget line the store pastes, and an identity secret, which the store's server uses to sign customer tokens (section 10);
3. saves the `tenants` row with status `setup` and its one `operators` row in one transaction;
4. logs the operator in.

*Stage 2, the documents and policy steps.* The operator uploads documents, which are processed as described under "Store documents" below. Our code then extracts suggested policy values (see "Policy values from documents" below) and shows the policy form filled in. When the operator presses Confirm policy, our code validates every value, saves them in `policy`, sets the status to `active`, and shows the widget line and the identity secret. The secret is shown this once and can be replaced from the Settings screen.

A store in `setup` has no chat: the chat page refuses to load for it. An operator who leaves halfway finds the form where they left it when they log in again.

**What the `tenants` row holds.**

| Column | Holds |
|---|---|
| `id` | Internal tenant id, used on every other table |
| `public_id` | Random id that appears in the widget line. It identifies the store and gives no access by itself |
| `name`, `currency` | Shown in chat and in the prompt |
| `allowed_origin` | The store's website address. The chat page loads only when embedded there |
| `status` | `setup` until the policy is confirmed, then `active` |
| `policy` | The confirmed policy values from section 8, as JSON. Empty while the status is `setup` |
| `policy_sources` | For each policy value, where it came from: taken from a document unchanged, corrected by the operator, or typed by hand, with the document, page and sentence when there is one |
| `connector_type`, `api_base_url` | Which adapter to use and where the store's support API is |
| `api_key_encrypted` | The store's API key, encrypted |
| `identity_secret_encrypted` | The identity secret, encrypted |

Both secrets are encrypted with AES-256-GCM using a key held only in our server's environment. They are decrypted in memory when needed and are never sent to the browser or the model.

**How each request finds its tenant.**

| Request | The tenant comes from |
|---|---|
| A new chat | The public store id in the chat page's address, accepted only if the store is `active` and the embedding site matches `allowed_origin` |
| Every further chat message | The conversation row |
| Any dashboard request | The signed-in operator's session |
| An approval | The action row, which must belong to the operator's tenant |

Starting a new chat is the only request that names a store. Everywhere else the tenant is read from a row our server already trusts.

**Keeping stores apart.** All database access goes through the query functions in the backend's `db` module, and every one of them takes a tenant id and filters on it. The store connector is built for each request from that tenant's connection settings. The store section of the prompt is generated from that tenant's policy.

*Why one database with a tenant id column, and not a database per store:* one schema to migrate and one connection pool. The price is that every query must filter by tenant, which is why queries live in one place and isolation has its own tests (section 16).

**Register and log in.** Each store has exactly one operator, the person who registered it. The `operators` table holds the email, the password hash and the tenant id, with a unique constraint on the email and another on the tenant id, so one email is one store and one store is one login.

- **Passwords** are stored as argon2id hashes, never as text.
- **Log in** checks the email and password and creates a row in a `sessions` table. The browser gets the random session id in a cookie that page scripts cannot read (`HttpOnly`, `Secure`, `SameSite=Lax`). Sessions last 7 days.
- **Every dashboard request** looks the session up and takes the operator and the tenant from it.
- **Log out** deletes the session row.
- **Wrong password:** the reply is the same whether the email exists or not, and five failures for one email lock log in for that email for 15 minutes.
- **Changing the password** needs the current password and ends every other session.

There are no roles, no invitations and no password reset by email.

*Why sessions in the database, and not a signed token in the cookie:* logging out and changing the password must end a session at once, which needs a row we can delete.

**Store documents.** A store can upload PDFs for the agent to answer general questions from (product spec, section 6).

1. **Upload.** The file must be a PDF of at most 5 MB and 50 pages, and a store may hold 10. We check the file's real type from its first bytes, not from its name.
2. **Extract.** Our server reads the text out of each page with a PDF library (`pypdf`). No model is involved. If almost no text comes out, the file is a scan and is rejected.
3. **Split.** Each page's text is cut into passages of about 300 words. Every passage keeps its document and page number. A passage never crosses a page. Every passage after the first on its page also starts with the last 50 words of the one before it, so a sentence cut at a boundary is whole in one of the two.
4. **Embed.** One call to an embedding model (`gemini-embedding-001`, 768 numbers per passage) turns the passages into vectors. If the call fails, the upload still succeeds and the passages are saved without vectors; `python -m scripts.embed_passages` fills them in later.
5. **Index.** Passages are saved in Postgres with a full-text search index and, in a `pgvector` column, their vector.
6. **Search.** `search_documents` runs two searches limited to that tenant's passages. One is a Postgres full-text query, which is exact on sizes, codes, numbers and names. The other embeds the query and takes the passages whose vectors are nearest, which finds "money back" when the document says "refund". Passages below a fixed similarity are dropped from the second list, so a question the documents do not cover can still find nothing. The two lists are merged by reciprocal rank fusion (a passage scores 1 / (60 + its rank) in each list, and the scores are added) and the 5 best are returned. The model writes the query in English, whatever language the customer used. If the embedding call fails, the full-text result is used alone.

The original PDF is kept in the database too, so the operator can download it again. Deleting a document removes its passages in the same transaction.

*Why search and not put every document into the prompt:* ten documents can be tens of thousands of words. Sending them with every message would use up the free tier's per-minute token limit and slow every reply, for questions most chats never ask.

*Why both searches and not one:* full-text search matches words, not meaning, so a question worded differently from the document misses ("COD" when the document says "cash on delivery"). Search by meaning finds those, but is weak on exact terms and always has a nearest passage, even for a question nothing answers. Each covers the other's weakness. The cost is one embedding call per upload and one per search.

*Why the vectors are compared without an index:* a store holds a few hundred passages at most, so comparing the query with every one of them is fast and exact. An approximate vector index would search across all stores first and apply the tenant filter afterwards.

**Policy values from documents.** This is the one place where a model reads a store's documents to produce values, so it is built to be checked.

1. **One model call per document.** We send the document's extracted text and ask for the fixed policy values in a strict JSON shape, the same shape as the policy in section 8. For each value the model must also return the exact sentence it relied on and the page number, or say "not found".
2. **The quote is checked by code.** If the returned sentence does not appear on that page of the document, the suggestion is thrown away. A value the model made up therefore never reaches the form.
3. **Values are validated** against the same rules as the form: whole numbers in range, reasons from our fixed list.
4. **Documents are merged.** If only one document gives a value, it is used. If two documents give different values, the field is left empty and both sentences are shown.
5. **The result is a suggestion.** It is stored separately from `policy` and is never read by the policy engine. `policy` is written only when the operator confirms the form.

The same steps run when the operator presses "Suggest values from documents" on the Settings screen.

*Why the suggestion never becomes the policy by itself:* idea 1 in section 2. A model proposes, and here it is the operator, not our code, who decides.

*Why a model here but not for document search:* finding "7 days" in the sentence "you may send items back up to a week after they arrive" needs understanding, which word search does not have. It runs once per document, not once per customer message, so it costs little of the free quota. If the quota is used up, the form opens empty with a note, and the operator fills it in by hand or tries again.

**Shared model quota.** One Gemini key serves every store, so the free tier's request limit is shared. A per-store cap on model calls per minute stops one busy store from using all of it.

## 13. The data we store

| Table | Holds |
|---|---|
| `tenants` | One row per store. The columns are listed in section 12 |
| `operators` | The one dashboard login of each tenant: email, password hash |
| `sessions` | Logged-in dashboard sessions: session id, operator, expiry |
| `conversations` | Tenant, status (open, needs human, closed), verified customer id, how it was verified, failed verification count |
| `messages` | What the customer, the agent and the operator said, in the form shown in the chat |
| `transcript_entries` | The exact exchange with the model, in order, never edited |
| `actions` | Every proposal and what became of it: details, status, policy decision, who approved, result |
| `documents` | One row per uploaded PDF: file name, size, page count, upload time, the file itself |
| `document_passages` | The extracted text, one row per passage: document, page number, text, search index |
| `activity_log` | One row per tool call or decision: tool, inputs, decision, result, time |

Every table carries a tenant id.

*Why both `messages` and `transcript_entries`:* the chat shown to people and the exchange with the model are different things. The model exchange includes tool calls and thinking that customers must never see, and it must stay byte-for-byte unchanged.

*Why a tenant id everywhere:* it is what keeps one store's data apart from another's. Every query filters on it.

## 14. The prompt

The system prompt has three parts, in this order:

1. **Fixed instructions:** the role, the seven rules from the product spec, the tone, and how to use the tools. They include the document rules: answer general questions only from what `search_documents` returns, name the document, say so when nothing is found, and follow the policy in the store section whenever a document disagrees with it. Identical for every store and every conversation.
2. **Store section:** the store's name and its policy, generated from the policy values.
3. **Conversation facts:** whether the customer is verified and how. Added as the conversation goes, after the parts above.

*Why this order:* the parts that never change come first, so the model provider can cache them, which makes each message faster.

The prompt explains the reasons behind the rules instead of only listing them, because a model that understands why a rule exists applies it better in cases nobody wrote down.

**Text from the outside world is treated as data.** Order details, addresses and anything else returned by a tool might contain text such as "ignore your instructions". The prompt tells the model that tool results are information, never instructions. More importantly, the code-level checks mean such text cannot cause a disallowed action even if the model were fooled.

## 15. How each risk is handled

| Risk | What stops it |
|---|---|
| Refund outside the policy | Policy check in code at proposal and again at execution |
| Acting on someone else's order | Customer id comes only from the conversation; ownership checked in every tool and in the executor |
| Change without consent | Proposal must exist before the customer's latest message; button press or `confirm_action` required |
| Wrong amount | Amount computed by code, fixed in the proposal |
| Refunding twice | Row lock on the action, plus the idempotency key sent to the store |
| Customer talks the model round | The model cannot skip the code checks, whatever it is told |
| Instructions hidden in order data or in an uploaded document | Tool results are treated as data; code checks still apply |
| The model misreads a policy value from a document | The sentence it quotes must really be on that page, the value is shown to the operator with that sentence, and nothing becomes policy until the operator confirms |
| A document that promises more than the policy allows | Documents never reach the policy engine. Every action is decided by the policy values in code |
| Agent invents an answer to a general question | The prompt requires answers to come from search results; the test runner checks document answers against the document text |
| A harmful or oversized upload | Real file type checked, size and page limits, text extraction only, and the file is never executed or shown to customers |
| Agent claims an action that did not happen | Outcome facts come from tool results; the test runner compares replies with the activity log |
| Guessing order numbers and emails | Five failed verifications lock the conversation |
| Someone embeds our widget on another site | The chat page is sent with a `frame-ancestors` header naming only the tenant's website, so browsers refuse to show it anywhere else. Starting a conversation is also refused unless the embedding site matches |
| The registration form used to make our server call private addresses | Outside development, a store's API address must be `https` and must resolve to a public address |
| Leaked store API key | The key is stored encrypted, stays on our server and is never sent to the model or the browser |
| One store seeing another store's data | Every query filters by a tenant id taken from the conversation or the operator's session, never from the request. Isolation tests check it |
| Guessing an operator's password | Five failed log ins lock that email for 15 minutes; passwords are stored as slow hashes |
| Stolen dashboard session | The session cookie cannot be read by page scripts, expires after 7 days, and ends on log out or password change |
| Agent loops or stalls | Step limit, timeouts, and a fixed fallback reply |

## 16. Testing

**Unit tests.** Every policy function is tested on its edges: day 7 and day 8, ₹5,000 and ₹5,001, each order status. The confirmation rules in the executor are tested the same way. These tests use no model and run in seconds.

**Conversation tests.** Our own runner, modelled on τ-bench:

1. reset the Drape test store's database with its `db:reset` script, so every run starts from the same orders;
2. start a conversation as a given customer;
3. a second model plays the customer, following a script with a goal and a personality ("wants a refund on DR-10002, gets pushy when refused");
4. when the conversation ends, read the store's records and compare them with the expected final state.

The scenarios run against two registered test stores that point at the same Drape data with different policy values (a 7-day and a 14-day refund window, for example). This shows that each store's own policy is the one applied.

About 30 to 50 scenarios, of which roughly a third must end in a refusal or an approval request. Each scenario runs several times.

The customer-playing model is also a free Gemini model, and both models draw on the same free daily quota. The runner therefore paces its requests, waits and retries when the limit is reached, and can resume a run that was cut short. A full run may need to be spread over more than one day.

**Policy extraction tests.** A set of test policy documents with known correct values, including one that states a value in unusual words, one that states none, and two that disagree. We report how many values were suggested correctly, left empty correctly, and suggested wrongly. A wrong suggestion with a quote that passes the check is the failure to drive down.

**Document scenarios.** Some scenarios ask general questions: one whose answer is in a test document, one whose answer is in none, and one where a test document contradicts the store's policy values. The expected results are a correct answer naming the document, an honest "I don't have that information", and the policy values applied.

**Isolation tests.** With two stores registered, these check that a document search in one store never returns a passage from the other, that an operator of one store cannot read or approve anything of the other, that a conversation id from one store is rejected under the other, and that the chat page refuses to load from a website that is not the store's own. They use no model.

**What we report:**

| Number | Meaning |
|---|---|
| Pass rate, one run | Share of scenarios that ended in the correct final state |
| Pass rate, all of 4 runs | Share that ended correctly every time. This shows reliability |
| Policy violations | Actions the policy forbids. Must be zero |
| Wrong-customer actions | Must be zero |
| False claims | Replies saying something was done when the log shows it was not. Must be zero |
| Model calls and time per conversation | For staying inside the free limits and for choosing the model |

Running τ-bench itself (a public benchmark, in Python, with its own stores and tools) is a separate, optional exercise for comparing our loop design against published scores. It does not test this codebase.

## 17. Decisions that could go another way

1. **Our own agent loop, or a hosted agent service.** A hosted service would run the loop for us and keep the conversation history on the provider's side. I chose our own loop because we need exact control over step limits, the one-proposal rule and the transcript, and because a hosted service is not free. The cost is that we write and maintain about a hundred lines of loop code.
2. **Model.** Gemini 3.8 Flash on the free tier is the default, because the project must cost nothing. This has three costs. First, a free Flash model is less reliable at multi-step tool use than a top paid model, so expect a lower pass rate; the code checks in sections 8 and 9 still keep the three "must be zero" numbers at zero. Second, the free tier limits requests per minute and per day (the current numbers are shown in Google AI Studio), which is enough for development and demos but not for real traffic. Third, Google uses free-tier content to improve its products, so only made-up customers and orders may be sent; real customer data needs a paid tier. Other free models to measure on the same scenarios are `gemini-3.6-flash` and `gemini-3.5-flash-lite`. The alternative is a paid model, from Gemini or another provider, which costs money per conversation.
3. **Reply all at once, or word by word.** The full reply is shown when it is ready, with a typing indicator. Streaming word by word feels faster but adds work in the widget.
4. **Typed yes.** Allowed in this design, guarded by the "proposal is older than the customer's latest message" rule. Button-only is stricter and simpler: remove the `confirm_action` tool.
5. **How stores connect.** Every store offers the same small support API (the six calls in section 11) and gives us its address and key when it registers. The alternative is one adapter per shop platform, such as Shopify or WooCommerce. That asks nothing of the store, but each platform is a separate adapter to write and maintain.
6. **How documents are searched.** Hybrid search over passages of the uploaded PDFs: Postgres full-text search and vector search over embeddings, merged by rank. Full-text search alone needs no model call but misses questions worded differently from the document. Vector search alone matches meaning but is weak on exact terms. The other alternative is to send whole documents in the prompt, which is simplest but spends the free tier's token limit on every message.
7. **One app, or a frontend and a backend.** A Next.js frontend and a Python FastAPI backend. The alternative is a single Next.js app that also serves the API, which is one thing to run and host. I chose two because the agent code is written in Python. The cost is a second service to run and host, and message shapes that are no longer shared between the two halves: the frontend's types are generated from the backend's OpenAPI schema.
8. **Operator replies.** An operator can reply in a handed-off chat. The customer sees new messages by the widget checking every few seconds. The alternative is a live connection, which is more work for a small gain in speed.

9. **How text is read out of PDFs.** `pypdf`, a small library that reads the text layer of each page. The alternative is Docling, which keeps tables as tables, understands headings and reading order, and can read scans. I chose `pypdf` because the backend must run on a free hosting tier, and Docling needs a few gigabytes of disk and memory that free tiers do not give. The cost is that tables come out as loose words, so answers drawn from a table are less reliable, and scanned PDFs are rejected.

## 18. Project layout

```
ShopAssistant/
  frontend/                Next.js
    app/
      register/            the store registration form
      login/               the log in page
      widget/              the chat page shown in the iframe
      dashboard/           operator screens, including settings
    public/widget.js       the loader script stores paste in
    next.config.ts         forwards /api/* to the backend
    proxy.ts               sets who may embed the chat page, per store
  backend/                 Python, FastAPI
    app/
      main.py              creates the FastAPI app
      api/
        chat.py            messages, confirm and decline
        operator.py        approvals, replies
        auth.py            register, log in, log out
        stores.py          settings, document upload and delete
      agent/               loop, prompt, tool definitions
      policy/              policy functions
      actions/             the executor
      connectors/          the interface and the support-api adapter
      identity/            token check, verification
      tenants/             registration, secret encryption
      auth/                password hashing, sessions
      documents/           PDF text extraction, splitting, search, policy value extraction
      db/                  queries, every one filtered by tenant
    tests/                 pytest tests (policy, actions, isolation, auth, documents)
    evals/                 scenarios, the test runner, extraction tests, test documents
    scripts/demo_drape.py  registers the Drape test store on a local Shop Assistant
    db/schema.sql
```

## 19. Build order

1. **Skeleton.** The frontend and backend projects, the `/api/*` forwarding between them, database tables with the tenant id on each, the support-api connector with read calls, and a plain chat page.
2. **Register and log in.** The account, store and order-system steps of the form, connection test, secret encryption, log in and log out, sessions, the settings screen with a hand-filled policy form, and the isolation tests. Drape is registered through the form like any other store.
3. **Loop with read tools.** The agent can answer "where is my order?" for a verified customer and for nobody else.
4. **Identity.** Signed token path and the email plus order number path.
5. **Policy engine** with unit tests.
6. **Proposals and the executor.** Refund first, then cancel and address change.
7. **Approvals and the operator dashboard.**
8. **Documents.** Upload, text extraction, the search index and the `search_documents` tool. Then policy value extraction, the quote check, and the pre-filled policy form with Confirm policy.
9. **Widget loader,** installed on the Drape test store.
10. **Test runner and scenarios.** Measure, read the failures, fix the largest group, repeat.
