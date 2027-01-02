# Her mind decides, the model only speaks (#191)

Owner, January 1, 2027: "her thinking SHOULD NOT BE USING AN LLM. the MODEL [is her] VOICE. Not [her] THOUGHTS."

The pattern is Sakilera's Guide (`logic/people/translator.gd`, `hearing.gd`, `taking.gd`, `talk_answer.gd`, `talk_sheet.gd`): listen, hear, let her mind answer, speak, check.

| Step | Who | What |
|---|---|---|
| Ears | rules; for what no rule knows, the model as a translator | His words become entries of closed lists: what kind of remark, which deed of a given list, about what, in what tone. Every value is on a list or stands word for word in his message. What is not is dropped. Nothing here is a decision. |
| Mind | her code, `modules/mind/`, never a model | How she takes it, whether she will, what she does about it, which facts she tells, what she brings up herself, or silence. Same soul, same mood, same words: same decision. |
| Hands | the existing gate | Runs what her mind chose, under the same permissions, approvals, stop and audit as before. |
| Voice | the model | Gets her settled answer on a sheet and says it as her. It adds no deed, fact, promise, refusal or opinion. |
| Check | code | A line that claims what the sheet does not hold is asked for once more, then replaced by her own plain line from data. |

**Alone she needs no voice.** Her rounds, conclusions, notes, goals, wishes and look-ups are made by her mind. No model is called. She lives the same without internet, without a key and without a model.

**Without a voice she still hears, decides and does**, and answers in plain lines from data.

**What she cannot work out by rule she does not pretend to.** She looks it up, asks him, puts a worker on it (#188) or says she has no idea. A worker may use a model; it is a tool she commands, and its result is a report, not her thought.

**Common knowledge.** "What does a firewall do" is no thought of hers. Her mind decides to answer, and whether from her memory, a look-up or what everybody knows; only for the last may the voice use what it knows, and it is marked so on the sheet.

## Contract

- `modules/mind/` imports no model client, and neither does anything it imports. A test walks the imports.
- `ears.hear(text, lists, translate) -> [Heard]`, `translate` is handed in and may be None.
- `decide.answer(mind, heard, world) -> Answer`: `deeds` (tool, args), `stance` (yes, grudging, later, no, silent), `take`, `tells` (facts with their source), `mentions`, `asks`.
- `sheet.of(answer, results, mind, talk) -> str`, `speak.say(sheet, voice, answer, results, text, day) -> str`; `voice` is handed in and may be None.
- `alone.round(agent, want, hands) -> Thought`: `about`, `did`, `found`, `line`, `turned` (subject, source, take, consequence). A check that finds nothing is counted, not thought. A consequence lands in her stores: an opinion, an interest, a want, a plan for home, or something kept to tell him.
- `taste.of(character, topic, mind) -> Taste`: `like` from -1 to 1, `why`, `known`.
- `keep.after(talk) -> [Kept]`, `keep.remembers(character, heard, text) -> [fact]`: what she keeps and what comes back to her, by rule.

## Where a model is reached (checked January 1)

| Place | Is it a thought? | What happens |
|---|---|---|
| Talk with him (`sarah_cli.py`, `sarah_voice.py`) | yes, it chose everything | ears, mind, voice |
| Unattended rounds (`mainAgent.py`) | yes | no model |
| Memory, opinions, notes written through tools | yes | `keep.py`, `taste.py` |
| Discord (`discord/main.py`) | yes | the same mind; anybody but him, and everybody in a server channel, gets only what `modules/mind/who.json` lists |
| Her opening words (`reflection/initiative.py`) | no, she has already chosen | voice |
| Describing the screen (`perception/screen_watcher.py`, local only) | no, it is an eye | stays; what she makes of it is hers |
- Results of files, projects and workers are printed by code under her line and never given to the voice.
- `keep.which_to_ask(tool, args, memories) -> str`: what she holds two ways is asked before a deed that depends on it.
- A memory of one of his projects says which (`project`), and a question that names a project never gets another one's.
- An action that was cut off is "nobody can tell yet" until its check has looked (`modules/soul/experience/uncertain.py`).
