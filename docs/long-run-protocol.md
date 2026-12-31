# Long-run protocol (AUTO-21)

Months of her simulated home, replayable, judged against fixed limits.

## What is run

    python3 scripts/long_run.py --days 180 --seed 7

Her home (`modules/inner_world/home.json`) as shipped, a fresh state, her starting traits
(`agents/sarah.py`), one step per simulated minute, personality growth as the daemon applies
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
| new things in the poorest week | first-time sights or story lines, full weeks only | at least 5 | 7 days | 7 to 11 |
| new things in the richest week | the same, against a flood | at most 45 | 7 days | 36 to 40 |
| repeated history lines | history lines already seen, digits ignored | at most 96% | 28 days | 93.1% to 93.4% |
| largest trait drift | largest shift of a trait from its start | at most 3.5 | 1 day | 1.52 |
| actions used | share of the home's actions done at least once | at least 100% | 28 days | 100% |
| share of the most frequent action | of all finished actions | at most 25% | 28 days | 22.7% to 22.9% |
| idle share | minutes with nothing started | at least 45%, at most 70% | 7 days | 59.9% to 60.1% |
| surprises | actions whose outcome was far from what she expected | at least 1%, at most 8% | 28 days | 3.4% to 3.9% |

Repetition is high: most of what she notices she has noticed before. New things per week
also fall over the half year (about 37 to 40 in the first week, under 20 near the end).
A run much longer than 180 days can be expected to fall below the weekly minimum; that
would be a true finding about the home's content, not a fault of the script.

## What is NOT claimed

- No sentience, experience, feeling or development of a mind. These are counters over a simulation.
- Nothing about her model: none runs, so nothing she would say is judged.
- Nothing about real life: no conversations, memories or real events are part of a run.
- "Growth" here means only the bounded trait shifts and the story lines.
- Passing does not mean the home is interesting to a person, only that it has not got worse.
