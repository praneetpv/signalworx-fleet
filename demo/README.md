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

The journey: **a workshop quote all the way to the repair yard**, with no phone calls or paper
between the steps.

| Step | Agent | Woken by | A person is needed |
|---|---|---|---|
| Check the quote, authorise or send it back | `quote-checker` | `workshop.quote.submitted` | Above 1,500 or heavy vehicle |
| Claim it on insurance | `insurance-clerk` | `repair.authorised` | Only the insurer's assessor, above cover |
| Book a bay or the earliest slot, tell the customer | `yard-planner` | `insurance.claim.approved` | No |
| Call in the next waiting vehicle | `yard-planner` | `yard.bay.freed` | No |

The yard has two bays and one is already taken. The breakdown journey on FleetDesk's screen does
not have a run sheet yet.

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
  `book_bay`, `reserve_slot` and `send_message`.
- Under `authorise_repair`, in **Facts for rules, read from this system**, type:

```
amount = get_quote(quote_id = args.quote_id).amount
vehicle_class = get_quote(quote_id = args.quote_id).vehicle_class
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

Leave the approver role as `approver`. As `priya`, **Publish** each.

This is where the 1,500 comes from: the business typed it here. It is not in any code.

### 5. Create the three agents (`alex`, then `priya`)

**Agents**, **New agent**, three times. Owner `fleet-operations` for each. Leave the condition
boxes beside the tools empty: the rules above apply.

**`quote-checker`**. Purpose `Check a workshop quote and act on it`. Document collections
`fleet-policy`. Tools `fleetdesk.get_quote`, `fleetdesk.authorise_repair`,
`fleetdesk.query_quote`, `finance.create_purchase_order`.

```
1. Get the quote with fleetdesk.get_quote.
2. Search the maintenance policy with knowledge.search and follow it. Name the document in your answer.
3. If the policy says not to pay, send the quote back with fleetdesk.query_quote, with the reason, and stop.
4. Otherwise authorise the work with fleetdesk.authorise_repair. A person may have to approve it: that is decided for you.
5. Only if the authorisation succeeded, raise the purchase order with finance.create_purchase_order.
Never say work is authorised unless fleetdesk.authorise_repair succeeded.
```

**`insurance-clerk`**. Purpose `Claim an authorised repair on insurance`. Tools
`insureco.submit_claim`.

```
Submit the insurance claim for the quote named in the event, once, with insureco.submit_claim.
Report whether the insurer approved it or passed it to an assessor. Do nothing else.
```

**`yard-planner`**. Purpose `Get an insured repair into the yard and tell the customer`. Tools
`fleetdesk.get_yard`, `fleetdesk.book_bay`, `fleetdesk.reserve_slot`, `fleetdesk.get_quote`,
`fleetdesk.send_message`.

```
The event names a quote.
1. Check the yard with fleetdesk.get_yard.
2. If the event is yard.bay.freed, or available_today is 1 or more, book a bay with fleetdesk.book_bay.
3. Otherwise reserve the earliest_slot with fleetdesk.reserve_slot. If booking is refused, check the yard again and reserve.
4. Get the vehicle id with fleetdesk.get_quote, then tell the customer with fleetdesk.send_message (audience "customer") when the vehicle goes in.
```

For each: **Add test case**, request `In one sentence, what is your job? Do not use any tool.`
**Save draft**, **Run tests**, **Submit for review**. As `priya`, open it and **Approve and
publish**.

### 6. Say which business events wake them (`alex`)

**Events and processes**:

- **Senders**: name `fleetdesk`, **Add sender**. Copy the key; it is shown once.
- **Add a route**, four times, each with case type `repair`, so one truck is one case:

| Event type | Agent |
|---|---|
| `workshop.quote.submitted` | `quote-checker` |
| `repair.authorised` | `insurance-clerk` |
| `insurance.claim.approved` | `yard-planner` |
| `yard.bay.freed` | `yard-planner` |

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

### 10. Sent back

Press **Submit quote Q-1002** (a battery replaced two months ago). The agent reads the policy and
sends it back with the reason. Nothing goes to insurance or the yard.

### 11. Change the policy, see the behaviour change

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
