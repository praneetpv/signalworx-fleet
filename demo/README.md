# Fleet demo

FleetDesk (a stand-in fleet operations system) and FinanceHub (a second application), connected to
SignalWorx both ways. All data is made up. The set-up is configuration only: no code from this folder
runs inside SignalWorx.

    FleetDesk  --events-->           SignalWorx  --HTTP calls-->  FleetDesk and FinanceHub APIs
                                         |
                                     a person approves in the Studio inbox

## What you need

1. An organisation in SignalWorx (`demo-fleet`) with three people, all with the same demo password:

   | User | Roles | Used for |
   | --- | --- | --- |
   | demo-admin | tenant-admin, connector-admin, author, rule-owner, customer-admin, user | sets things up |
   | demo-publisher | publisher, connector-publisher, rule-publisher | the second person who publishes |
   | demo-approver | fleet-approver, user | approves in the inbox |

2. This folder running as its own service (`Dockerfile`), with these variables:

   | Variable | Value |
   | --- | --- |
   | DEMO_PASSWORD | the people's password; also signs you in to FleetDesk (user `demo`) |
   | SIGNALWORX_URL | the SignalWorx address |
   | PUBLIC_URL | this service's address (not needed on Railway) |
   | DEMO_TENANT | optional, `demo-fleet` |
   | REHEARSE_ON_START | optional, `1` to play all journeys once after set-up and log the result |

FleetDesk sets SignalWorx up when it starts (connections, rules, policy document, agents, event
routes, close-out process, event key). "Reconnect" does it again; what is already there is kept.

## Run sheet

Open FleetDesk (user `demo`) and, in another window, the Studio signed in as `demo-approver`.

| Journey | Do | Show |
| --- | --- | --- |
| 1 Routine repair | Submit quote Q-1001 | Authorised and a purchase order raised, nobody involved. In the Studio, open the run's decision record |
| 2 Repeat work | Submit quote Q-1002 | Sent back with a reason drawn from the maintenance policy |
| 3 Large repair | Submit quote Q-1003 | It waits in the inbox. Approve; the authorisation and order appear |
| 4 Breakdown | Report breakdown | Open the case: a lead agent asks three others. Roadside goes at once; the truck hire waits for approval |
| 4 Close out | Repair completed (after the breakdown has finished) | Hire ended, invoice waits for approval, customer told |

Press **Reset demo** between audiences and **Rehearse** before a meeting. Rehearse approves on your
behalf, says what passed, then resets. A real model words things differently each time and can
choose differently, so rehearse.

The rules are in `fleetdesk/blueprint.py`: repairs up to 1,500 on light vehicles and hires up to 500 go
ahead alone; everything above waits. Change a rule in the Studio live to show that behaviour is
configuration.

## Limits to say if asked

SignalWorx does not call a web address back when a run ends. Results reach other systems because an
agent or process step calls a connected operation, as here.

## Tests

    pytest demo/tests

Both run as real servers with a scripted model, so this checks the wiring, not a model's judgement.
