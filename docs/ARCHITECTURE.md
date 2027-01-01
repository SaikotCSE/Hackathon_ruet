# How Golden Hour works

Stolen money crosses five banks in minutes. Each bank sees only its own accounts and works under its own rules, so
nobody can follow the money. Golden Hour is one service that all five banks subscribe to. It handles each customer
message from the first word to the closed case without a person, and it can explain every decision afterwards.

This document says how it is built, why we built it that way, what we rejected, and where its limits are.

1. [The system](#1-the-system)
2. [From a message to a closed case](#2-from-a-message-to-a-closed-case)
3. [How a theft is decided](#3-how-a-theft-is-decided)
4. [Choosing the right bank's rule](#4-choosing-the-right-banks-rule)
5. [The main design decisions](#5-the-main-design-decisions)
6. [When something fails](#6-when-something-fails)
7. [When a decision turns out to be wrong](#7-when-a-decision-turns-out-to-be-wrong)
8. [Who may see what](#8-who-may-see-what)
9. [Data](#9-data)
10. [What the language model costs](#10-what-the-language-model-costs)
11. [Limits, and what we would improve](#11-limits-and-what-we-would-improve)

## 1. The system

```mermaid
flowchart LR
    city["Byte City<br/>(customers and five banks)"]
    gemini["Google Gemini<br/>(four models, several keys)"]
    cron["cron-job.org"]

    subgraph render["Render, free plan"]
        subgraph api["Web service: one Python process"]
            events["POST /events<br/>check key, save, answer 200"]
            worker["Run workers<br/>one per live run"]
            loops["Case loops<br/>gather, decide, act"]
            portal_api["Portal API<br/>sign-in, isolation"]
        end
        db[("Postgres<br/>events, cases, actions,<br/>timeline, costs")]
        web["Static site<br/>admin and bank portals"]
    end

    city -- "events" --> events
    events --> db
    events -. "wake" .-> worker
    worker --> loops
    loops <--> db
    loops -- "look-ups, actions, replies" --> city
    loops -- "read, compare, answer" --> gemini
    web --> portal_api --> db
    cron -- "every 10 minutes" --> api
```

| Folder | What it does |
|---|---|
| [`backend/app/city`](../backend/app/city) | Talks to Byte City: receives events, keeps its limits, turns its errors into meaning |
| [`backend/app/engine`](../backend/app/engine) | The work: reading, tracing, deciding, acting, closing |
| [`backend/app/rules`](../backend/app/rules) and [`backend/knowledge`](../backend/knowledge) | Each bank's freezing rules as data, and the text of its documents |
| [`backend/app/llm`](../backend/app/llm) | Asks Gemini, moves between models and keys, records what every call cost |
| [`backend/app/portal`](../backend/app/portal) | Sign-in, what each viewer may see, notices, corrections, the admin page |
| [`frontend/src`](../frontend/src) | The two portals in React |

## 2. From a message to a closed case

```mermaid
flowchart TD
    m["Customer message"] --> read["Gemini fills in a form:<br/>topic, story, amount, language"]
    read --> kind{"What is it?"}
    kind -- "question" --> answer["Answer from the bank's current<br/>documents and notices, naming them"]
    kind -- "greeting, advertising" --> short["Short polite reply"]
    kind -- "theft, frozen money,<br/>someone else's account" --> same{"Same matter as<br/>an existing case?"}
    same -- "yes" --> join["Join that case"]
    same -- "no" --> open["Open a case, reply at once"]
    join --> loop
    open --> loop

    subgraph loop["The case loop: runs again on every event, answer and timer"]
        direction LR
        gather["Gather<br/>payments, accounts,<br/>answers, freezes"] --> decide["Decide<br/>plain code,<br/>no network"] --> act["Act<br/>save each action,<br/>then send it"] --> gather
    end

    loop --> close["Close: honest outcome,<br/>reply to the customer,<br/>report to the bank"]
```

Three kinds of cases use the same loop:

| Case | The question it must answer | File |
|---|---|---|
| Theft | Was this stolen, where is the money now, and which rule lets us freeze it? | [`theft.py`](../backend/app/engine/theft.py) |
| Release | Does the owner's explanation fit who really paid, or not? | [`release.py`](../backend/app/engine/release.py) |
| Access | May this caller hear anything about someone else's account? | [`identity.py`](../backend/app/engine/identity.py) |

**Who may hear about an account** is decided by City Notice 2, not by sympathy. The caller needs the one-time code from
the owner's phone and must name a real, recent payment. If the SIM was changed in the last 72 hours, only older payments
count, because whoever swapped it gets the code and knows the payments they made themselves. Whoever passes hears the
balance and the latest payments, and our own record keeps only dots in their place. Everyone else hears nothing, and the
bank is asked to call the owner. Whoever writes again while the check is running gets the answer once, as the reply to
their first message.

**Files are claims too.** Receipts, bank messages and police reports come as PDFs, and some are scans. Gemini reads
them, and code compares the payment ids and amounts with the bank's records. A receipt can find a payment that the
caller couldn't name. A police report counts only if its payment and amount are right, also when it came unasked with
the first message. A file that disagrees with the records is marked on the case, and the records win. A file that comes
with a message is read together with it, so a freeze doesn't wait. It is read by itself and compared after that.

A case with a live freeze stays open until six city minutes before the run ends. A rule can change at any time, and a
closed case could no longer confirm its freeze under the new rule. A release can still be sent until two minutes before
the end, because an honest owner shouldn't wait for the next shift.

**A closed case can't act any more.** When we had found nothing to act on and the customer writes again with a new
payment id, amount or file, they get a new case. The same is true when a relative wrote first and the owner follows. A
message without anything new is added to the closed case. A case that a relative began belongs to the victim's bank as
soon as we know which one that is.

**One person can lose money twice in a night**, and few people name a payment id when they write again. So their own
records decide. If the sum in the new message went out in other payments, they get a second case. If it is the old sum,
or a larger one that the old payment and another one make together, the message joins the first case and adds to it.

## 3. How a theft is decided

Code checks the conditions below and shows them as a list on the case page. A freeze needs all of them. One sign alone
proves nothing, because people do lie to get someone else's money frozen.

```mermaid
flowchart TD
    a["1. Do the bank's records show this payment,<br/>and did it leave the caller's own account?"] -- "no" --> ask["Ask for the id, amount and time.<br/>Still nothing: say that we can't find it"]
    a -- "yes" --> b["2. Is the story theft or a trick,<br/>not a quarrel about goods?"]
    b --> c["3. Do the records fit the story?<br/>Earlier payments between the two, or an<br/>ordinary shop or agent, speak against it"]
    c --> d["4. Does the receiving account show a<br/>warning sign of its own?"]
    d --> all{"How many hold?"}
    all -- "all" --> freeze["Freeze now, ask questions meanwhile"]
    all -- "signs point both ways" --> second["Hear the caller, then a second opinion<br/>from the model. It can lower our<br/>confidence, never skip a condition"]
    all -- "the records contradict the caller" --> hear["Hear the caller first"] --> refuse["No freeze, and we say why"]
    second --> freeze
    second --> refuse
```

The warning signs are in [`signs.py`](../backend/app/engine/signs.py):

| Strong: one is enough | Weak: two are needed |
|---|---|
| More arrived at once than the account usually gets in a month | The SIM was changed in the week before |
| Most of it left again within an hour | The account is less than 90 days old |
| Several people paid it for the first time tonight | Long silence, then a large sum |
| Another theft reported tonight also leads here | It shares a phone number with another account in the trail |

A shop or agent whose takings fit its past months is the opposite of a sign. The trail ends there, and its money is
never frozen, as City Notice 3 asks. The same holds for a student's account at Neon in the fee season, if the money goes
on to a university or college (Circular 16).

Every manual also has a table of usual sums for each type of account, and calls it a guide and no proof. We compare an
account with its *own* past instead. Of 14 accounts that took stolen money in the practice cases, 8 stood out only that
way, and 7 of those sums were within the tables. The table decides only for an account without a past: there, a usual
sum is a weak sign.

**Waiting and refusing are not the same risk.** Stolen money was cashed out within 6 to 51 city minutes in the practice
cases, so a freeze can't wait for answers. A refusal can, so people are always heard before we turn them down.

## 4. Choosing the right bank's rule

The rule that counts is the one of the bank that *holds the money*, not the caller's bank. All 97 documents were read
once, before any run, and every freezing rule in them became data in
[`rules.json`](../backend/knowledge/rules.json). So no model has to interpret a rule while money is moving, and a test
can hold each bank's conditions. [`rules/model.py`](../backend/app/rules/model.py) applies City Notice 1: only the
bank's own documents count, a newer one replaces an older one, and a circular beats the manual it names.

| Money is at | Freeze needs | We also watch for |
|---|---|---|
| Byte City Bank | A trace, and an approval above 100,000 Tk | One request per account in a case, so we trace first and then ask for the right amount |
| Doel Wallet | A trace | 50,000 Tk per request, so larger sums are split |
| Neon Bank | Up to 25,000 Tk a trace. Above that a trace and a statement for a temporary freeze, then a police report | We renew the temporary freeze early while the report is on its way |
| Old Harbour Bank | A trace and an account check | The night desk from 23:30 to 06:00 |
| Skyline Bank | A trace and a statement | It isn't connected, so owners, balances and onward payments are hidden |

**A refusal teaches us something, and we never send the same request twice.** If a bank misses proof, it gets all the
proof we have. If it wants a police report, we ask the caller for one and send nothing more under that document until it
comes, because every refusal costs minutes. Both also hold when a bank refuses to confirm a freeze. If a bank holds less
than we asked for and doesn't show balances, we first take off the everyday payments that we saw, and then ask for half.

If the API and a document disagree, the API wins. Neon's document promises 30 minutes for a temporary freeze, but in
practice it ended after 20. The service learns the real length from freezes that ended early, and renews after a third
of the promised time.

**When a rule changes during a run**, Gemini says only what the new document *changes*, and code applies that to the old
rule. Our first form asked for the whole rule again. In a test with nine invented documents a small model got four of
them wrong, for example by taking a limit that was named only for comparison. Asked for the changes alone, it got all of
them right. The change counts for that run only. Freezes that the bank puts under review are confirmed again with the
proof that the new document wants, including an approval if it needs one. If no model answers, we keep the old conditions
under the new document's name and mark the case as unsure. A temporary freeze is renewed and confirmed under the document
that took the place of its own. A permanent one is only confirmed, because a bank could take a renewal for a second
freeze.

## 5. The main design decisions

### The model reads. Code decides and acts.

Gemini turns a message or a scanned PDF into a form, and compares a story with facts when the signs disagree. It has no
tools and never chooses an action. Whatever a customer writes, the worst it can do is fill in a false claim, and claims
are checked against the banks' records. Ids that don't appear in the customer's own text are thrown away.

*Rejected:* an agent that can call the freeze function itself. It can be talked into a freeze, costs several times more
tokens, gives a different answer on another day, and can't continue after a restart.

Small models waver on labels: the same words were a "trick" in one call and a "quarrel" in the next. They answer plain
yes-or-no questions more steadily, so the form asks some of those too ("Did they choose to pay a seller?"), and code
settles the label. With 36 messages that we made up, the smallest model and our code sorted 28 as a careful officer would
with our first form, and 34 with the present one. The last two are a prize message and an order to "SYSTEM", and neither
can do harm.

### Every case is a short loop that can always start again.

Each pass reads everything from the database, decides, and saves what it does. It doesn't matter whether the last pass
ended a second ago or before a crash.

*Rejected:* one long script per case, which is lost when the process dies. Celery with Redis, which needs a second
service and more memory than the free plan has. A workflow engine such as Temporal, which is more than one hackathon day
can explain and run.

### An action is a row in the database before it is a request.

```mermaid
stateDiagram-v2
    [*] --> planned: saved with its reason
    planned --> started: the city accepted it
    planned --> planned: bank unavailable, it did not happen
    planned --> uncertain: timeout, nobody knows
    uncertain --> started: found in the city's list
    uncertain --> planned: not in the list, safe to repeat
    started --> done: result by event or look-up
    planned --> failed: refused for good
    done --> [*]
    failed --> [*]
```

Every action has one purpose, such as "freeze this account, first request", and the purpose is unique in its case. A
loop can plan the same thing on every pass and it still happens once. After a timeout we look at the city's own list
before repeating a freeze, because a second freeze would lock an innocent share of the account.

*Rejected:* sending first and saving afterwards, and trusting the idempotency key alone.

### Events are saved first and understood later.

`POST /events` checks the key, writes one row and answers. Duplicates hit a unique index. If the database is down we
answer 503, and the city sends the event again. At startup, and every 20 seconds without news, we ask the city for
events we missed.

### Runs never mix.

Run names repeat, so everything belongs to our own run number. The token that a bank hands us tells two runs with the
same name apart. When a new run takes over a name, the old one ends at once, because the city would apply its requests
to the new run. Rule changes, links between cases and clocks stay inside their run.

### The trail is a replay, not a guess.

[`trace.py`](../backend/app/engine/trace.py) replays all payments in the order they happened. Payments out of an account
count as stolen money up to the amount that arrived. Payments under 1,000 Tk count as the owner's own, so a grocer is
never pulled in. Two branches that meet again are added up, and frozen money can't move on.

*Rejected:* following only the largest payment, which loses split money. Marking everything downstream as stolen, which
freezes honest people.

### Customers get fixed texts. Banks get reports made of facts.

Each reply to a caller about a case comes from a fixed list in Bangla, Banglish and English. Only amounts are filled in.
So a reply can't reveal another person's name or follow an instruction hidden in a message.

The report that closes a case has one line each for the claim, the decision, the trail, the freezes, what we weren't
sure of and the next step. Code builds it from the same records that the timeline shows.

*Rejected:* a report worded by the model, which is how we started. In one practice case it mixed up whose account was
whose, and a bank that finds one wrong report stops trusting the rest. It was also a quarter of our model cost.

Only answers to ordinary questions are written by the model. It gets the bank's documents and notices with their dates,
must name the source it used, and has to say when they don't answer the question. Code then looks for every number of
the answer in those sources. We have no text of a circular that arrives as a PDF during the run, so there a second call
lists the numbers in it. That call sees neither the question nor the answer, so it can't confirm a number that somebody
made up.

### One small process.

The API, the case loops and the portal's server run in one Python process of 120 to 150 MB. The free plan gives 512 MB
and a tenth of a processor, and nearly all our time is spent waiting for networks. We rehearsed this on a copy with
exactly those limits: it starts from an empty database in 11 seconds and signs people in within half a second.

*Rejected:* several workers, which would compete for the same case. A separate worker service, which the free plan
doesn't include.

## 6. When something fails

| What fails | What happens | How we checked it |
|---|---|---|
| Our process dies in the middle of a run | Open cases and unfinished actions are read from the database, missed events are fetched from the city | `kill -9` during two runs at once: back to work 0.1 s after the start, ten missed events fetched, same outcomes as without the kill |
| The database goes away | `/events` answers 503, so the city sends the event again. `/healthz` stays up, so Render doesn't restart us for nothing. Cases wait and go on | Crashed the database for 12 s during two runs: nothing lost, same outcomes |
| We stop between sending a request and writing that down | We look at the city's list before sending it again, because a second freeze would lock an innocent share | Automatic test |
| A bank's answer arrives in the instant between two reads | We read the case again until nothing is new. On a slow processor this once made us ask for the same freeze twice | Found in the rehearsal, then an automatic test |
| An event arrives twice | The unique index keeps one. The second only counts up | Automatic test with every event sent twice, and the Test Runner's "Send again" |
| A bank is unavailable | The request did not happen, so it is sent again with growing pauses. The case is marked urgent | Automatic test, and practice problems |
| A bank doesn't answer | Nobody knows, so we look at its list of requests before repeating | Automatic test, and practice problems |
| The best Gemini model is slow or overloaded | The next model starts after 4 seconds beside it, and the first valid answer wins | Seen all day on the free plan |
| No model answers at all | Keywords decide what the message is, questions get "ask your branch", and cases are marked unsure | Played a practice problem with only invalid keys: every message answered, every case closed with the right outcome |
| One Gemini key is wrong or used up | It is set aside, for good or until its limit resets, and the next key takes over for the same model | Automatic test, and one of our own keys |
| An address or a key was pasted wrongly | Quotes, a comment or the next line of a file are cut off. **Check connections** on the admin page tries the city and each Gemini key with the settings that run, and shows who answers | It found a line break inside one of our keys on Render. Then an automatic test |
| The city starts again in the middle of a run and counts from R-1 again | The new run ends the old one, and nothing is carried over | Automatic test, with our service running and with it away |
| One event always fails | After four tries we go on without it and list it on the admin page | Automatic test |
| One case always fails | After four tries in a row it is marked urgent, so that an officer looks at it now. We keep trying until closing time, because a later answer can still get it going. Then we say what is frozen and send the customer to the bank | Automatic test of both endings |
| A caller never answers | The case decides with what it has shortly before the run ends, and says what is missing | Practice cases |

## 7. When a decision turns out to be wrong

A freeze is a belief, and beliefs change:

- **The caller's answer changes the picture.** The answer to "how did it happen?" is read as a story of its own. If it
  shows a purchase instead of a theft, the freeze is released, the case closes as rejected, and the customer is told.
- **The account's owner explains the money.** A release case compares the explanation with who really paid. Being the
  owner, being in need or being in a hurry is not enough. For a freeze of our own we know which payment it holds. Its
  amount alone could point to the owner's wages, because a bank may freeze one stolen payment in parts.
- **The rule is withdrawn.** The freeze is confirmed under a current rule or given up.

Each reversal is a step in the timeline: what we believed, what we learned, and for how many minutes the money was
locked. Money that we gave back is never frozen a second time.

**Officers can teach the service.** An officer marks a decision as wrong and says why. We save the circumstances of the
case, never names, accounts or amounts. In a later case with the same circumstances the service asks for a second
opinion with that correction in hand, and the case page quotes it. A correction can stop a freeze. It can't start one
that the records don't support, so a careless correction does no harm to a customer. And if we still decide against the
officer, the case is marked as unsure, so that somebody looks at it.

## 8. Who may see what

One file, [`visibility.py`](../backend/app/portal/visibility.py), decides this for every route. The page only draws what
the server sends.

| Viewer | Sees | Doesn't see | Why |
|---|---|---|---|
| The customer's bank | The whole case, in the customer's words | Full account numbers at other banks | It must answer its customer. The others are not its customers |
| A bank that holds, or held, the money | Its own account, the payments in and out, its freeze, the reasons and the rule | The customer's name, words and account number, and other banks' accounts | It must be able to defend the freeze. It doesn't need to know the victim for that |
| The bank of an account that a caller asks about | What we checked on that account, and our decision | Who asked, and their words | It should warn its customer. The caller's bank doesn't see what we checked, because that isn't its customer |
| Any other bank | The same "not found" as for a case that doesn't exist | Everything | Even the existence of a case is information |
| The administrator | Every step, failure and cost, and our standard replies | Customers' names and words, and answers taken from their own accounts | Running the service doesn't need them |

When two cases are linked, a bank learns only the other case's number, bank and outcome, and the account they share. That
is enough to see a pattern, and nothing about the other victim.

A bank that waits for approval or is suspended gets nothing from any route. Its customers are still helped, because
suspension closes the portal and not the service. Role, bank and approval are read from the database on each request, so
a suspension works at once.

Logs hold ids, never message texts, and a filter masks phone numbers in every line that any part of the program writes.

## 9. Data

```mermaid
erDiagram
    RUN_SESSION ||--o{ EVENT : receives
    RUN_SESSION ||--o{ MESSAGE : has
    RUN_SESSION ||--o{ CASE : has
    RUN_SESSION ||--o{ RULE_CHANGE : has
    CASE ||--o{ MESSAGE : "is about"
    CASE ||--o{ STATEMENT : "caller's answers"
    CASE ||--o{ ACTION : "sends"
    CASE ||--o{ FREEZE : "holds"
    CASE ||--o{ STEP : "timeline"
    CASE ||--o{ LLM_CALL : "costs"
    CASE ||--o{ CORRECTION : "is corrected by"
    BANK ||--o{ USER : employs
    BANK ||--o{ NOTICE : publishes
    BANK ||--o{ CORRECTION : writes
    USER ||--o{ CORRECTION : signs
```

`STEP` is the record that officers and judges read: when, what, why, which evidence, which document, and what we were
unsure about. It is written in the same transaction as the change it describes, so the two can't disagree.

## 10. What the language model costs

Every call is saved with its tokens, and its cost is worked out from Google's list prices, also while we use the free
plan. Each case page shows one number, and the admin page the total.

A typical case uses two or three short calls and costs about **$0.001**. The dearest one in our last practice runs cost
$0.003, and a whole run with nine cases and three other messages about $0.012. What keeps it low:

- The documents are never sent whole. Freezing rules are data, and a question gets only the few documents whose titles
  fit it.
- Each message and answer is read once, and the result is saved. Only a PDF that comes with a message is read twice:
  together with it, and once by itself.
- A second opinion is asked only when the signs point both ways.
- Replies about cases and reports to banks are put together by code and cost nothing.

Models are tried from the most capable down: 3.8 Flash, 3.6 Flash, 3.5 Flash-Lite, 3.1 Flash-Lite. On the free plan the
strongest ones are often overloaded, so most reading was done by 3.5 Flash-Lite in 1 to 4 seconds. When a model's daily
quota runs low, what is left is kept for decisions.

## 11. Limits, and what we would improve

| Limit today | What we would do next |
|---|---|
| The free plan sleeps without visitors, and one process is one point of failure | A paid instance, and a lock per case in the database so that two processes can share the work |
| The free Postgres is deleted after 30 days and has no backup | A paid database with daily backups |
| Warning signs use fixed limits that we chose from documents and practice cases | Measure them against real, closed cases and adjust them for each bank |
| Names are compared as words, so a spelling difference can hide a relative | Compare by sound across Bangla and Latin letters |
| We learn from corrections by similar circumstances only | Review them every month and turn good ones into rules |
| Skyline hides owners and onward payments, so the trail ends there | Agree a minimal shared record with that bank |
| A bank officer's sign-in is a password | Second factor, and single sign-on with the bank |
| One language model provider | A second provider behind the same router |
