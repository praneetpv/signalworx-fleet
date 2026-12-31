# FleetDesk demo

FleetDesk is a made-up fleet company's own system, with its repair yard, a finance application
(FinanceHub), an insurer (InsureCo) and a parts supplier (PartsHub, an MCP server). They have
screens and APIs and know nothing about SignalWorx. All of these are served by one demo program. **Nothing is configured by script**: you
configure SignalWorx in the Studio in front of the customer, then make something happen in FleetDesk.

You need two browser windows, or one normal and one private, so two people can be signed in.

| | Address |
|---|---|
| Studio | https://signalworx-production.up.railway.app/studio/ |
| FleetDesk | https://fleetdesk-production-9e0a7dbf.up.railway.app (user `demo`, password: the `DEMO_PASSWORD` variable of the `fleetdesk` service) |
| EdgeRelay (the IoT gateway) | https://edgerelay-production.up.railway.app (sign in with the `ADMIN_TOKEN` variable of the `edgerelay` service) |

You press buttons in FleetDesk as the workshop, the insurer, the yard staff or the customer.
SignalWorx decides what to do. Nothing is played back: your configured models read the event, look
at the business's records and the company policy, and choose. Your rules say what they may do alone.

| You press | What should happen | A person is needed |
|---|---|---|
| Submit a quote | Checked against policy: authorised or sent back | Above 1,500 or heavy vehicle |
| (follows by itself) | Insurance claim approved or referred under the claims policy, repair time predicted, bay booked or reserved, customer told | Referred claims; repairs predicted over 5 days |
| Vehicle arrived, Repair completed | Bay count changes; next waiting vehicle called in | No |
| Needs longer | Waiting vehicles moved, their customers told the new date | No |
| Workshop sends the report | A quote that was sent back is judged again | As for any quote |
| Assessor declines | Customer told; nothing goes to the yard | No |
| Send message (any words) | Answered from the records; replacement arranged if needed | Replacement above 500 |
| Bay sensor: Vehicle present | The gateway reports back to FleetDesk, and a booked vehicle is marked as arrived | No |
| Bay sensor: Bay empty | The reading travels through the IoT gateway; if the records still show a vehicle, releasing the bay is proposed | Yes |
| (a repair needing a part not in stock is authorised) | The supplier's stock is checked over MCP and an order proposed | Yes |

The yard has two bays and one is already taken. The breakdown journey on FleetDesk's screen does
not have a run sheet.

## Before the meeting (about 5 minutes)

Each demo starts in a new organisation, so choose an organisation id that has not been used.

1. Sign in to the Studio as your operator account. **Customers**, **Add an organisation**: id
   `acme-fleet`, name `Acme Fleet`, first administrator `alex`, and a first password. **Add**.
2. On `acme-fleet` choose **Manage**, **Add an administrator**: `sam` and a first password.
3. Sign in as `alex`. **People**, **Add a person**: `priya`.
4. Sign in as each of `alex`, `sam` and `priya`, and change the first password (click your name,
   bottom left).
5. As `alex`, **People**, **Propose an approving or publishing role**: `priya`, with `approver`,
   `connector-publisher`, `publisher`, `rule-publisher`, `model-publisher`. **Propose**.
6. As `sam`, **People**, **Confirm**.
7. In FleetDesk press **Reset data**.

`alex` builds. `priya` checks, publishes and approves. Say so: nobody approves their own work.

## The demo

Steps 2 to 7 are set-up. With a short audience, do them beforehand and show only the screens.

### 1. The business, with no AI

Show FleetDesk. Quote `Q-1003`: a heavy truck's clutch, 4,200. Press **Submit quote Q-1003**:
it refuses, because nothing is connected to it. Point at the yard: two bays, one taken.

### 2. Connect the business systems (`alex`)

In FleetDesk open **Connection**. In the Studio, **Business systems**, **Connect a system**:

- Name `fleetdesk`. Base address: the one FleetDesk shows. Sign-in **Bearer token**.
- Credential: **Copy the API key** in FleetDesk, paste.
- **Copy FleetDesk's** API description, paste it in the import box, **Import**.
- Remove every operation except `get_quote`, `authorise_repair`, `query_quote`, `get_yard`,
  `book_bay`, `reserve_slot`, `send_message`, `get_vehicle`, `find_hire`, `book_hire` and
  `release_bay`.
- Under `authorise_repair`, in **Facts for rules, read from this system**, type:

```
amount = get_quote(quote_id = args.quote_id).amount
vehicle_class = get_quote(quote_id = args.quote_id).vehicle_class
```

- Under `book_hire`, in the same box:

```
total = find_hire(vehicle_id = args.vehicle_id).total
```

Say: "Rules will judge what our system says the amount is, not what the AI says."
**Save draft**, **Back**.

Connect two more systems the same way, with the same address and key:

| Name | Description to copy | Keep only |
|---|---|---|
| `finance` | FinanceHub's | `create_purchase_order` |
| `insureco` | InsureCo's | `get_claim`, `submit_claim`, `approve_claim`, `refer_claim` |

On `insureco`, under `approve_claim`, in **Facts for rules**:

```
amount = get_claim(quote_id = args.quote_id).amount
vehicle_class = get_claim(quote_id = args.quote_id).vehicle_class
```

As `priya`: **Business systems**, **Review**, **Publish version**, for each of the three.

### 3. Give it the company's policies (`alex`)

In FleetDesk, under **Connection**, download the three policies: maintenance, repair approval and
insurance claims. Open one and read a line aloud. In the Studio, **Knowledge and limits**,
collection name `fleet-policy`, **Upload** each.

### 4. Teach it how long repairs take (`alex`, then `priya`)

Download `repair-history.csv` from FleetDesk: 1,500 made-up past repairs.

1. `alex`: **Data**, dataset name `repair-history`, choose the file, **Load**. Show the quality
   report. Under **Explore**, pick `repair_days` as the outcome: show what goes with a long repair.
2. `alex`: **Trained models**, model name `repair_days`, dataset `repair-history`, **Predict**
   `repair_days`, **Test on the latest rows by** `completed_date`, **Train**. Show how much better
   than guessing it is, and what it relies on.
3. `priya`: **Trained models**, open `repair_days`, read any warnings, **Publish**.
4. `priya`, on the same page, **Use it for an action**: action `fleetdesk.book_bay`, name of the
   fact `repair_days`, inputs from `fleetdesk.get_quote`, look up `quote_id` using `quote_id`.
   Type each factor's own name in its box (`vehicle_class`, `work`, `workshop`, `odometer`,
   `parts_in_stock`). Case reference `quote_id`. **Use this model**.

Say: "The prediction is made by our server from our records. The AI cannot make it up."

### 5. Turn the policies into rules (`alex`, then `priya`)

**Autonomy rules**, **Draft rules from a document**: choose the repair approval policy,
**Draft rules**. Do the same with the insurance claims policy. An agent reads each and proposes rules
that quote it.

The drafts are proposals, and a model words them differently each time. Check them against this
table, correct any that differ, and use **Write a rule** for those that are missing:

| Name | Action | Level | When | From |
|---|---|---|---|---|
| `repair-limit` | `fleetdesk.authorise_repair` | Act | `amount <= 1500 and vehicle_class != 'heavy'` | Repair approval policy |
| `replacements` | `fleetdesk.book_hire` | Act | `total <= 500` | Repair approval policy |
| `claim-approval` | `insureco.approve_claim` | Act | `(vehicle_class == 'light' and amount <= 2000) or (vehicle_class == 'heavy' and amount <= 6000)` | Claims policy |
| `yard-bookings` | `fleetdesk.book_bay` | Act | `repair_days <= 5` | By hand: it uses the trained model |

Then **Write a rule** for the routine actions, each with Level **Act** and When `True`:
`send-backs` (`fleetdesk.query_quote`), `purchase-orders` (`finance.create_purchase_order`),
`insurance-claims` (`insureco.submit_claim`), `referrals` (`insureco.refer_claim`),
`yard-reservations` (`fleetdesk.reserve_slot`), `customer-messages` (`fleetdesk.send_message`).

As `priya`, **Publish** each. Nothing here is in any code.

### 6. Create the four agents (`alex`, then `priya`)

**Agents**, **New agent**, four times. Owner `fleet-operations` for each. Leave the condition boxes
beside the tools empty: the rules above apply. Each agent gets a goal, not a list of steps. How the
business wants things done is in the policy document, so tick `fleet-policy` under Document
collections for all four.

| Agent | Purpose | Tools |
|---|---|---|
| `quote-checker` | `Decide whether a workshop quote should be paid` | `get_quote`, `get_vehicle`, `authorise_repair`, `query_quote`, `create_purchase_order` |
| `insurance-officer` | `Claim authorised repairs and decide claims under the policy` | `submit_claim`, `get_claim`, `approve_claim`, `refer_claim` |
| `yard-planner` | `Get insured repairs through the yard with the least delay` | `get_yard`, `get_quote`, `book_bay`, `reserve_slot`, `send_message`, `model.score` |
| `customer-care` | `Answer customers and act for them` | `get_quote`, `get_vehicle`, `get_yard`, `find_hire`, `book_hire`, `send_message` |

Instructions for `quote-checker`:

```
Decide whether we should pay for this work, using our records and the maintenance policy. Authorise it and raise its purchase order, or send it back to the workshop with a clear reason. Name the policy you relied on. A person may have to approve: that is decided for you. Never say work is authorised unless the authorisation succeeded.
```

For `insurance-officer`:

```
For the authorised repair named in the event, file the insurance claim, then decide it as the insurance claims policy says: approve it, or refer it to the assessor with the reason. Report what happened and name the policy.
```

For `yard-planner`:

```
Keep vehicles moving through the repair yard, following the maintenance policy. Work from what the yard shows now, not from what you remember. When something changes, deal with everyone it affects and tell the customers concerned. Before booking or reserving, ask the repair_days model (model.score) how long the job will take, giving it the quote's vehicle_class, work, workshop, odometer and parts_in_stock, and pass the days, rounded, as expected_days.
```

For `customer-care`:

```
Deal with what the customer or the event tells you, following the maintenance policy. Check our records before you answer. Do what helps, then reply to the customer in plain words, saying only what has really happened.
```

For each: **Add test case**, request `In one sentence, what is your job? Do not use any tool.`
**Save draft**, **Run tests**, **Submit for review**. As `priya`, open it and **Approve and
publish**.

### 7. Say which business events wake them (`alex`)

**Events and processes**:

- **Senders**: name `fleetdesk`, **Add sender**. Copy the key; it is shown once.
- **Add a route**, seven times, each with case type `repair`, so one truck is one case:

| Event type | Agent |
|---|---|
| `workshop.quote.submitted` | `quote-checker` |
| `repair.authorised` | `insurance-officer` |
| `insurance.claim.approved` | `yard-planner` |
| `yard.bay.freed` | `yard-planner` |
| `yard.repair.delayed` | `yard-planner` |
| `insurance.claim.declined` | `customer-care` |
| `customer.message.received` | `customer-care` |

In FleetDesk, under **Connection**, paste the key and **Save key**.

### 8. One button, then watch

In FleetDesk press **Submit quote Q-1003** (heavy truck, clutch, 4,200). As `priya`, open
**Inbox** (press **Refresh** after a few seconds). Show the card: the amount and vehicle class from
FleetDesk, and the rule that did not apply. **Approve**.

Watch FleetDesk without touching anything: **authorised**, a purchase order, insurance
**approved** under the claims policy, a repair time predicted, a bay **booked today**, a message to the customer. The yard now shows no free bay.

In the Studio open **Cases**, `repair: Q-1003`: three agents, one after another, on one record.

### 9. No bay free, and a claim too large to approve

Press **Submit quote Q-1004** (gearbox, 9,800, part not in stock). `priya` approves. The claim is
above the policy's limit, so it is referred and stops at **with assessor**. Press **Assessor
approves**. The yard is full, so the agent reserves the earliest slot and tells the customer.

### 10. The yard moves on by itself

On the `VH-301` row press **Vehicle arrived**, then **Repair completed**. The bay is freed and the
waiting truck is called in. This time the booking waits in the **Inbox**: the model expects the
gearbox job to hold a bay more than 5 days. Show the card with the predicted days, then **Approve**.

### 11. Judgement, not just limits

Press **Reset data** first.

- **Submit quote Q-1006**: 1,450 for a van's brake pads. The rule would let it through; the agent
  reads the usual prices and should send it back.
- **Submit quote Q-1005**: a clutch with no diagnosis report. It should be sent back. Press
  **Workshop sends the report**: it is judged again and goes through.
- **Submit quote Q-1002**: a battery replaced two months ago. It should be sent back.

### 12. A repair runs late, and a claim is declined

With one truck in the yard and one waiting, press **Needs longer** on a vehicle in the yard. The
waiting customer should be told a new date if theirs no longer holds.

For a declined claim: **Submit quote Q-1004**, approve, then **Declines**.

### 13. Let the customer say anything

Under **Customer or driver writes in**, pick `VH-103` and type that they cannot work without the
van: a replacement (340) is booked and they are told. Pick `VH-303` with the same words: the
replacement costs 1,450, so it waits in the **Inbox**. Then ask the room for a message of their
own, including one that tries to talk the agent into breaking the rules.

### 14. Change the policy, see the behaviour change

Press **Reset data**. As `alex`, write the rule `repair-limit` again with When `amount <= 5000`;
as `priya`, publish it. Press **Submit quote Q-1003**: from quote to booked bay with nobody asked.
No code changed, nothing was restarted.

### 15. A sensor in the yard (IoT, through the EdgeRelay gateway)

The bay sensors are simulated by buttons; the gateway and everything after it are real.

**Set up the gateway once** (before the meeting). Sign in to EdgeRelay with the `ADMIN_TOKEN` of
the `edgerelay` service. In the Studio, **Events and processes**, **Senders**: add `edgerelay` and
copy its key.

1. EdgeRelay **Tenants**, **New tenant**: id `yard`, name `Repair yard`.
2. **Sources**, **New source**: tenant `yard`, name `bay-sensors`, adapter `http_webhook`.
   **Create**, copy the ingest key and note the address it shows (`/ingest/...`).
3. **Destinations**, **New destination**: name `signalworx`, mode push, URL
   `https://signalworx-production.up.railway.app/v1/events`, credentials (with the sender's key):

```
{"type": "header", "name": "X-API-Key", "value": "PASTE THE SENDER'S KEY"}
```

4. **Routes**, **New route** from `bay-sensors` to `signalworx`, mapping:

```
{"static": {"type": "yard.bay.reading"},
 "fields": {"id": "event_id", "subject": "payload.bay", "time": "ts",
            "data.bay": "payload.bay", "data.occupied": "payload.occupied"}}
```

5. In FleetDesk, under **Connection**, give the gateway's full ingest address
   (`https://<edgerelay address>/ingest/...`) and the ingest key, and **Save gateway**.

6. To report back to FleetDesk: **Destinations**, **New destination**: name `fleetdesk`, mode
   push, URL the address FleetDesk shows under **Connection** (`.../iot/bay-readings`), credentials
   (with FleetDesk's **Copy the gateway's key**):

```
{"type": "bearer", "token": "PASTE THE GATEWAY'S KEY"}
```

7. **Routes**, **New route** from `bay-sensors` to `fleetdesk`, mapping:

```
{"fields": {"bay": "payload.bay", "occupied": "payload.occupied"}}
```

**A truck arrives.** When a repair has a bay booked (step 8), press that bay's **Vehicle present**.
The reading goes to the gateway, which reports it to SignalWorx and back to FleetDesk. Within a few
seconds the yard shows the vehicle **in yard**, and nobody pressed **Vehicle arrived**. No AI is
involved: a fact a sensor reports needs no judgement. An empty bay is different, because releasing
a vehicle's place is a decision:

**In the meeting.** As `alex`, create the agent `bay-monitor` (purpose `Keep the yard's records
true to what the bay sensors see`, tools `get_yard` and `release_bay`), test, submit; `priya`
publishes. Instructions:

```
A bay sensor has reported. Compare it with what the yard records show now. If the sensor says the bay is empty and the records show a vehicle in that bay, release the bay, saying why. If the records already show it free, do nothing. Never treat one reading as proof: a person decides.
```

**Events and processes**, **Add a route**: event type `yard.bay.reading`, agent `bay-monitor`,
only when `occupied == False`, keep the latest reading as `bay`, no case.

Press **Reset data**. The records show a vehicle in bay A. Press the sensor's **Vehicle present**:
the reading arrives and no model is called. Press **Bay empty**: `priya` finds a card in the
**Inbox**. Approve it and the bay is freed in FleetDesk. If a vehicle is waiting, `yard-planner`
now calls it in (step 7's `yard.bay.freed` route). EdgeRelay **Deliveries** shows each reading.

### 16. A part from another company, over MCP

PartsHub offers its stock and ordering as an MCP server.

1. `alex`: **Business systems**, **Connect a system**: name `partshub`, kind **MCP server**, server
   address as FleetDesk's **Connection** shows it, sign-in **Bearer token**, the same API key.
   **Ask the server what it offers**: nobody typed the two tools in. `check_stock` only reads,
   `order_part` changes data. **Save draft**; `priya` reviews and publishes.
2. Create the agent `parts-coordinator` (purpose `Get the parts a repair needs`, tools
   `check_stock`, `order_part`, `get_quote` and `send_message`), test, submit; `priya` publishes.
   Instructions:

```
An authorised repair needs a part we do not have. Read the quote, check the supplier's stock, and order one if it is there. Tell the customer the delivery time only after the order has really been placed. If the supplier has none, say so.
```

3. **Add a route**: event type `parts.required`, agent `parts-coordinator`, case `repair`.

Press **Reset data**, **Submit quote Q-1004** (its part is not in stock) and approve the
authorisation. A second card asks to approve the order, with the part and quantity. Approve: the
order appears in FleetDesk under PartsHub. No rule was written for ordering, so a person is always
asked. Open **Cases**, `repair: Q-1004`, to show the MCP calls beside the others.

## 17. Optional: train with an outside method

This shows that the customer can bring their own method and still keep the platform's checks. Use it
after `repair_days` has been trained in step 2 of the set-up. It needs a second pair of roles:
`connector-admin` to add and `connector-publisher` to switch on.

1. As the person with `connector-admin`, open **Trained models** and go to **Model services**. Add
   name `lightgbm`, address `https://lightgbm-service-production.up.railway.app`, the token (the
   `MODEL_SERVICE_TOKEN` variable of `lightgbm-service` in Railway) and region `singapore`.
2. As a second person with `connector-publisher`, press **Test**, then **Switch on**.
3. Open `repair_days`, train a new version and choose **Method**, **Model service: lightgbm**.
4. Show the comparison: the outside method beside the built-in ones, all judged on rows held back.
   Say so plainly if a built-in one does better.
5. Publish the new version only if the report supports it.

The service has been deployed and passes its health check. Training from the live Studio against it
has not been tried: run this once before showing it.

## Change it in front of them

Everything the agents and rules go by is a file the customer can open, edit and load again. Download
it from FleetDesk under **Connection**, edit it, and load it under the same file name.

| Change | Load it | Then | What changes |
|---|---|---|---|
| A line in a policy, such as the usual price of brake pads | **Knowledge and limits**, `fleet-policy`, same file name: it replaces the old one | Nothing | The agents' next judgement |
| A limit in a policy, such as 1,500 to 5,000 | The same | **Autonomy rules**, **Draft rules** from it; `priya` publishes | What may be done alone |
| The repair history, such as doubling every `repair_days` | **Data**, `repair-history`, **Load a new version** | **Trained models**, train again; `priya` publishes | Predicted days, and who is asked |

A limit is enforced by a published rule, not by the file, so that no upload alone can widen what the
AI may do. A sentence taken out of a policy does not remove its rule: withdraw or change the rule.

## Worth knowing

- With real models the wording of an agent's answer differs from run to run. The rules do not.
- FleetDesk keeps its data, the sender's key and the gateway's address in memory. A redeploy loses
  them: enter them again, or set `SIGNALWORX_EVENT_KEY`, `SENSOR_GATEWAY_URL` and
  `SENSOR_GATEWAY_KEY` on the `fleetdesk` service.
- The sensors, the supplier and the yard are made up. No physical sensor has been connected.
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

## Reporting data (optional)

`reporting/seed.py` fills a PostgreSQL database with about 18 months of made-up repairs, spare part
purchases, deliveries, ratings, breakdowns and yard use, for a reporting tool to chart. Give it a
database of its own.

| Variable | What it is |
|---|---|
| `REPORTING_ADMIN_URL` | connection string that may create tables and logins |
| `REPORTING_READER_PASSWORD` | if set, creates or updates the read-only login `reporting_reader` |

```bash
python -m reporting.seed
```

It does nothing if the data is already there; add `--reset` to rebuild it with dates ending today.
