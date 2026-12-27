# FleetDesk demo

FleetDesk is a made-up fleet company's own system, with a second application, FinanceHub. It has
screens and APIs and knows nothing about SignalWorx. **Nothing is configured by script**: you
configure SignalWorx in the Studio in front of the customer, then make something happen in FleetDesk.

You need two browser windows, or one normal and one private, so two people can be signed in.

| | Address |
|---|---|
| Studio | https://signalworx-production.up.railway.app/studio/ |
| FleetDesk | https://fleetdesk-production-9e0a7dbf.up.railway.app (user `demo`, password: the `DEMO_PASSWORD` variable of the `fleetdesk` service) |

The first journey is a large truck repair. The others on FleetDesk's screen (repeat work and the
breakdown) do not have a run sheet yet.

## Before the meeting (about 5 minutes)

Each demo starts in a new organisation, so choose an organisation id that has not been used.

1. Sign in to the Studio as your operator account. **Customers**, **Add an organisation**: id
   `acme-fleet`, name `Acme Fleet`, first administrator `alex`, and a first password. **Add**.
2. On `acme-fleet` choose **Manage**, **Add an administrator**: `sam` and a first password.
3. Sign in as `alex`. **People**, **Add a person**: `priya`.
4. Sign in as each of `alex`, `sam` and `priya`, and change the first password (click your name,
   bottom left).
5. As `alex`, **People**, **Propose an approving or publishing role**: `priya`, with `approver`,
   `connector-publisher`, `publisher`, `rule-publisher`. **Propose**.
6. As `sam`, **People**, **Confirm**.
7. In FleetDesk press **Reset data**.

`alex` builds. `priya` checks, publishes and approves. Say so: nobody approves their own work.

## The demo

### 1. The business, with no AI

Show FleetDesk. Quote `Q-1003`: a heavy truck's clutch, 4,200. Press **Submit quote Q-1003**:
it refuses, because nothing is connected to it.

### 2. Connect the business systems (`alex`)

In FleetDesk open **Connection**. In the Studio, **Business systems**, **Connect a system**:

- Name `fleetdesk`. Base address: the one FleetDesk shows. Sign-in **Bearer token**.
- Credential: **Copy the API key** in FleetDesk, paste.
- **Copy FleetDesk's** API description, paste it in the import box, **Import**.
- Remove every operation except `get_quote` and `authorise_repair`.
- Under `authorise_repair`, in **Facts for rules, read from this system**, type:

```
amount = get_quote(quote_id = args.quote_id).amount
vehicle_class = get_quote(quote_id = args.quote_id).vehicle_class
```

Say: "Rules will judge what our system says the amount is, not what the AI says."
**Save draft**, **Back**.

Connect a second system the same way: name `finance`, same address and key, **Copy FinanceHub's**
description, keep only `create_purchase_order`. **Save draft**.

As `priya`: **Business systems**, **Review**, **Publish version**, for each.

### 3. Give it the company's policy (`alex`)

Download the maintenance policy from FleetDesk. **Knowledge and limits**, collection name
`fleet-policy`, choose the file, **Upload**.

### 4. Say what it may do alone (`alex`, then `priya`)

**Autonomy rules**, **Write a rule**, twice, each with **Save draft**:

| Name | Action | Level | When |
|---|---|---|---|
| `repair-limit` | `fleetdesk.authorise_repair` | Act | `amount <= 1500 and vehicle_class != 'heavy'` |
| `purchase-orders` | `finance.create_purchase_order` | Act | `True` |

Leave the approver role as `approver`. As `priya`, **Publish** both.

This is where the 1,500 comes from: the business typed it here. It is not in any code.

### 5. Create the agent (`alex`, then `priya`)

**Agents**, **New agent**:

- Name `quote-checker`
- Purpose `Check a workshop quote and act on it`
- Owner `fleet-operations`
- Document collections `fleet-policy`
- Tools: tick `fleetdesk.get_quote`, `fleetdesk.authorise_repair`, `finance.create_purchase_order`.
  Leave the condition boxes empty: the rules above apply.
- Instructions:

```
1. Get the quote with fleetdesk.get_quote.
2. Search the maintenance policy with knowledge.search and follow it. Name the document in your answer.
3. Authorise the work with fleetdesk.authorise_repair. A person may have to approve it: that is decided for you.
4. Only if the authorisation succeeded, raise the purchase order with finance.create_purchase_order.
Never say work is authorised unless fleetdesk.authorise_repair succeeded.
```

- **Add test case**, request: `In one sentence, what is your job? Do not use any tool.`

**Save draft**, **Run tests**, **Submit for review**. As `priya`, open it and **Approve and publish**.

### 6. Say which business event wakes it (`alex`)

**Events and processes**:

- **Senders**: name `fleetdesk`, **Add sender**. Copy the key; it is shown once.
- **Add a route**: event type `workshop.quote.submitted`, agent `quote-checker`, **Add**.

In FleetDesk, under **Connection**, paste the key and **Save key**.

### 7. Trigger it from the business

In FleetDesk press **Submit quote Q-1003**. As `priya`, open **Inbox** (press **Refresh** after a
few seconds). Show the card: the amount and vehicle class from FleetDesk, and the rule that did not
apply. **Approve**. In FleetDesk the quote turns to **authorised** and a purchase order appears under
FinanceHub. Under **Runs**, show what happened and why.

### 8. Change the policy, see the behaviour change

In FleetDesk press **Reset data**. As `alex`, write the rule `repair-limit` again with When
`amount <= 5000`; as `priya`, publish it. Press **Submit quote Q-1003** again: it is authorised
with nobody asked. No code changed, nothing was restarted.

Then **Reset data** and **Submit quote Q-1001** (a light van, 480) to show a routine case.

## Worth knowing

- With real models the wording of an agent's answer differs from run to run. The rules do not.
- FleetDesk keeps its data and the sender's key in memory. A redeploy loses both: add the sender
  again, or set `SIGNALWORX_EVENT_KEY` on the `fleetdesk` service.
- To run the demo again from nothing, use a new organisation id.

## Run it yourself, and tests

```bash
DEMO_PASSWORD=... SIGNALWORX_URL=http://127.0.0.1:8000 PUBLIC_URL=http://127.0.0.1:8001 uvicorn --factory fleetdesk.app:create_app --port 8001
```

The test only checks the software. It makes the same calls the Studio's screens make, with the
values above, against a scripted model. It never configures anything a customer sees.

```bash
pytest tests
```
