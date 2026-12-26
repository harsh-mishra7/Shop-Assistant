# Shop Assistant architecture, simplified

The main architecture of Shop Assistant in two parts: what a store gives us and how we store it, then what a customer can do and how each message is processed. Details such as login, limits and edge cases are left out; they are in [technical-architecture.md](technical-architecture.md).

Shop Assistant is a support chat assistant for online stores. It answers customers' questions and can refund an order, cancel an order or change a delivery address, always inside the store's own policy.

---

# Part 1. The store side

## 1. What the store owner does in the dashboard

The store owner gives Shop Assistant three things, in this order.

| # | What | What the owner does | What Shop Assistant uses it for |
|---|---|---|---|
| 1 | **APIs** | Enters the address and key of the store's support API | The agent's tools: looking up orders and making changes |
| 2 | **Documents** | Uploads the store's policy documents as PDFs: refund policy, shipping guide, FAQ, size chart | Answering customers' general questions, and suggesting the policy values in step 3 |
| 3 | **Policy values** | Checks a short form that Shop Assistant has already filled in from the documents, corrects what is wrong, and confirms | The rules that decide whether an action is allowed |

The policy values are a fixed set that every store must have:

- which actions are switched on (refund, cancel, address change);
- the refund window in days;
- the amount above which a refund needs the owner's approval;
- the accepted refund reasons;
- how many days after shipping an undelivered order is passed to a person.

The owner never writes JSON. They confirm a form, and we save the result as JSON.

After setup the owner uses the same dashboard to approve refunds that need approval, reply in chats that were handed to a person, and read the log of everything the agent did.

## 2. How we take in and store each one

```
 Store owner gives        We process                  We store (Postgres)          Used by
┌──────────────────┐   ┌───────────────────────┐   ┌──────────────────────────┐   ┌───────────────────────┐
│ APIs             │──►│ Test call,            │──►│ Store row:               │──►│ Tools, through the    │
│ address + key    │   │ encrypt the key       │   │ address, encrypted key   │   │ store connector       │
└──────────────────┘   └───────────────────────┘   └──────────────────────────┘   └───────────────────────┘
┌──────────────────┐   ┌───────────────────────┐   ┌──────────────────────────┐   ┌───────────────────────┐
│ Documents        │──►│ Extract text,         │──►│ Passages table,          │──►│ Document search       │
│ PDF files        │   │ split into passages   │   │ with a search index      │   │ (general questions)   │
└──────────────────┘   └──────────┬────────────┘   └──────────────────────────┘   └───────────────────────┘
                                  │ a model suggests
          ┌───────────────────────┘ values, with quotes
          ▼
┌──────────────────┐   ┌───────────────────────┐   ┌──────────────────────────┐   ┌───────────────────────┐
│ Policy values    │──►│ Owner confirms,       │──►│ Store row:               │──►│ Policy engine (code)  │
│ pre-filled form  │   │ we validate           │   │ policy JSON              │   │ + policy text in the  │
└──────────────────┘   └───────────────────────┘   └──────────────────────────┘   │ prompt                │
                                                                                  └───────────────────────┘
```

### APIs

1. We call the store's API once with the address and key. If the call fails, the connection is not accepted.
2. We save the address and the key on the store's row in the database. The key is encrypted and never reaches the browser or the model.
3. At chat time, a **store connector** turns the agent's tool calls into calls to this API.

The store's API must offer six calls: verify a customer, list orders, get an order, refund, cancel, and update an address.

### Documents

1. **Extract.** Our server reads the text out of each PDF page. No model is involved.
2. **Split.** The text is cut into passages of about 300 words. Each passage keeps its document name and page number, and starts with the last 50 words of the passage before it.
3. **Embed.** An embedding model turns each passage into a vector that stands for its meaning.
4. **Index.** The passages are saved in Postgres with a full-text search index and their vector.

At chat time the agent searches these passages with one tool, `search_documents`. It searches by words and by meaning, merges the two results, and returns the five best passages for that store.

### Policy values

1. **Suggest.** For each document, a model reads the extracted text and returns the fixed policy values, each with the exact sentence it relied on and the page number.
2. **Check the quote.** Our code checks that the sentence really is on that page. If it is not, the suggestion is thrown away.
3. **Show the form.** Every value found is already filled in, with its source sentence under it. A value that was not found, or on which two documents disagree, is left empty.
4. **Confirm.** The owner leaves correct values alone, overwrites wrong ones, fills empty ones, and confirms.
5. **Save.** The confirmed values are saved as one JSON value on the store's row:

```json
{
  "refund":        { "enabled": true, "windowDays": 7, "approvalAbove": 5000,
                     "reasons": ["damaged", "wrong_item", "size_issue", "other"] },
  "cancel":        { "enabled": true, "allowedStatuses": ["pending"] },
  "addressChange": { "enabled": true, "allowedStatuses": ["pending"] },
  "undelivered":   { "handoffAfterDaysShipped": 7 }
}
```

The policy JSON is used in two places, both produced from the same values:

- **In code.** The policy engine reads the numbers and answers allow, deny or needs approval. This is what actually blocks an action.
- **In the prompt.** A template turns the values into sentences ("Refunds are allowed within 7 days of delivery"), so the agent can explain the rules.

**Documents inform, policy values decide.** The model's suggestions are never rules. Only the values the owner confirmed are enforced, and a document can never change what the agent is allowed to do.

### Where everything lives

| Given by the store | Stored as | Read by |
|---|---|---|
| API address and key | Columns on the store's row, key encrypted | Store connector |
| Documents | `documents` (the PDF) and `document_passages` (the text and its search index) | `search_documents` tool |
| Policy values | `policy` JSON column on the store's row | Policy engine and the prompt |

Every table carries the store's id, and every query filters on it, so one store never sees another store's data.

---

# Part 2. The customer side

## 3. What the customer can do

A chat button sits on the store's website. In the chat the customer can:

| The customer wants to | Shop Assistant does |
|---|---|
| Ask a general question (shipping, sizes, how returns work) | Answers from the store's documents |
| Know where an order is, or see past orders | Looks it up through the store's API |
| Get a refund | Refunds it if the policy allows, or sends it to the store owner for approval |
| Cancel an order | Cancels it if it has not shipped |
| Change the delivery address | Changes it if the order has not shipped |
| Talk to a person | Hands the chat to the store owner |

Before anything about an order, the customer must be known: either they are signed in to the store, or they give their email and an order number that match. General questions need no check.

## 4. How a message is processed

```
 Customer ──message──► Chat API ──► Agent loop ◄──────────────► Gemini model
 (widget)                              │        conversation in,
                                       │        reply or tool request out
               ┌───────────────────────┼────────────────────────┐
     general question            order question            change request
               ▼                       ▼                        ▼
       search_documents           Order tools              Propose tools
               │                       │                        │
               ▼                       ▼                        ▼
       Document passages        Store connector            Policy engine
                                       │                        │ allowed
                                       ▼                        ▼
                                  Store's API ◄──────────── Executor
                                                     (after the customer says yes)
```

1. **The widget sends the message** to our Chat API, which saves it and finds the store from the conversation.
2. **The agent loop builds the request:** the system prompt (fixed instructions plus this store's policy as text), the conversation so far, and the new message.
3. **It calls the model.** The model either writes a reply or asks for a tool.
4. **If it asks for a tool,** our code runs the tool, adds the result to the conversation, and calls the model again. This repeats, up to 10 times, until the model replies with text.
5. **The reply is saved and sent back** to the widget.

What the tool does depends on the kind of request.

### A general question

The model calls `search_documents` with a search query. Our code searches that store's passages and returns the five best. The model answers from them and names the document. If nothing relevant comes back, it says it does not have that information and offers a person.

### A question about an order

The model calls an order tool such as `get_order`. Our code takes the customer's id from the verified conversation, never from the model, and calls the store's API through the store connector. An order that belongs to someone else is reported as not found.

### A change: refund, cancel or address

This is the most important path. It has three steps, and the model controls none of the decisions.

1. **Propose.** The model calls `propose_refund`. Our code fetches the order fresh and runs the **policy engine** on the store's policy JSON.
   - *Deny:* the tool returns the reason, and the agent explains the rule.
   - *Allow* or *needs approval:* a proposal is saved, and the customer sees a confirmation card with the exact action and amount.
2. **Confirm.** The customer presses the button or clearly types yes. Nothing changes without this.
3. **Execute.** The **executor** fetches the order again, reruns the policy check, and then:
   - if the policy says *needs approval*, it waits for the store owner to approve in the dashboard;
   - otherwise it calls the store's API and records the result.

The agent tells the customer something was done only after the store's API confirmed it.

## 5. Why a wrong model cannot cause a wrong refund

A language model can be wrong or be talked into things. The design assumes that, and rests on three rules.

- **The model proposes, our code decides.** The model chooses which tool to ask for. Whether the action is allowed is decided by the policy engine, which the model cannot influence.
- **The model never names the customer or the amount.** The customer comes from the verified conversation, and the amount is worked out by code.
- **Nothing changes without a recorded yes.** A change is first saved as a proposal and runs only when the customer confirms that exact proposal.

Every tool call, policy decision and result is written to an activity log, so any action can be explained afterwards.

## 6. The parts, in one table

| Part | What it does |
|---|---|
| **Dashboard** | Where the store owner connects the API, uploads documents, confirms the policy, and approves requests |
| **Document store** | Extracts text from PDFs, splits it into passages, and searches them |
| **Chat widget and Chat API** | Carries messages between the customer and our backend |
| **Agent loop** | Talks to the model and runs the tools it asks for |
| **Tools** | The fixed set of things the model may ask for: search documents, look up orders, propose a change, hand off |
| **Policy engine** | Plain code that answers allow, deny or needs approval from the policy JSON |
| **Executor** | The single place where a change is really carried out |
| **Store connector** | Turns tool calls into calls to the store's API |
| **Database (Postgres)** | Stores, documents and passages, conversations, proposals and the activity log |
| **Model (Gemini)** | Understands the customer, chooses tools and writes replies |
