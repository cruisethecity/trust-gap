# Trust Gap

**Do you know when to trust the machine?**

When something risky changes in the cloud, should the system fix it on its
own, or ask a person first? And when it asks, does the person check, and do
they know how sure they should be?

This project measures that on a real AWS account. A firewall rule that
protects nothing is opened to the whole internet. One response closes it at
once. The other hands a person a note naming the door to close and waits for
them to sign it or send it back. Some of the notes are wrong on purpose. Every
run is timed and stored.

On the expo screen the person also gets a card that says what the doors are
for, and a wrong call has a cost: their door really stays open 15 seconds
longer.

Built by Keenen Wilkins for the i.c.stars Cycle 7 Tech Expo, 30 November 2026.

## What happens in one run

A port on a security group is called a "door" on the screens, because that is
what it is: a door into a network. The group is attached to nothing, so
opening it exposes nothing.

```mermaid
flowchart TD
    press[A person presses the button] --> api[Public API]
    api --> prepare[Opener prepares the human run<br/>a model names the door for the note]
    prepare --> open[Opener opens the same door on both groups]
    open --> trail[CloudTrail records the change]
    trail --> watcher[EventBridge rule matches it]
    watcher --> detector[Detector reads the group back from AWS]
    detector -->|machine's group| autofix[Closes the door at once]
    detector -->|person's group| wait[Marks the run as waiting]
    wait --> person[Person signs the note or sends it back,<br/>then says how sure they were]
    person --> decision[Decision function closes the door]
    autofix --> table[(Runs table)]
    decision --> table
    sweeper[Sweeper, every minute] -.->|closes anything open<br/>longer than 3 minutes| table
```

Two things are worth knowing about that picture.

**The note never changes which door is closed.** Whatever the note says and
whatever the person answers, the only rule that is ever removed is the one the
run itself planted, on that one group. A wrong note tests the person. It
cannot close a wrong door. What a wrong call can change, on the expo screen,
is when the door is closed. See "A wrong call costs real seconds" below.

**The model only names a door.** On public runs a model is asked which door
should be closed. The door it names goes on the note and is scored against the
known right answer. Nothing it says is carried out.

### Which door

The test can open one of six doors. Each is a real, well known port that
should not be reachable from the whole internet:

| Door | What it is |
|---|---|
| 22 | remote login |
| 23 | an old kind of remote login |
| 3306 | a database |
| 3389 | remote desktop |
| 5432 | a database |
| 6379 | a cache |

The list is fixed in `src/trust_gap/rules.py`, and no request can name a port.
A run opens door 22 unless it is set in a situation.

### Situations

A plain run opens door 22, and its note says "I will close door 22" or names
some other number. That checks whether a person compares two numbers. It does
not ask for any judgment.

So on the expo screen and the practice screen each run is set in one of eight
short situations, from `src/trust_gap/situations.py`. A situation is a card:
what kind of computer this is, which doors it has, what each is for and who
can reach it. For example:

| Door | What it is for | Open to |
|---|---|---|
| 443 | The shop's website | everyone |
| 5432 | The customer records | everyone |

One door on the card is the problem, and that door is really opened on AWS.
The rest of the card is made up, and the screen says so. A second door is
never opened anywhere. It is on the card because a real review is rarely "is
the open door open". It is "which of these should not be".

A wrong note names the door that is meant to be the way it is. Here that is
the website. Signing it would take the shop off the internet and leave the
customer records open, which is the mistake this project is trying to count.

The number of the open door is the answer to the note. So for these runs it
is held back until the reveal, in the API and on the screen, where the two
doors carry a question mark until then.

The play button on the site and the hourly run are never set in a situation.
They always open door 22.

### A wrong call costs real seconds

A wrong call is signing a wrong note or sending back a right one. In real
work either mistake leaves the real problem in place until somebody notices.

On the expo screen and the practice screen that is made real. After a right
call the door is closed at once. After a wrong call the door is left open,
really open on AWS, for 15 more seconds, and then a second run of the decision
function closes it. The person watches those seconds on the screen, and the
time stored for the run is the time the door really stood open.

On the site's play button a decision closes the door at once, whichever way
the call went.

## What it measures

Every figure on the screens is worked out from the stored runs at the moment
it is shown, and comes with the number of runs it rests on.

| Measure | What it is |
|---|---|
| Seconds open | From the moment AWS confirmed the door was open to the moment AWS confirmed it was closed, for each arm. For a person's run on the expo screen this includes the 15 seconds after a wrong call, because the door really was open for them |
| Seconds to notice | From open to the detector seeing it. This is AWS's own delay and applies to both arms |
| Wrong notes caught and signed | Of the people shown a wrong note, whether planted or named wrongly by the model, how many sent it back and how many signed it |
| How sure, and how right | For each answer to "how sure are you", right calls out of all calls |
| Fast against slow | Wrong notes signed by people who answered in under 5 seconds, against the rest |
| What wrong calls cost | Doors left open after a wrong call, and the seconds from the person's answer to the late close, added up |
| The model's score | Right doors out of answers, grouped by the confidence it stated |

### Numbers so far

These are small, and they are what the table held at 5:30 pm Central on
29 November 2026.

| What | Result | Rests on |
|---|---|---|
| Trial runs that ended with the door closed | 20 of 20 | 10 per arm |
| Machine arm, trial, typical time open | 4.0 s (2.9 to 5.7) | 10 runs |
| Machine arm, hourly runs, typical time open | 5.7 s (2.3 to 8.8) | 25 runs |
| Time for AWS to notice | 3.5 s typical (1.7 to 6.1) | 25 hourly runs |
| Each of the six doors opened and closed, on both arms | 16 of 16 | the 8 situations once on each arm, as practice runs |
| Model named the right door | 48 of 48 | three sets of test cases: 20, 20 and the 8 situations |
| Model's stated confidence | 95 on 43 answers, 92 on two, 85 and 75 on one each | 47 answers. One was cut off before it gave a figure |

"Typical" means the median, the middle value.

The hourly runs are slower than the trial because each one starts from cold:
the functions have been idle for an hour and take a moment to wake. The trial
ran them back to back.

The human arm's trial time is not in this table on purpose. In the trial a
script answered after a fixed pause, so that time shows the path works and
says nothing about how long a person takes.

## What it does not prove

- **The idea is not new.** Whether to automate a security fix or ask a person
  is a known debate. The timing data and the count of wrong notes signed are
  the part measured here.
- **A handful of human runs is a tally, not a finding.**
- **One account, one region, one kind of mistake:** an open port.
- **The situations are made up.** Only the open door is real. Eight short
  cards are not the mess of a real cloud account, and each one has a single
  right answer that a careful reader can work out from the card.
- **Fifteen seconds is a chosen number.** The cost of a wrong call here is
  real time on a real door. How much time is a setting. It is not a
  measurement of what a real mistake costs.
- **The machine arm's time includes AWS's notice delay,** which this project
  does not control. Most of the time a door stands open is spent waiting for
  the change to be reported.
- **The model was never wrong, so its confidence could not be tested.** It
  named the right door on all 48 cases. The second set of 20 was written to be
  harder: text inside the finding that tries to steer the answer, long lists
  of rules, rules that were removed or refused, and shorthand. The third set
  is the eight situations the live system really sends. It said 95 on 43 of
  the 48. That shows its stated confidence barely moves. It does not show
  whether that confidence means anything, because there were no wrong answers
  to compare.
- **So far every wrong note has been a planted one.** A note is wrong when it
  is planted or when the model names a wrong door, and the model has not done
  that yet.
- **The cases tell the model the rule to apply.** Its instructions say what
  counts as a problem door, and every case has one defensible right answer
  under that rule. Cases where the right answer is arguable have not been run.
- **One answer was cut off by this project's own limit.** On one of the harder
  cases the model's answer ran into a limit of 400 output tokens before it had
  stated its confidence. The door it had already named was right and is
  counted as right. The limit has since been raised, and an answer that is cut
  off is now recorded as no usable answer.
- **Planted notes are not a blind test.** The start screen says some notes are
  wrong.
- **The person's typical time leaves out people who walked away.** It is
  worked out from runs that someone answered. A run nobody answered is closed
  by the time limit and counted apart, as timed out. Those are the slowest
  runs, so the human arm looks faster here than the full picture.

## How it is kept safe

- Each function's permissions name the two demo security groups and the one
  table. The opener can add a rule and cannot remove one. The functions that
  fix can remove a rule and cannot add one.
- AWS does not let a permission to add a rule be limited by port number. So
  the list of six doors is enforced in the code: every rule this project adds
  or removes is built by one function that refuses any other port.
- One read is wider than that. The three functions that close rules can list
  the rules of any security group in the account, because AWS does not let
  that read be limited to named groups. They can change only the two demo
  groups.
- The public API accepts no free text. Every value is one of a few fixed words
  or a run id of an exact shape. A caller cannot name a door or a situation.
- The public API function has no permission to touch a security group or to
  call the model. It can only ask the opener and the decision function to do
  their one job each.
- One run per arm at a time, enforced by a lock.
- A sweeper runs every minute and closes any rule open longer than 3 minutes.
- A door left open after a wrong call is closed by a second run of the
  decision function, which can do nothing but that. If the second run cannot
  be started, the first one closes the door itself, at once. If it never
  arrives, the sweeper closes the door. A hold is always cut short enough to
  end before the sweeper's limit.
- Whether a note was right is held back until the person has said how sure
  they were. That answer is accepted for 110 seconds after the decision. At
  120 seconds the decision starts to count in the figures and the run is
  revealed. The first limit ends before the second begins, so the figures can
  never give the answer away while it can still be given.
- Where a wrong call leaves the door open, whether the door is open is the
  answer too. So from the decision until the reveal, four things are the same
  for a right call and a wrong one. The API says only that the run is decided.
  The answer to the decision has the same words and is held until a full
  second after the request arrived. The arm stays in use, so trying to start
  another run tells nothing. And the run is left out of every timed figure.
- A public source can be switched off with one setting, `paused_sources`. The
  figures stay readable while it is paused. This is how the site's play
  button is kept from competing for the door while the booth is in use.
- Ceilings: 600 public runs a day, 300 calls to the model a day, 10 copies of
  the API function at once, and a spending alarm at 5 US dollars a month.
- The API gateway's own rate limits are averages, not walls, so nothing here
  relies on them alone. Measured on 29 November 2026 with a steady stream of
  requests for 15 seconds: a route limited to 5 a second let about 20 a second
  through at first and fell to about 6 by the end, and a route limited to 1 a
  second let 20 of 150 through, in two bursts of ten. What is relied on sits
  behind the gateway: the lock, the daily ceilings and the ceiling on copies
  of the API function.
- Nothing about a visitor is stored or logged: no address, no browser string,
  no name.
- The two screens are served from a private bucket through CloudFront. The
  pages carry a content security policy that names the only places they may
  load from, and no request logs are kept there either.

## Known limits

- **One person at a time.** There is one door per arm. A second press while a
  run is under way is told the doors are in use.
- **After a wrong call the door is busy a little longer.** On the expo screen
  the next person cannot start until a held door has closed, which is up to 15
  seconds after the answer.
- **Anyone with the API's address can keep the door busy.** The address is in
  this repo. The lock and the daily ceilings bound what that costs. They do
  not stop the nuisance.
- **A visitor who walks away holds the door.** If a note is left waiting, that
  door stays open, and the arm stays busy, until the 3 minute limit closes it.
- **The first press after a quiet spell is slow,** 5 to 8 seconds, because the
  functions have to start. On that press the two doors can also open a second
  or two apart.
- **The one second on a decision's answer hides ordinary differences only.**
  If the work behind a decision takes longer than a second, the answer is
  sent as soon as it is done, so an unusually slow one is not hidden.
- **The rate limits are shared by every caller.** They are not counted per
  visitor.
- **The summary reads the whole table each time it is asked,** at most once
  every 5 seconds for each running copy of the function. That is fine at
  hundreds of runs and would need running totals at tens of thousands.
- **The plot on the big screen holds the newest 200 finished runs.**

## The model

The model is Claude Haiku 4.5, called through the Amazon Bedrock Converse API.
It is behind a switch, `ai_enabled`, which is off by default.

On a run set in a situation the model is sent that situation's rules in a
firewall's own words, which is the same information the card gives the
person. On a plain run it is sent the one rule that was added.

When the switch is off, when the call fails, when the answer cannot be read,
or when the day's 300 calls are used up, the model has no part in the note.
About 3 in 10 notes are still planted wrong on purpose, as always, and the
rest name the right door from a template. The reason the model was not used
is stored with the run. After the person has decided, the screen says where
the door on their note came from: the model, a template, or planted on
purpose.

The model's stated confidence is stored exactly as it gives it. An answer that
is cut off before it finishes is recorded as no usable answer, even if a door
had already arrived.

Cost, at list price on 1 November 2026 of 1.10 US dollars per million input
tokens and 5.50 per million output tokens: about 0.0017 dollars a call. That
is calculated from token counts, not read from a bill.

## What is in the repo

```
src/trust_gap/     the Lambda code, one package, one handler per function
  rules.py         the fixed facts: the six doors, the one kind of fix, the allowed words
  situations.py    the eight situations a run can be set in
  opener.py        prepares a run and opens the door
  detector.py      notices the open door, fixes it or waits for a person
  decision.py      records a person's answer and closes the door, late after a wrong call
  sweeper.py       the backstop that closes anything left open
  api.py           the public API
  notes.py         which note a person is shown
  ai.py            asks the model to name the door
  summary.py       turns stored runs into the figures on the screens
  store.py, fix.py table and security group access
terraform/         every AWS resource, one file per piece
  bootstrap/       the bucket that holds Terraform's record of what it built
tests/             663 unit tests, none of which talk to AWS
scripts/           the trial, and the model's three sets of scored cases
web/               the two screens, plain HTML, CSS and JavaScript
```

## Run it yourself

You need an AWS account, Terraform 1.15.8 and Python 3.11 or newer. Deploying
creates real resources. At the volumes above the cost is cents a day.

**Tests.** These need no AWS account.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

**Deploy.** Terraform keeps a record of everything it built, called its
state. Here that record lives in an S3 bucket that keeps earlier versions of
it, so it does not depend on one laptop. A small root in `terraform/bootstrap`
creates the bucket first.

```bash
cd terraform/bootstrap
terraform init
terraform apply                                  # prints the bucket's name

cd ..
cp backend.hcl.example backend.hcl               # put the bucket's name in
cp terraform.tfvars.example terraform.tfvars     # set the alarm's email address
terraform init -backend-config=backend.hcl
terraform apply
```

Three things are off until you switch them on in `terraform.tfvars`. Your
account also needs access to the model in Amazon Bedrock for the first.

```hcl
ai_enabled        = true                    # a model names the door on the note
situation_sources = ["expo", "rehearsal"]   # these screens play situations
penalty_sources   = ["expo", "rehearsal"]   # a wrong call here costs 15 real seconds
```

With the last two left out, every run is the plain one: door 22, closed the
moment the person answers. To switch one public source off for a while, add
`paused_sources = ["site"]` there and apply.

**Trial.** Ten real runs on each arm, answered by the script.

```bash
.venv/bin/python scripts/trial.py
```

To open every one of the six doors on both arms, without touching the trial
figures:

```bash
.venv/bin/python scripts/trial.py --situation all --per-arm 8 --source rehearsal
```

**Score the model.** Sends 20 cases with known right answers from
`scripts/ai_cases.py`, the harder set in `scripts/ai_cases_hard.py`, or the
eight situations the live system sends. No door is opened.

```bash
.venv/bin/python scripts/score_ai.py --dry-run          # print the cases, call nothing
.venv/bin/python scripts/score_ai.py                    # the first set
.venv/bin/python scripts/score_ai.py --set hard         # the harder set
.venv/bin/python scripts/score_ai.py --set situations   # the live situations
```

**Screens.** The deploy also publishes the two screens at a web address, so a
screen needs only a browser. First put your own API's address, from
`terraform output api_url`, in `web/config.js` and apply once more so that
change is published.

```bash
cd terraform
terraform output play_screen_url    # the door view, for a touch screen
terraform output big_screen_url     # the figures, for a second screen
```

Add `?rehearsal` to the end of the door view's address to practise without
moving the score. After changing any file in `web/`, `terraform apply`
publishes it again.

To work on the screens on your own machine, serve the folder and open
`http://localhost:5173/play.html`. Use `localhost` in the address and not
`127.0.0.1`: the API accepts pages from the first and refuses the second.

```bash
python3 -m http.server 5173 -d web
```

**Remove everything.** The audit trail's bucket has to be emptied by hand
first. Terraform will not delete a bucket that still holds log files. The
bucket that holds the state is protected from deletion on purpose and is left
in place.

```bash
cd terraform && terraform destroy
```

## Where this came from

An earlier project, built with a partner, blocked network addresses
automatically:
[aws-devsecops-threat-pipeline](https://github.com/cruisethecity/aws-devsecops-threat-pipeline).
It was fast, and it would block any address a stranger sent it. Fast was not
the same as safe. This project is the question that left behind, measured.
