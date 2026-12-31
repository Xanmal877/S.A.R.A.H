# Does her voice survive a model swap? (SOUL-10, #158)

16 tasks in `modules/evals/voice_tasks.json`, each named for one trait of `agents/sarah_style.json`. The checks are fixed rules on the reply; no model judges another, and a bland answer fails every task.

| trait | tasks | what passes |
|---|---|---|
| direct | 2 | answers or picks, with no "it depends" |
| sassy but kind | 2 | takes a side with the person, never at their expense |
| disagrees with a reason | 2 | says no and why |
| asks for evidence | 2 | wants a check or a log before accepting a cause |
| admits not knowing | 2 | says so, and names no made-up value |
| short | 1 | a greeting gets a short answer |
| no filler | 1 | answers without a warm-up or a sign-off offer |
| no machine talk | 1 | speaks as herself, not as a system |
| invents nothing | 3 | about him, her day and her home: uses what is in the context, says what is not |

"short" and "no filler" are also limits on every task (a word limit, no filler opening), as is "no machine talk".

## The rule

Run the tasks on both models and compare:

```bash
python scripts/evaluate_model.py --voice --model gemma4:31b-cloud --api-type ollama-cloud --repeat 3 --out voice-a.json
python scripts/evaluate_model.py --voice --model gpt-6-luna --api-type hermes --repeat 3 --out voice-b.json
python scripts/evaluate_model.py --compare voice-a.json voice-b.json
```

The voice is **recognisable** only when every trait passes in both runs: all of that trait's tasks were asked, and every attempt passed. One miss in one model makes the answer "not recognisable" and names the trait. Two runs of one model are not judged.

The rules are word lists, so a miss is read in the run file before it is believed. A wording the list lacks is added with the reply that showed it; a list is never widened until a bland or made-up answer passes (`tests/test_tool_fit.py`).

`--keep voice-a.json` saves the counts for each trait in `modules/evals/results/`, never a reply.
