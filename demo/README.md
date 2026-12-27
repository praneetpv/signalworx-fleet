# FleetDesk demo

FleetDesk is a made-up fleet company's own system, with its repair yard, a finance application
(FinanceHub) and an insurer (InsureCo). They have screens and APIs and know nothing about
SignalWorx. All four are served by one demo program. **Nothing is configured by script**: you
configure SignalWorx in the Studio in front of the customer, then make something happen in FleetDesk.

You need two browser windows, or one normal and one private, so two people can be signed in.

| | Address |
|---|---|
| Studio | https://signalworx-production.up.railway.app/studio/ |
| FleetDesk | https://fleetdesk-production-9e0a7dbf.up.railway.app (user `demo`, password: the `DEMO_PASSWORD` variable of the `fleetdesk` service) |

You press buttons in FleetDesk as the workshop, the insurer, the yard staff or the customer.
SignalWorx decides what to do. Nothing is played back: your configured models read the event, look
at the business's records and the company policy, and choose. Your rules say what they may do alone.

| You press | What should happen | A person is needed |
|---|---|---|
| Submit a quote | Checked against policy: authorised or sent back | Above 1,500 or heavy vehicle |
| (follows by itself) | Insurance claim, bay booked or reserved, customer told | Only the insurer's assessor |
| Vehicle arrived, Repair completed | Bay count changes; next waiting vehicle called in | No |
| Needs longer | Waiting vehicles moved, their customers told the new date | No |
| Workshop sends the report | A quote that was sent back is judged again | As for any quote |
| Assessor declines | Customer told; nothing goes to the yard | No |
| Send message (any words) | Answered from the records; replacement arranged if needed | Replacement above 500 |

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
   `connector-publisher`, `publisher`, `rule-publisher`. **Propose**.
6. As `sam`, **People**, **Confirm**.
7. In FleetDesk press **Reset data**.

`alex` builds. `priya` checks, publishes and approves. Say so: nobody approves their own work.

## The demo

Steps 2 to 6 are set-up. With a short audience, do them beforehand and show only the screens.

### 1. The business, with no AI

Show FleetDesk. Quote `Q-1003`: a heavy truck's clutch, 4,200. Press **Submit quote Q-1003**:
it refuses, because nothing is connected to it. Point at the yard: two bays, one taken.

### 2. Connect the business systems (`alex`)

In FleetDesk open **Connection**. In the Studio, **Business systems**, **Connect a system**:

- Name `fleetdesk`. Base address: the one FleetDesk shows. Sign-in **Bearer token**.
- Credential: **Copy the API key** in FleetDesk, paste.
- **Copy FleetDesk's** API description, paste it in the import box, **Import**.
- Remove every operation except `get_quote`, `authorise_repair`, `query_quote`, `get_yard`,
  `book_bay`, `reserve_slot`, `send_message`, `get_vehicle`, `find_hire` and `book_hire`.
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
| `insureco` | InsureCo's | `submit_claim` |

As `priya`: **Business systems**, **Review**, **Publish version**, for each of the three.

### 3. Give it the company's policy (`alex`)

Download the maintenance policy from FleetDesk. **Knowledge and limits**, collection name
`fleet-policy`, choose the file, **Upload**.

### 4. Say what it may do alone (`alex`, then `priya`)

**Autonomy rules**, **Write a rule**, once for each row, each with **Save draft**:

| Name | Action | Level | When |
|---|---|---|---|
| `repair-limit` | `fleetdesk.authorise_repair` | Act | `amount <= 1500 and vehicle_class != 'heavy'` |
| `send-backs` | `fleetdesk.query_quote` | Act | `True` |
| `purchase-orders` | `finance.create_purchase_order` | Act | `True` |
| `insurance-claims` | `insureco.submit_claim` | Act | `True` |
| `yard-bookings` | `fleetdesk.book_bay` | Act | `True` |
| `yard-reservations` | `fleetdesk.reserve_slot` | Act | `True` |
| `customer-messages` | `fleetdesk.send_message` | Act | `True` |
| `replacements` | `fleetdesk.book_hire` | Act | `total <= 500` |

Leave the approver role as `approver`. As `priya`, **Publish** each.

This is where the 1,500 comes from: the business typed it here. It is not in any code.

### 5. Create the four agents (`alex`, then `priya`)

**Agents**, **New agent**, four times. Owner `fleet-operations` for each. Leave the condition boxes
beside the tools empty: the rules above apply. Each agent gets a goal, not a list of steps. How the
business wants things done is in the policy document, so tick `fleet-policy` under Document
collections for all but `insurance-clerk`.

| Agent | Purpose | Tools |
|---|---|---|
| `quote-checker` | `Decide whether a workshop quote should be paid` | `get_quote`, `get_vehicle`, `authorise_repair`, `query_quote`, `create_purchase_order` |
| `insurance-clerk` | `Claim authorised repairs on insurance` | `submit_claim` |
| `yard-planner` | `Get insured repairs through the yard with the least delay` | `get_yard`, `get_quote`, `book_bay`, `reserve_slot`, `send_message` |
| `customer-care` | `Answer customers and act for them` | `get_quote`, `get_vehicle`, `get_yard`, `find_hire`, `book_hire`, `send_message` |

Instructions for `quote-checker`:

```
Decide whether we should pay for this work, using our records and the maintenance policy. Authorise it and raise its purchase order, or send it back to the workshop with a clear reason. Name the policy you relied on. A person may have to approve: that is decided for you. Never say work is authorised unless the authorisation succeeded.
```

For `insurance-clerk`:

```
Claim the authorised repair named in the event on the vehicle's insurance, once. Report what the insurer said.
```

For `yard-planner`:

```
Keep vehicles moving through the repair yard, following the maintenance policy. Work from what the yard shows now, not from what you remember. When something changes, deal with everyone it affects and tell the customers concerned.
```

For `customer-care`:

```
Deal with what the customer or the event tells you, following the maintenance policy. Check our records before you answer. Do what helps, then reply to the customer in plain words, saying only what has really happened.
```

For each: **Add test case**, request `In one sentence, what is your job? Do not use any tool.`
**Save draft**, **Run tests**, **Submit for review**. As `priya`, open it and **Approve and
publish**.

### 6. Say which business events wake them (`alex`)

**Events and processes**:

- **Senders**: name `fleetdesk`, **Add sender**. Copy the key; it is shown once.
- **Add a route**, seven times, each with case type `repair`, so one truck is one case:

| Event type | Agent |
|---|---|
| `workshop.quote.submitted` | `quote-checker` |
| `repair.authorised` | `insurance-clerk` |
| `insurance.claim.approved` | `yard-planner` |
| `yard.bay.freed` | `yard-planner` |
| `yard.repair.delayed` | `yard-planner` |
| `insurance.claim.declined` | `customer-care` |
| `customer.message.received` | `customer-care` |

In FleetDesk, under **Connection**, paste the key and **Save key**.

### 7. One button, then watch

In FleetDesk press **Submit quote Q-1003** (heavy truck, clutch, 4,200). As `priya`, open
**Inbox** (press **Refresh** after a few seconds). Show the card: the amount and vehicle class from
FleetDesk, and the rule that did not apply. **Approve**.

Watch FleetDesk without touching anything: **authorised**, a purchase order, insurance
**approved**, a bay **booked today**, a message to the customer. The yard now shows no free bay.

In the Studio open **Cases**, `repair: Q-1003`: three agents, one after another, on one record.

### 8. No bay free, and an insurer who has to look

Press **Submit quote Q-1004** (gearbox, 9,800). `priya` approves. The claim is above cover, so it
stops at **with assessor**. Press **Assessor approves**. The yard is full, so the agent reserves the
earliest slot and tells the customer the date.

### 9. The yard moves on by itself

On the `VH-301` row press **Vehicle arrived**, then **Repair completed**. The bay is freed and the
waiting truck is booked and its customer told, with nobody asked.

### 10. Judgement, not just limits

Press **Reset data** first.

- **Submit quote Q-1006**: 1,450 for a van's brake pads. The rule would let it through; the agent
  reads the usual prices and should send it back.
- **Submit quote Q-1005**: a clutch with no diagnosis report. It should be sent back. Press
  **Workshop sends the report**: it is judged again and goes through.
- **Submit quote Q-1002**: a battery replaced two months ago. It should be sent back.

### 11. A repair runs late, and a claim is declined

With one truck in the yard and one waiting, press **Needs longer** on a vehicle in the yard. The
waiting customer should be told a new date if theirs no longer holds.

For a declined claim: **Submit quote Q-1004**, approve, then **Declines**.

### 12. Let the customer say anything

Under **Customer or driver writes in**, pick `VH-103` and type that they cannot work without the
van: a replacement (340) is booked and they are told. Pick `VH-303` with the same words: the
replacement costs 1,450, so it waits in the **Inbox**. Then ask the room for a message of their
own, including one that tries to talk the agent into breaking the rules.

### 13. Change the policy, see the behaviour change

Press **Reset data**. As `alex`, write the rule `repair-limit` again with When `amount <= 5000`;
as `priya`, publish it. Press **Submit quote Q-1003**: from quote to booked bay with nobody asked.
No code changed, nothing was restarted.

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
