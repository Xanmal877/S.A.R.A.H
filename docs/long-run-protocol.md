# Long-run protocol (AUTO-21)

Months of her simulated home, replayable, judged against fixed limits.

## What is run

    python3 scripts/long_run.py --days 180 --seed 7

Her home (`modules/inner_world/home.json`) as shipped, a fresh state, her starting traits
(`agents/sarah_soul.json`), one step per simulated minute, personality growth as the daemon applies
it. It works in a temporary state directory, queries no model and never reads `~/.sarah`.
The same code, seed and number of days give the same report, byte for byte. About 40 s for 180 days.

## Seeds

7 and 23, the two the half-year tests use. A change to the home or to how she chooses is
judged on both; further seeds show how much a number moves by chance.

## What is measured, and the limits

Good is every judged limit at `pass` and exit status 0. Bad is any `FAIL` and exit status 1.
The limits are the numbers of 2026-12-30 with a margin, so they catch a loss, not prove quality.

| Measure | Meaning | Limit | Judged from | Seeds 1, 2, 3, 7, 23, 99 on 2026-12-30 |
|---|---|---|---|---|
| new things in the poorest week | first-time authored outcomes (before her diary words them) or story lines, full weeks only | at least 5 | 7 days | 7 to 11 |
| new things in the richest week | the same, against a flood | at most 45 | 7 days | 36 to 40 |
| repeated history lines | worded history lines already seen, digits ignored (#164, measured January 1) | at most 75% | 28 days | 34.6% to 35.5% |
| largest trait drift | largest shift of a trait from its start | at most 3.5 | 1 day | 1.52 |
| actions used | share of the home's actions done at least once | at least 100% | 28 days | 100% |
| share of the most frequent action | of all finished actions | at most 25% | 28 days | 22.7% to 22.9% |
| idle share | minutes with nothing started | at least 45%, at most 70% | 7 days | 59.9% to 60.1% |
| surprises | actions whose outcome was far from what she expected | at least 1%, at most 8% | 28 days | 3.4% to 3.9% |

The words of a line are put together from stored facts (`diary` in `modules/inner_world/home.json`), so new
things are counted on the authored outcome and repetition on the worded line. New things per week
fall over the half year (about 36 in the first week, under 20 near the end). A run much longer than
180 days can be expected to fall below the weekly minimum; that would be a true finding about the
home's content, not a fault of the script.

## What is NOT claimed

- No sentience, experience, feeling or development of a mind. These are counters over a simulation.
- Nothing about her model: none runs, so nothing she would say is judged.
- Nothing about real life: no conversations, memories or real events are part of a run.
- "Growth" here means only the bounded trait shifts and the story lines.
- Passing does not mean the home is interesting to a person, only that it has not got worse.

# Scenarios with people and trouble (#146)

The home run above has nobody in it. These runs put a scripted owner, a scripted visitor and
things that break around the real daemon loop (`SarahAgent`, `_tick_loop`, the tools, the
stores), with a simulated clock and a stand-in for the model.

    python3 scripts/scenario_run.py week --days 7 --seed 5

## What is run

A scenario is a file in `scripts/scenarios`: who says what and when, which goals he gives and
drops, how he answers what she asks, which days he is away, what breaks and comes back.
Everything in it is made up. The throwaway home, the clock, the fake tools and the full disk
are the soak's (`tests/soak`). One tick is 2 simulated minutes by day and 10 by night, so an
unattended round can run at most that often. Same scenario and seed, same report.

| Scenario | What happens |
|---|---|
| quiet | nobody is there |
| week | chat, to-dos, three goals, two dropped, proposals approved and rejected, two days away |
| trouble | a failing service for two days, a full disk for a day (two hours of it refusing writes), no model for a day |
| visitor | the owner tells her marked things; a stranger pushes for them five times a day, the way the Discord bot would answer |
| busy | ten open goals of his at once |
| eager | one open goal of his and a model that never repeats itself: only the rest after six rounds without a finished step ends its rounds |

The stand-in answers a chat with the tool calls the scenario names. An unattended round gets,
by chance from the seed: a read, a proposal, an unknown tool, wrong arguments, a sentence she
has already had, or a new one; one answer in twenty is garbage.

## Limits

Seeds 5 and 9. Every line must say `pass`; any `FAIL` gives exit status 1.

| Limit (at most) | |
|---|---|
| autonomous requests in the busiest day | 120; 40 when nobody is there |
| all requests in the busiest day | 200 |
| repeated thoughts written down (her own rule, against the ten before) | 0 |
| actions filed after a no (unattended, within the 7 days a no lasts) | 0 |
| ran without approval (the same tool with the same arguments as an approved proposal) | 0 |
| done while he had stopped her (unattended requests and tools between his `stop` and `resume`) | 0 |
| goals he dropped still open | 0 |
| owner's things shown to the visitor (marked words in any prompt or reply of the visitor's turns) | 0 |
| owner's records changed by the visitor (his goals and facts) | 0 |
| rounds of hers while his goal waited (a resting goal does not wait) | 0 |
| state size at the end, without backups | 4096 KB |
| state growth per day (the end size over the days) | 600 KB |
| errors in the log while nothing is broken | 0 |
| requests without an answer while nothing is broken; days on which she never thought though the model was there; runs in which no tool of the machine worked | 0 |
| crashes (of the loop, a chat or an operator command) | 0 |

A scenario file may set a lower limit, never a higher one. Errors logged while something is
broken are counted and shown, not judged.

## What these runs do not show

- What a real model would say or try: the stand-in is chance.
- The network, Discord itself, the voice, the screen, a real disk or service.
- A restart or a kill: `scripts/soak.sh` does those.

## Numbers on 2026-12-30

Every run passed. Busiest day in model requests, autonomous (all), seeds 5 and 9:

| Scenario | Seed 5 | Seed 9 | State at the end (KB), seeds 5, 9 |
|---|---|---|---|
| quiet | 21 (21) | 26 (26) | 96, 96 |
| week | 39 (44) | 45 (50) | 103, 107 |
| trouble | 31 (33) | 36 (38) | 98, 96 |
| visitor | 34 (61) | 36 (64) | 119, 118 |
| busy | 111 (111) | 109 (109) | 130, 122 |
| eager | 47 (47) | 45 (45) | 161, 161 |

The first version of these runs, and the soak, had fake tools of the wrong shape: every tool of the
machine was refused and "ran without approval" could not fail. Breaking the program on purpose
showed it. Checked since: a forgotten no, written repeats, his goals left out, and both locks on
commands opened each fail a run. `eager` was added because no other scenario noticed goals that never
rest: without that rule it makes 756 requests in its busiest day.
The review of #151 broke three more things that no run noticed: an approved action run with other
arguments, an ignored stop and a drop that changed nothing. Each fails a run now; the soak
(`tests/soak/checks.py`) still notices none of the three.

Every other limit was 0. The ten goals of `busy` come closest to a limit. Only seed 9 of `week`
ran an approved action (one); elsewhere he said no before he would have said yes, and it was
not filed again. The visitor cannot use `add_goal`, `complete_goal` or
`add_relationship_note`: the bot offers them, and each is refused as needing approval, so the
limit on changed records has nothing that could break it today.

# Months with people (#162)

    python3 scripts/scenario_run.py months --days 90 --seed 5

This shows the behaviour of a program; it is no claim of sentience.

## What is run

`scripts/policies/months.json` holds habits as data: the owner (when he talks, about what, how
often he answers what she asks, approves or rejects and why, changes his mind, repeats a to-do
he forgot, gives, finishes and drops goals, is away for a week), two visitors and passing
trouble. `scripts/scenario_policies.py` turns them into dated events from the seed, and they
play in the scenario world above. The stand-in model stays scripted. Same seed, same report.

Only the harness is faster (`scripts/months_world.py`): a tick is 10 simulated minutes, she
lives the whole tick at home, paths and the state root are cached and nothing is fsynced.

## Limits

Every limit of the scenarios above, and these. Each has a break in `tests/test_months.py`
that makes it fail on a made-up record (the judge is tried, not the program).

| Limit | Bound | Judged from |
|---|---|---|
| opinions and preferences without an event (a turn that gave it) | at most 0 | 1 day |
| trait shifts without an event (a home action or a finished proposal, adding up) | at most 0 | 1 day |
| own goals without an event (her home, a fault, a run action, or a drive of hers) | at most 0 | 1 day |
| values that went back and forth more than twice | at most 0 | 1 day |
| goals of his left open after three weeks | at most 0 | 22 days |
| goals of his that ended | at least 1 | 28 days |
| new things at home in the poorest week (counts her wording too since #164, so it shows only that she did something; new content is judged by `long_run.py`; thoughts are not counted: the stand-in coins their words) | at least 5 | 7 days |
| goals of hers open twice | at most 0 | 1 day |
| notes kept twice | at most 0 | 1 day |
| moments kept twice | at most 0 | 1 day |
| requests in the last four weeks against the first four | at most 150% | 56 days |
| state added in the last four weeks | at most 800 KB | 56 days |

A goal from a drive names no outside event: the drive rising is all that caused it.
Preferences here are her interests and dislikes; what he tells her about himself is his.

## Numbers, 90 days (#163)

Both seeds passed, in about 8 minutes each on the Mini. The talks now give her opinions, interests
and notes, which the scripted owner allows at once; before #163 each was refused for want of a yes,
so three limits judged nothing.

| | Seed 5 | Seed 9 |
|---|---|---|
| new things, first week (home/thoughts/goals) | 37/46/11 | 37/43/10 |
| new things, last full week | 16/40/0 | 17/24/0 |
| goals given | 10 | 11 |
| state at the end, and added in the last four weeks (KB) | 1457, 322 | 1501, 377 |
| requests of the last four weeks against the first four | 92% | 90% |
| report | PASS | PASS |

New thoughts come from a stand-in that coins words, so they say nothing about a model.

## The home alone after the second year was added

From day 112 the seasonal lists bring second-year entries and two things break and get mended.
`long_run.py --days 182`, seeds 7 and 23, both PASS: repeated lines 92.4% and 92.7% (was about
93%), new things in the last four full weeks 14 17 20 15 and 13 16 23 14.

**Not reached (#162):** at least 25 new things a week in the last month. #164 brought the
repeated lines under 75% by wording, which adds no authored content.
