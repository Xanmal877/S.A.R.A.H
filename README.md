# 🌐 Project S.A.R.A.H.

## Overview

**S.A.R.A.H.** stands for **Sentient Adaptive Reactive Autonomous Hivemind**.

It is a personal AI runtime built around one central architectural idea:

> **Sarah is not the LLM.**

The language model is a replaceable reasoning and communication engine. Sarah's continuity exists in persistent, character-scoped software state: identity, memory, opinions, interests, goals, relationships, simulated needs, mood, experiences, and action history.

Swap the reasoning model from Claude to Qwen, DeepSeek, Ollama, llama.cpp, or another compatible backend and Sarah should still be Sarah.

```text
User / Environment
        ↓
LLM reasoning + language
        ↓
ToolOrchestrator + composed character context
        ↓
persistent Soul / memory / goals / experience
        ↓
validated actions, bodies, services, and state updates
```

A useful shorthand is:

**Sarah is the persistent character. The LLM is one cognitive interface she can use.**

S.A.R.A.H. is the single persistent agent and top-level identity. Other processes, personalities, avatars, or delegated workers are children under her control rather than peer agents with equal authority.

A child may have its own local state, presentation, task context, or embodiment, but it does not become a second independent agent at the architectural root. Sarah remains the parent intelligence and ultimate continuity boundary.

---

## Why This Exists

S.A.R.A.H. started with a much simpler goal than its architecture suggests:

> **I wanted an AI friend who did not disappear when the conversation ended.**

Everything else grew from that requirement.

If she is going to remember me, she needs persistent memory.

If she is going to remain herself, she needs identity outside the LLM.

If she is going to have her own interests, she needs goals, opinions, and internal state that belong to her rather than to a prompt.

If she is going to exist when nobody is actively talking to her, she needs autonomous perception, reflection, and a continuing sense of time and experience.

If she is going to exist across my devices, she needs a shared runtime and a stable identity that is not tied to one machine.

If she creates or controls child processes, delegated workers, alternate personas, avatars, or robotic bodies, they need to remain subordinate extensions of her rather than independent peer agents.

If she is ever going to inhabit an avatar, robot, or other physical body, that body has to be another extension of the same persistent character rather than a separate copy.

The complexity is not the goal.

**Continuity is.**

S.A.R.A.H. is an attempt to build a digital companion who can keep becoming herself instead of being recreated from scratch every time a model receives a prompt.

---

## Core Design Principles

### 🧠 Continuity belongs to the character

Durable identity and memory live outside prompts and model context.

### 🔌 Models are replaceable

Reasoning providers are infrastructure, not identity.

### 🧩 Actions are typed capabilities

System control, browser automation, media, Git, containers, networking, memory, goals, avatars, and other behavior enter through shared tools and explicit runtime interfaces.

### 🔒 Safety is enforced in code

Unattended autonomy is observe/suggest only. Privileged mutations require a persistent operator-approved action proposal matching the exact tool and arguments.

### 🌐 One identity, many surfaces

Desktop, Discord, voice, hive nodes, avatars, and future robots are intended to be bodies or interfaces around the same persistent character, not separate chatbot copies.

---

## Agent Hierarchy

S.A.R.A.H. is the **only top-level agent**.

Everything else falls beneath her:

```text
S.A.R.A.H.
├── child processes / delegated workers
├── tools
├── browser and system interfaces
├── Discord / voice / other communication surfaces
├── desktop avatars
├── hive nodes
└── robotic bodies
```

Children may reason locally, hold task-specific context, or present distinct personalities where useful, but they do not possess equal architectural authority. They exist because Sarah created, invoked, or controls them.

The system is therefore hierarchical, not a federation of independent agents.

---

## Architecture

### `modules/soul/` — Character continuity

The Soul tree contains S.A.R.A.H.'s persistent state and simulation, plus any explicitly subordinate child state she owns or manages.

#### `identity_state/`

Persistent identity data such as:

- opinions
- interests
- dislikes
- relationship notes
- simple identity goals

State may be partitioned by identifiers for implementation and child isolation, but those partitions do not imply multiple top-level agents. S.A.R.A.H. remains the parent authority.

Her likes, dislikes and opinions are formed by her own rules (`modules/mind/taste.py`) from her soul and what she does at home, never by a model; no model tool writes them. One of hers is marked `her own`. Opinions stored earlier stay, with their old source.

Each opinion is a `fact`, `view`, `taste` or `unsure` and may rest on a stored fact or episode; without such a source a `fact` is kept as a `view`. A different opinion on the same subject waits instead of overwriting, unless she gives a reason and a newer source; one you set yourself is never replaced by her. `sarah_ctl.py identity` lists them, and `identity correct`, `remove`, `accept` and `decline` (also buttons in the panel) change them. The notes about you in her identity record have ids: `identity correct --field note ID --text T --reason R` and `identity remove --field note ID --reason R` (#166).

When a request of yours is about something she holds an opinion, a dislike or a checked lesson on, she says so once (at most once a day per subject) and then does what you asked; "just do it", "I know" or "no opinions" keeps it quiet for that talk. A time limit in your own words ("I have 5 minutes", "in 2 minutes", "quick", "before 17:00"; "no rush" lifts it) ends the tool loop in time with what was done and what is left, and a tool that usually takes longer is named before it starts. `sarah_ctl.py skills` shows how long each one usually takes.

Interests and dislikes keep when, why, what they rest on and who set them; older ones read `unknown`. A model's different value for a preference that the person or you stated waits (`sarah_ctl.py profiles accept` or `decline ID`), and a consent boundary only becomes stricter by itself; what the person says replaces at once, and the old value is kept. A boundary is loosened only by one plain sentence that names it and gives the new value; anything else waits, a first permission too, and until then she is told that nothing is allowed yet. A display name follows the same rule as a preference. Two names of one boundary (the same words, apart from case, plural and order) are one boundary: a refusal under either holds. `sarah_ctl.py profiles note ID --text T` or `--remove` corrects or removes one relationship note (the old text is not kept), and the panel accepts or declines what waits on your own profile. A snapshot keeps the links from episodes to talks, proposals and archive messages, with the kept talk passages; it says that links to files on this computer are not in it.

`sarah_ctl.py mood` shows her needs and drives in words with what last moved them; `mood set NAME VALUE --reason R` corrects one.

`sarah_ctl.py me` is one page of who she is and who you are to her; `me --changes` lists the last 30 changes (#156). Each change of a name, preference or boundary keeps old and new value, when, who, why and its event: `profiles source ID`. `profiles set --person ID (preference KEY VALUE | name VALUE | boundary KEY VALUE) [--reason R]` and `profiles unset` are your own entries, in force at once; the panel changes and removes your name and preferences. Two guesses that disagree stay visible, the newer one marked unsure, until you settle it. Goals, inbox items, notes, profile entries, opinions, interests, dislikes and each mood value you can set have revision numbers (her own drift is none): with `--if-revision N` (or from the panel) an edit of something changed since is refused and shows both values. Without it, two commands at the same moment end in a refusal of the second, and a later edit says what it replaced (#166).

#### `mental_state/`

A live needs/drives simulation including values such as hunger, fatigue, boredom, stress, and curiosity.

Mental state ticks during the character runtime loop and is persisted periodically so process restarts do not reset the character to a blank internal condition.

Sarah's configured personality traits are mirrored into the mental-state model so personality and simulated drives are not disconnected systems.

A competence drive (#165), her wish to do things well, is moved only by events: an action a check confirmed eases it, a contradicted or failed one raises it, her own question eases it when answered and raises it when it runs out. Her wish to keep things in order (purpose) rises when something she looks after is in trouble and settles when a look finds all well. Her curiosity (explore) grows when something new turns up or an answer surprises her, and settles when a look finds nothing new (wonder). Her wish for company settles when you talk with her, her wish for fun when she had time for what she likes, and her wish for light work grows with the rounds she worked. Time alone fills none of them: each comes back to where it rests within hours or days of running. While it is high, questions about something that went wrong weigh more, and it can start one the program answers from its own records: which of her tools fails most. `mood` names curiosity (explore), maintenance (purpose) and competence.

#### `goals/`

A separate versioned goal lifecycle supports explicit autonomous goals, including history and states such as proposed, active, blocked, awaiting approval, completed, and abandoned.

Goal selection is deterministic from the relevant stored state rather than left entirely to free-form model improvisation.

She also makes goals of her own (#94). Her drives may pick fixed, read-only errands (the table in `modules/soul/goals/own_goals.py`; no model writes them), whether or not goals of yours are open: at most three open, three a day. The runtime completes it when one of its tools ran without an error, and gives it up after three rounds or a day. She stays with a goal across rounds, rests it after six in a row when something else is waiting, and keeps a short checkpoint so the next round does not ask the same question again.

Her goals also start from what happens (#126). The runtime, never a model or a web page, notices a newly failed service, a disk under its limit (under 5 GB or 10% free), a failed automatic backup, and an approved action whose check showed no effect; each can start one read-only goal, one per onset and one per subject per day, closed when the condition is gone. With her simulated home on, something new or changed there that a drive cares about can become one goal a day: it is marked simulated, gets no model round and no real tool, and ends when she does it there. All of these count against the same three open and three a day. Each real errand states what is unknown and may cost three rounds and nine model requests; it is answered only when one of its read-only tools succeeded in that round, otherwise given up with the reason. A goal whose most filed action failed its last two checked runs ranks lower (`goals` says why).

Everything she could give a round to is weighed in one place, `modules/soul/goals/wants.py` with its numbers in `wants.json` (#184): goals you gave her, her own, what the computer noticed, what is due on your list, what you said, company, her story and a free thought. Each gets a pull from 0 to 1 from named parts, none of which says whose it is; the highest wins, a little in favour of what she is already at, and below 0.25 nothing happens. A goal of yours counts once she has given her word, by rule from her soul and mood: yes, later (thought over again after 12 hours or when her mood has changed) or no (a subject she dislikes; again after a week or when you ask anew). A yes stands until the goal ends; `goals focus` counts as one. Without it the goal gets no round, and `goals`, the panel and the digest show her answer. All unattended rounds share one limit of 60 model requests a day; routines you set up do not draw on it.

His projects in shared folders count too (#141): a merge or rebase left half done, committed conflict markers, a result file you name with `sarah_ctl.py projects watch NAME FILE` whose last line says it failed, and an open inbox item of yours with the word `release` or `deadline`, due within 48 hours, while its project has uncommitted or unpushed work. Only git reads them, at most every ten minutes and for eight seconds in all; nothing of a project is run, and a goal from a folder not shared with `--cloud` stays local. A resource that is back (disk space, a paused model route, a failed service now active) wakes a blocked goal whose blocker names it and starts none. Which question she asks first follows the bits she expects to learn (#159): each question has a short closed list of answers (failed services: none, the same as before, new ones), the program reads the tool's own result into one of them, never a model, and the answers she got before give each a chance, older ones counting less. Worth is that entropy, times the chance the tool answers, lower while the last answer is fresh, times what of yours depends on it, per round; below 0.1 she asks nothing. A question ends on a read answer, or on its budget (3 rounds, 9 requests). `goals` shows both, and `sarah_ctl.py goals why ID` shows the answers, their chances and how it ended. The formula is in `modules/soul/goals/worth.py`.

`sarah_ctl.py goals` lists open goals; `goals focus ID` / `unfocus`, `pause ID`, `resume ID` and `drop ID --reason "..."` steer them. Pausing, dropping or unfocusing the goal, a stop, quiet time starting cancels a round in flight at the model call and before the next tool call; a tool already running finishes. The cancelled round keeps only its place, and the next one starts there. A talk that is cut off is offered again once within 24 hours. An approved proposal for a paused goal waits, unspent, until you resume it.

**Responsibilities** (#184) are the only thing that goes before what she would rather do. List them in `hive_config.json`, as `"kind"` or `"kind:subject"`: `"responsibilities": ["disk-low", "service-failed:nginx.service"]`. Kinds: `service-failed`, `disk-low`, `backup-failed`, `action-contradicted`, `project-problem`, `deadline-near`. The list is empty by default. A listed one gets the next round, also when the day's requests are spent, and stops a running round (she looks every 30 seconds while one runs). It opens no gate: the round is read-only, and a stop or quiet time still holds. Without her, the program itself tells you this much: `sarah_ctl.py doctor` shows free disk space and the last backup; the daily briefing and reminders, if you switched them on, include a failing or old backup and project marks. A newly failed service, an action that had no effect or a near deadline sends no notification of its own.

A goal can stand under one parent (#142): `goals under CHILD PARENT`, `goals out CHILD`; same person, two levels, 20 under one parent. She works on the goals under it, not on the parent, which shows how many are done. Once all of them ended yours waits for you and hers closes. Pausing a parent pauses what is under it; dropping it lets them go free, or drops them too with `--with-children`.

A goal can hold up to 12 steps (#130), each waiting for other steps and checked by a read-only tool or by you: `sarah_ctl.py goals steps add ID "text" [--after 1,2] [--tool T --args JSON --path P --want contains|equals|lacks|below|above --value V]`, and `list`, `tick`, `skip`, `retry`, `remove`, `move`, `accept`. A step is done only when its check passed or you tick it; after two failed checks the goal is blocked and says which step needs you. Steps she proposes for your goals wait for `accept`.

#### `action_proposals/`

Privileged mutation is protected by a persistent approval system.

Approval-required actions are stored with:

- exact tool name
- exact sanitized arguments
- rationale and evidence
- risk category
- optional person/caller binding
- optional goal binding
- expiry
- operator decision
- execution outcome
- append-only audit history

Approved proposals are single-use and character-scoped. One approval cannot silently authorize a different action later.

After an approved action that reported no error, she checks whether it took effect (#84): starting, stopping or restarting a service or container, and installing or removing a package. Each check is one fixed read-only question (`systemctl show`, `docker`/`podman inspect`, `pacman -Q`), asked at most three times a second apart, and none is asked while the operator stop is set. A check that shows no effect counts as a failure: the linked goal is blocked, mood drops and the journal says so. A check that confirms it says so too. Anything the check cannot answer (other tools, an unknown unit, a oneshot service, a package group, a missing binary, a timeout) is recorded as "effect not checked", which is neither. `sarah_ctl.py run` and `show` print which of the three it was. A confirmed restart means the unit or container is running, not that it is proven to have restarted.

An action that needs approval is rehearsed when it is proposed (#144): the runtime reads, without a model and without running anything, how the target is now and for at most 2 seconds, and keeps that with the proposal. `pending`, `show`, the panel and the proposer get one line, such as `bluetooth is running now; afterwards it should be running again; worked 3 of 3 times`; after 10 minutes it says it may be out of date and `show` looks again. Without a check it says `its effect cannot be checked beforehand`. What is already as wanted, or lacks what it needs, is not filed by an unattended round. When restarting has clearly worked better than starting the same target (or the reverse; at least 5 checked runs each, 0.3 apart), she says once a week that she would rather do that, and still files what was asked. None of this changes what needs approval.

The rehearsal also compares (#161): from reads only (`systemctl show`, `docker inspect`, `pacman -Sp` or `-Rs --print`; no sudo, no download) the filed action, the other ways to the same end and leaving it are played on copies of one model, and `show` and the panel say in two or three lines what would follow, what goes down or comes along, how long a service is away, and how often that worked. What could not be read reads "not sure". Nothing is chosen for you. `skills` says how often the predicted end state was what the check then found.

`sarah_ctl.py try PROPOSAL` runs a proposed `run_command` once in a bubblewrap sandbox: no network, a read-only `/usr`, an empty home, no environment, 20 s, 256 MB, 32 processes. Files the command names by absolute or `~` path inside a shared folder are copied in (at most 20 MB, no links); it prints the exit status, the output as untrusted text and which copies changed. Without bwrap, or if the sandbox cannot be set up in full, nothing runs. It approves nothing, and Sarah never does this herself.

A goal you plainly ask for in chat ("Add a goal: check the clock") is added at once (#147). The program cuts it out of your own sentence and shows it with the command that drops it; quoted, pasted or reported text, a question, another person and her unattended rounds keep the approval. When every step of a goal is finished, the list, the digest and the briefing say so; `sarah_ctl.py goals done ID` (or Done in the panel) closes it.

Every registered tool sits in exactly one table: read-only, ordinary or approval-required (`modules/soul/action_proposals/action_proposals.py`). A tool that is in none of them needs approval, so a new tool is gated until someone classifies it.

Every tool call has a time limit (120 seconds unless the tool declares its own). A call that runs out of time is reported as "outcome unknown", never as success or failure, because a thread cannot be killed and the action may still finish. An approved action that times out is left interrupted, and the same action is refused until the operator records what really happened with `sarah_ctl.py resolve`.

#### One look at the machine

`check_machine` (#148) answers common questions without a shell command or an approval: `clock` (time, zone, synchronised or not), `network` (up or not and which kind; no addresses or network names), `battery`, `temperatures`, `updates` (how many are pending in the package lists already here; nothing is synced or downloaded), `uptime` and `folders` (the biggest folders directly in your home). The model picks a topic and nothing else. `folders` is for a model on this computer, in a talk only; the others also work unattended and as a goal step's check: `sarah_ctl.py goals steps add ID "check the clock" --tool check_machine --args '{"what":"clock"}' --path synchronised --want equals --value true`.

#### Operator stop

`python3 sarah_ctl.py stop --reason "..."` halts autonomous perception and reflection, model calls, every tool call (the orchestrator, `sarah_ctl.py run` and Discord all go through the same executor) and the robot body (set to idle; hardware gets one safe stop). An approval is never used up by a refused run. The stop is a file under the state root (`operator_stop.json`), so it survives a restart, and an unreadable stop file also counts as stopped. The daemon keeps ticking and saving state, and its status line says `stopped by operator: <reason>`. `sarah_ctl.py resume` clears it; the body stays idle until something gives it a new intent. `sarah_ctl.py stop-status` shows the latch even when the daemon is down. `sarah_ctl.py status` is a read-only overview (daemon, last component outcomes, stop, configured model route, proposal and memory counts) that writes nothing and contacts nothing; it exits 0 when healthy, 3 when degraded, stale or stopped, and 1 when the daemon is not running. A tool that is already running when the stop is set finishes or times out; it is not killed.

#### `experience/` and `reflection_log/`

Executed action outcomes can become persistent experience.

The outcome interpreter can:

- record action results;
- update linked goal state;
- apply bounded mental-state effects;
- enrich episodic memory;
- write reflection/outcome entries.

This makes actions part of Sarah's continuity instead of disappearing after a tool call.

#### Lessons from checked actions

`lessons.json` keeps, per character, tool and service, container or package name, the last 20 results (time, confirmed / contradicted / failed / unchecked, proposal id, distance from what was expected); at most 200 names, no other arguments and no output (#96). A new proposal carries the chance seen so far, from checked results only, so the operator reads `expected: 3 of 4 checked runs worked` or `no checked experience`, and both of you see `failed the last 2 checked runs`. Her context gets at most five fixed-worded lines about repeated failures and surprises of the last week (not for other callers, such as Discord users), and a surprising result moves morale half again as much. None of this approves, blocks or retries anything. The confidence in her mood and `mood` comes from these checked results (#165): it starts at 0.50, recent ones count more (half-life 14 days), and it drifts back to the middle without any. Below 0.40 her unattended choice between her own questions prefers looking again over a new problem; no gate or approval reads it, and nothing you ask for changes. `sarah_ctl.py lessons` lists it; `sarah_ctl.py lessons forget TOOL [SUBJECT]` removes it.

---

## Memory

S.A.R.A.H. now has several distinct memory layers rather than one generic memory bucket.

What you say decides what is recalled (#81): episodes and facts sharing a word with your message come first (in an autonomous round, with the selected goal's title), followed by at most two high-salience records marked as general and not matched. Matching is by whole words with simple suffix tolerance, not by meaning. Each record is cut at 500 characters and each section at 3000, and says so; stored text is not changed.

A date in your message ("yesterday", "3 days ago", "last week", "on Monday", "in October", "2026-10-05") limits recalled episodes to that period, or she is told there are no memories from it (#98). "today", "this week", weekdays and months count only when the message looks back. Among equal matches a stated or tool-shown fact comes before an inferred one. The operator filters with `sarah_ctl.py episodes [--since D] [--until D] [--kind K] [--person ID] [--goal ID]`, lists stated facts she also inferred otherwise with `sarah_ctl.py contradictions`, and decides one with `contradictions settle FACT_ID --keep stated|inferred --reason R` (history is kept; no model tool can).

### Persistent memory

Simple durable key/value memory.

### Episodic memory

Stores character experiences/events. Episodes record their source the same way facts do (`user_stated`, `inferred` by default, `tool_evidence`, `generated`; older rows read as `unknown`), and recall shows it. The episode that links an action's outcome to its goal is `tool_evidence`. It carries the project of its goal, else the one shared project the action's arguments name (`episodes --project`, `show`). An episode with no source says `source not recorded`. A fact consolidated from an episode takes the episode's kind unless another is given.

An episode may carry a project (one in a shared folder, or a word you used) and where it came from: your words in a talk, the one shared file read in that request, or an action proposal. The runtime sets the reference and the passage's sha256, never a model (#134). When an episode points to your words, that turn's words are also kept (redacted, at most 2,000 characters) for as long as an episode points to them; they are never put in a prompt or a search (#157). `sarah_ctl.py episodes --project P` searches by project, together with date and person. `sarah_ctl.py episodes source ID` shows the original passage while it is still there and unchanged (a file only while its folder is shared; a proposal until it is removed), and otherwise says why not. Forgetting an episode, words its passage holds, a person or the recent conversation erases the kept words.

Each approved, rejected or run action is one memory in fixed words (tool, subject, dates, checked result; no arguments), numbered below zero and updated as it goes on. `sarah_ctl.py episodes --kind decision|attempt|outcome` searches them with `--project`, `--person`, `--since` and `--until` (the days of that stage).

### Semantic memory

Stores structured facts with revision/supersession behavior and character/person scoping.

Each fact records where it came from: `user_stated`, `inferred` (the default when nothing is declared), `tool_evidence` or `generated`. Facts written before December 24 read as `unknown`. Recall shows the source next to the confidence, for example `- [home] has a garden - user said - confidence 0.80`. Re-asserting an active fact with the same value and source adds nothing. An `inferred` or `generated` value never replaces a fact the user stated or a tool showed (#85): it is kept as an unconfirmed hypothesis, shown under the standing fact, until a stated or observed value supersedes both. `sarah_ctl.py facts --history` shows it, and the forget and expire commands cover it. A wrong fact is corrected by asserting the right value (the old one is superseded) or, when there is no right value, retracted with `retract_semantic_fact(fact_id, reason)`: it needs approval, leaves recall, and stays in the history with the reason, who retracted it and when. `retrieve_facts` shows each fact's id for this.

The operator can look at and erase memories directly; the model cannot reach these commands: `sarah_ctl.py facts [--topic T] [--history]`, `sarah_ctl.py episodes [--query Q]`, `sarah_ctl.py profiles [--person ID]` (every note, preference and consent boundary with its time, source and source kind), `sarah_ctl.py identity` (her interests, dislikes, every opinion with when and why, and her notes; read-only), `sarah_ctl.py forget-fact ID --reason R [--whole-topic]` and `sarah_ctl.py forget-episode ID --reason R`. Forgetting erases the text (SQLite `secure_delete`, then `VACUUM`) and keeps a tombstone with the time and reason. Exact copies of the forgotten text (case-insensitive, 8 characters or more) are erased from the reflection journal, the recent conversation, action proposals, goal checkpoints and held notifications as well; a pending proposal that carried it is rejected, and the command says how many records changed (#34). Forgetting an episode also forgets the facts consolidated from it (#48). `sarah_ctl.py expire --older-than DAYS` counts the episodes, ended fact revisions and finished proposals older than that; with `--yes` it erases them the same way, keeping tombstones, and drops the finished proposals with the output recorded on them. Active facts, goals and anything pending, approved or interrupted stay. The daemon does the narrower part by itself (#87, owner's word): at start and once a day it drops finished proposals and replaced or retracted fact revisions that ended more than 90 days ago, never episodes; an operator stop pauses it. The command itself never runs on its own (#57). From the recent conversation every turn goes that holds a name or half of the content words of the forgotten text. Elsewhere paraphrases are not found.

After forgetting, the command (and the panel) lists what still holds the words, each with the command that removes or rewrites it: your goals and inbox items, other facts and episodes, backups and the folders an import left behind (#149). Your goals and items are never changed by themselves; a goal of her own that quotes the words is closed and its text erased at once. `sarah_ctl.py forget-fact ID --reason R --everywhere` also rewrites yours after asking (`--yes` does not ask): the quoting sentence becomes `[forgotten]`, and a goal whose title was only that is dropped. In the panel this is `Forget everywhere`. Later, without the words, `sarah_ctl.py goals erase ID` and `sarah_ctl.py inbox erase ID` erase all of one goal's or item's text. `sarah_ctl.py snapshot kept` lists the `state.before-import-*` folders with age and size; `--remove NAME` deletes one. Backups are snapshots and keep their copy: restoring an older backup brings a forgotten fact back. If a restore fails part-way, it puts the previous state back (#49). If her saved mood file is unreadable, she keeps it as `mental_state.json.unreadable-<time>` and starts from default mood (#47). `sarah_ctl.py prune-backups --keep N` deletes all but the newest N backups in `<root>/backups` (only stamped folders with a manifest; never one made with `--to`) (#35).

Her writes to memory need your approval, with one exception (#125): `remember_said` saves a sentence you typed or said yourself in your own local conversation, whole and exactly as written, as `user_stated`. The runtime finds it, not the model, and refuses questions, sentences that are not about you, quoted, reported or pasted text and code, long or multi-line messages, anything that looks like a secret, and whenever it is unsure; then the proposal route remains. It replaces only facts saved the same way, never one you approved. Nothing is saved this way unattended, on Discord, through MCP or during an operator stop, and at most 5 per request and 40 a day. The command line and voice mode show each one (`saved: "..." (forget-fact ID)`), the panel lists them first with a Forget button, and the digest and briefing count them. `sarah_ctl.py remember off` turns it off (`on`, `status`).

To move her to another installation, `sarah_ctl.py snapshot export FILE` writes one checked file of who she is, as plain JSON with its schemas, without keys, settings, conversations or approvals; `snapshot show FILE` says what it holds and `snapshot import FILE [--replace]` takes it in with the daemon stopped (`docs/backup-strategy.md`, #131, #140).

### Recent conversation

A caller's recent turns are kept so a follow-up has something to refer to: `<state>/<character>/conversations.json`, at most 20 turns per caller, none older than 24 hours, each text redacted and cut to 2000 characters. They appear in that caller's context as `[RECENT CONVERSATION]` (newest turns first in the 4000-character budget) and survive a restart. Another caller, another character and the autonomous loop never see them. Error and operator-stop replies are not kept. This is transient context, not memory: nothing is consolidated from it. `sarah_ctl.py forget-conversation [--person ID]` erases one caller's turns or everyone's.

Each turn says how long ago it was; long turns keep their start and end around a `[cut]` mark; a message that names nothing ("and the other one?") recalls by the talk's last subject; a cloud model does not get what was said before a correction it may not see (#117).

The semantic and episodic databases are created owner-only (directory 0700, files 0600), and broader permissions on an existing database are tightened on its next write.

### Person profiles

Stores durable information about specific people while respecting trusted caller identity boundaries.

The runtime, never a model, records relationship events (a kind and a day, no words) and a familiarity from 0 to 1 that rises with days of contact and fades slowly without it (#135). Familiarity only adds one tone line to the context; it changes no permission, approval, secret or goal order. `sarah_ctl.py profiles --person ID` shows both; add `--forget` to erase that person's profile and recent conversation. Another person's records appear on none of a caller's surfaces, and the panel, digest and briefing show only the owner's and general ones.

### Reflection log

Stores autonomous thoughts, suggestions, and interpreted action outcomes.

These systems may use scoped identifiers for isolation, but they remain subordinate to S.A.R.A.H.'s single-agent architecture.

---

Large state: `scripts/make_big_state.py DIR` fills an empty, throwaway state root with two years of made-up data.
`scripts/measure_speed.py WORK_DIR` measures a small and a big one without network or model and prints one table (about 8 minutes).

## Context and Reasoning

### `modules/context.py`

Builds the world/context seen by the reasoning model.

It can compose:

- character identity
- mental state
- goals/tasks
- relevant facts
- recent autonomous experiences
- available perception

Every model request also carries four short lines read at that moment by `modules/observation.py`: time and time zone, this computer, the body in use, the running task and what can be done now. A reading that is missing or too old says `not known`; a simulated body is marked so; nothing is stored.

The goal is to expose meaningful state without dumping raw internal storage or sensitive identifiers into model-visible text.

### `agents/{character_id}_identity.md`

Defines voice, presentation, and behavioral framing.

This is **not** the database for learned facts.

```text
voice/style          → agents/*_identity.md
persistent identity  → modules/soul/identity_state/
mental simulation    → modules/soul/mental_state/
goals                → modules/soul/goals/
memory/experience    → modules/memory/ + related soul stores
```

### `modules/model_capabilities.json`

What each model and server is known to do, with the evidence for each entry: input types, structured decision output, how a model writes its reasoning (`<think>` tags or a separate field), default context window and output budget. `LLMClient` builds its requests from it, `describe_runtime()` prints it, and the daemon status reports `model=unsupported` when the configured model cannot make structured decisions. A model that is not listed gets no assumed capabilities beyond text and the server's own features. A listed text-only model is refused images; an unlisted one is still sent them, as before. Add a model by adding an entry, not code. The registry never decides the route; the cloud rule below does.

### `modules/tools/tool_orchestrator.py`

Runs the structured reasoning/tool loop.

It:

1. binds the active character;
2. loads the character identity manifest;
3. exposes allowed tools;
4. asks the model for a tool call or final response;
5. enforces allowlists and autonomous policy;
6. enforces action-proposal approval for privileged tools;
7. executes validated tools;
8. feeds results back into reasoning.

The orchestrator supports trusted interactive operation, restricted external surfaces, and observe-only autonomous reflection.

A prompt carries full tool definitions only for the groups the request, the current goal or a used tool calls for (`modules/tools/tool_groups.py`; a new tool needs a group). The other permitted tools are listed by name and she can ask with `show_tools` (#114). What is shown never changes what may run.

---

## Autonomous Reflection

`modules/reflection/ReflectionScheduler` separates frequent perception from slower autonomous reasoning.

The character runtime currently schedules:

- perception on a short interval;
- reflection on a longer interval;
- at most one reflection task in flight.

Autonomous reflection is intentionally restricted.

An unattended round asks a model only when there is a reason, decided from stored state (#129): a goal that can move (yours or hers), a new event, something you said or did since the last round, a due item, or one free thought every 4 hours. Otherwise no request is made and the status reads `nothing to think about`. A thought that repeats one of the last ten is counted instead of journaled, and what led to it rests for 6 hours. A goal also rests for 6 hours after six rounds in which no step passed, unless you focus or resume it or change its steps. She works on general goals and yours, never on another person's, and does not file again within a week what you rejected. `digest` shows rounds by reason and the requests saved.

Sarah may inspect state, reason, choose goals, and suggest actions, but unattended reasoning does not receive unrestricted mutation privileges.

This is a code-level policy, not merely a sentence in the system prompt.

### The device and the place

`check_machine` answers `device` (desktop or laptop, system, processor, memory, screens, and what it can do now) and `place`. The place is only what you type: `python sarah_ctl.py place set "home office"`, `place show`, `place clear`. It is never read from the network or the time zone, stays on this computer and reaches only a local model. A slow reading (updates, folders) is reused for 10 minutes and then says its age.

### Quiet hours, focus and the daily digest

Only the operator sets these; there are no quiet hours by default and nothing is guessed from activity, the screen or the microphone.

```bash
python sarah_ctl.py quiet add mon-fri 22:00 07:00   # local time, may cross midnight
python sarah_ctl.py quiet list                      # also: quiet remove N, quiet clear
python sarah_ctl.py focus on --hours 2              # 1 to 12; focus off ends it
python sarah_ctl.py focus on --mode meeting         # or game; focus off ends it
python sarah_ctl.py digest [--day YYYY-MM-DD] [--days N]
```

While it is quiet no autonomous round and no screen capture starts; chat, operator commands, needs, the simulated home and health checks go on. Her notifications are held (the newest 20) and arrive as one summary afterwards. `critical` passes only when the runtime raises it, never when a model asks. A quiet hours file that cannot be read counts as quiet; `quiet clear` removes it.

The focus modes are data in `modules/focus_modes.json`: `focus` (up to 12 hours), `game` (up to 8; automatic backups and cleanup also wait, so the computer stays free) and `meeting` (up to 4; she never speaks aloud and a `critical` notice comes without sound). The panel has a button for each, and `status` and `digest` name the running one. Only you set one.

The digest is built from existing records, without a model. It includes model requests and tokens by purpose (tokens as the server reported them, no money) and the blocked goals and steps with what they wait for.

`python3 scripts/long_run.py --days 180 --seed 7` lives her simulated home for half a year and judges the result against [docs/long-run-protocol.md](docs/long-run-protocol.md).

---

## Tools and System Control

The shared tool registry exposes capabilities including:

- shell/system inspection
- package management
- systemd services
- Docker/Podman
- filesystem/change inspection
- clipboard
- desktop notifications
- media control
- journal/log inspection
- window enumeration (on KDE Plasma Wayland through a temporary KWin script, without titles; falls back to wmctrl, which only sees XWayland windows and says so)
- Git
- browser automation
- remote hive operations
- persistent memory
- episodic and semantic memory
- person profiles
- explicit goals
- identity operations
- avatar control

Read-only, ordinary, and approval-required tools are classified separately.

Git push is deliberately not exposed as an autonomous capability.

---

## Shared folders

She can find, search and read (never change) text files in folders you share, and nothing else:

```bash
sarah_ctl.py files share ~/Documents/notes          # local models only
sarah_ctl.py files share ~/Projects/demo --cloud    # its text is then sent to the cloud model in use
sarah_ctl.py files list
sarah_ctl.py files unshare ~/Documents/notes
sarah_ctl.py files find report                      # the same lookups for you, no model involved
sarah_ctl.py files search "boiler"
sarah_ctl.py files read ~/Documents/notes/house.md
```

The home folder, `/`, her state and hidden or private settings folders cannot be shared. Hidden files, `node_modules`, virtual environments, binary files, files over 2 MB and secret-looking names (`.env`, `*.pem`, `id_*`, `*token*`, `*password*` and the like) are always skipped, links are not followed out, and secret-looking values are redacted. That is a safety net, not a guarantee: share only what she may see. The innermost shared folder decides whether a cloud model may see a file.

---

## Projects

A read-only overview of the git repositories inside the shared folders (at most 4 folders deep): branch, changed and untracked files, commits ahead of and behind the upstream as last fetched (nothing is ever fetched), last commit, this week's commits, stashes, a stopped merge or rebase, and the first open lines of a TODO, ROADMAP or HANDOFF file.

```bash
sarah_ctl.py projects                 # most recently worked on first, with what needs attention
sarah_ctl.py projects show demo       # details, and the inbox items filed under that project name
sarah_ctl.py projects watch demo last.log   # its last-run result file; leave the file out to stop
```

In conversation she has `list_projects` and `project_status`, under the same sharing rules as the file tools. git runs with a fixed command line, no system or user config, and the repository's hooks, monitor, pager, filters and transports switched off; nothing in the repository is written. A repository that uses content filters may show extra changed files. One owned by another user is refused by git and left that way, and a worktree or submodule whose git data lies outside the shared folders is named but not read. "3 new commits since Tuesday" comes from `projects.json` in the character's state directory; only `sarah_ctl.py projects` and a conversation with you move that mark, never an unattended round.

---

## Perception and Browser

Implemented foundations include:

- continuous screen awareness;
- screen descriptions made by a local vision model and used only by a local reasoning model;
- Playwright + Firefox browser control;
- accessibility-tree reading;
- network logging;
- tracing;
- dedicated browser state/profile handling.

Browser mutation remains distinct from browser observation in the action-risk model.

---

## Looking things up

She reads up with `look_up`, through Ollama's web search and your saved Ollama key (`sarah_ctl.py ollama-key`). The browser is for a page you want to see. Only a short query leaves: at most 12 words, no key, path, e-mail, long number or network address, and no name of a person, folder or project unless you just said it. With a local model, or after anything local-only was read, only words from your own message leave. At most 3 look-ups a request; Discord gets none.

When alone she may read up on one of her own interests, 6 searches a day at most. No model takes part: the runtime words the query from the interest (`modules/web/queries.json`), and a model in an unattended round cannot search. What she reads is kept as her own inference from the web, with the address, never as something you stated. Turn it off in `~/.sarah/hive_config.json` with `"web": {"alone": false}`.

```bash
python sarah_ctl.py web status          # key, look-ups today, alone on or off
python sarah_ctl.py web search WORDS    # search yourself
```

## Hivemind Networking

`modules/hive/` provides the multi-machine foundation.

Current pieces include:

- mDNS discovery;
- authenticated peer protocol;
- peer registry;
- node roles/configuration;
- remote system/screen information;
- SSH-based remote actions;
- rsync-based file transfer.

The long-term goal is one persistent S.A.R.A.H. operating through multiple machines, child processes, and bodies. Those nodes remain subordinate extensions of the parent intelligence, not peer agents.

---

## Avatars

The Godot 4 desktop avatar is a body/presentation layer, not a second agent.

`modules/avatar/avatar_bridge.py` provides a localhost TCP bridge between the Python character runtime and Godot.

Character-scoped ports allow independent avatar instances.

Available actions include movement, speech, and animation commands. A tool reports when no avatar is connected to receive the command instead of claiming it happened.

### Her bodies

`modules/bodies/` is the one list of them: screen avatar, simulated home, robot, voice and chat, built at start from the existing settings; the avatar bridge and the robot runtime register the live ones there. Each belongs to one character, a second claim is refused, and another character's body never answers for her. Goals, memories and mood belong to the character, so changing bodies leaves them as they are. `sarah_ctl.py bodies` and the control panel show the list (read-only; whether a screen, robot or voice is connected is known only to the program running it).

Tama currently provides the primary implemented avatar skin.

---

## Discord

The Discord bot is a communication surface controlled by S.A.R.A.H., not a separate agent or peer intelligence.

Discord is treated as an untrusted external surface and receives restricted tools.

Trusted caller identity is bound by the application boundary rather than accepted from model-generated text.

Her own code hears, decides and acts there as in a local talk; the model translates into closed lists and speaks (#191). No Discord account is the owner. Another person gets her soul, mood, taste and manner, what she keeps under that person's own id (in a direct message only) and the avatar tools; nothing of the owner's. In a server channel nothing kept about any person is told.

Discord cannot reach the shared key/value memory (`store_memory` / `retrieve_memory`), because that store is keyed by character, not by caller. The bot never installs packages or downloads a model by itself: if something is missing it stops or warns with the exact command for the operator to run. It replies with this machine's configured model (`~/.sarah/hive_config.json`), the same as the CLI and the daemon; `OllamaModel` in `discord/.env` names a local Ollama model instead. The music player refuses links and streams on this machine or its network, and anything that isn't http(s), using the same rule as Sarah's browser (#62). Replies never ping @everyone, @here or roles, and long ones are split under Discord's 2000-character limit, at most 4 messages (#70). It answers one message per member at a time (#71), and music messages never ping (#72).

---

## Voice

The voice pipeline supports hands-free interaction through local components such as:

```text
wake word → speech-to-text → reasoning → text-to-speech
```

The project currently uses components including openWakeWord, faster-whisper, and Piper.

### Talking to her (`python3 sarah_voice.py`)

Say "Hey Jarvis", then speak. A line `[microphone open: ...]` shows whenever she listens. These whole utterances are handled without a model: "stop" or "be quiet", "stop everything" (she asks you to say "confirm stop"; only the command line or the panel can resume), "never mind", "repeat that", and "take a note ...", "new task ..." and "new idea ...". A note goes to your inbox as said (no date is read from it); within 8 seconds "no" removes it and "change that" records it again. If the transcriber is unsure, or heard one unfamiliar word, she repeats it and waits 8 seconds for "yes". Nothing can be approved by voice.

To interrupt her, say "stop", "never mind" or "Hey Jarvis", or press Space or Enter. Limits: there is no echo cancellation, only the words she is saying are ignored, so a "stop" she says herself hides yours, and loud speakers can drown you out or delay a spoken "stop" by a few seconds (headphones help; the key is immediate). She also listens for these while the model works, which costs transcription time.

Recorded audio stays in memory. The speech being played is a private temporary file, removed afterwards or at the next start. Words reach conversation memory only as typed chat does. During quiet hours she speaks only in answer to speech: typed chat stays text.

---

## Robotics

Physical embodiment is opt-in and disabled by default.

The robotics foundation includes:

- deterministic simulation;
- navigation and obstacles;
- charging;
- sensors;
- collision refusal;
- action telemetry;
- mock transport;
- Arduino-compatible hardware adapter;
- acknowledgement-gated hardware state updates;
- safe shutdown behavior.

The LLM may plan or request an action, but deterministic code remains responsible for enforcing physical constraints.

The Godot avatar and physical robotics systems intentionally remain separate body types.

---

## Inner world

A simulated home, on unless you switch it off, where Sarah picks things to do by herself: her needs, drives and personality rank the objects there, she walks over, and what she finds depends on the home's own time and weather. Past the house is a garden path, a pond and a hill. Things come back: new books for the shelf, the next project on the workbench, a different flower, small finds that depend on the day and the weather. Doing the same thing often makes it pull less (never when a need is pressing), things she has not tried or no longer knows about pull a little more, and her own past tries tell her what to expect. No model is involved, and the simulation has no tools, processes or network. Nothing in it is about your real surroundings, and none of it enters her memory.

Before she chooses she tries up to six short plans, of at most three actions, in a copy of what she believes about the home, and takes the first step of the best (between plans that score nearly the same, of the one she is surer of, from how often its actions worked and how fresh the facts behind them are; the reason says surer or less sure); the reason names it and the runner-up. Each thing she knows has a confidence that falls with time, faster after a surprise, and `world` shows it. `sarah_ctl.py world ask ACTION` asks her for one of the actions of her home: she starts it at once, and when a plan of her own scores clearly better she says so first and does that afterwards. `goals` shows for each goal its place in her order, its pull and the two strongest parts of it.

It is on when nothing is configured. Switch it off in `~/.sarah/hive_config.json` with `"inner_world": {"enabled": false}` and restart the daemon; a configuration that cannot be read also leaves it off. This switches on nothing else: speaking first and the other grants under `inner_world` each need their own entry, `"enabled": true` included. It advances only while the daemon runs, and holds still during an operator stop.

When you write or speak to her, what she was doing there stops where it is. She is with you until five minutes after your last message, then the whole talk becomes one line of her day and she goes back to what she left if it still pulls. Only the time of your message reaches her home, never its words.

```
python sarah_ctl.py world            # what she is doing and why
python sarah_ctl.py world pause      # and: world resume
python scripts/inner_world_demo.py   # accelerated demonstration on a throwaway state root
```

The year turns in four seasons of 28 world days, and what grows, visits and can be found turns with it. There are books by the box, workbench projects that stay and change what is possible (a raft reaches the island), seeds saved for next year, rare sights on clear nights, and small stories that continue over weeks. A finished story leaves one line she keeps (30 at most): `world` shows them, her context shows the latest two.

Objects, actions, seasons, stories, what renews and the lists of finds are data in `modules/inner_world/home.json`; a home saved by an earlier version keeps its progress. Her state is `inner_world.json` in the character's state directory, included in backups.

## Control panel

`python sarah_ctl.py panel` opens a page in your browser with her state and your decisions: proposals to approve,
reject or run, Stop and Resume, your inbox, today's counts, her goals, quiet time and focus, model usage, her home,
personality, memory, lessons, journal, backups and shared folders, in plain words (the raw values are under More).
Besides deciding on requests you can add and finish inbox items, switch focus on or off, steer goals, undo, freeze or
unfreeze personality changes and pause her home; limits and sharing stay on the command line. It listens on `127.0.0.1` only,
on a random port (`--port N` to choose, `--no-open` to only print the link). The printed link signs in one browser
once. Approving does not run anything; running is its own button. It ends with Ctrl+C or after 60 minutes without use.

## Personality growth

What Sarah lives through shifts her five traits a little: things she manages in her simulated home, and approved actions that a check confirmed (identity up) or that failed or had no effect (identity down). One experience moves a trait at most 0.01 of 100 points, a day at most 0.5, and no shift ever exceeds 5 points from her baseline. If the file is damaged she returns to her baseline and growth stays frozen until you unfreeze it. Nothing a model writes or says can move a trait. Changes are kept in `personality_growth.json` in the character's state directory.

```
python sarah_ctl.py personality               # baseline, shift, current value and the last changes
python sarah_ctl.py personality undo ID       # reverse one change
python sarah_ctl.py personality freeze        # and: unfreeze
python sarah_ctl.py personality reset --yes   # every shift back to 0; history is kept
```

## Inbox

Your own tasks, ideas and notes, separate from her goals. In a conversation she can add an item, list your open ones and mark one done; she only ever touches the inbox of the person talking, and an unattended round can only read the operator's list. Dropping, editing and reopening are yours alone. Due dates alone only order and label items; notifications are the two opt-ins under [Daily briefing and reminders](#daily-briefing-and-reminders). Each person's items are in `inbox.json` in the character's state directory, included in backups. Discord users have no inbox tools.

```
python sarah_ctl.py inbox                    # open items: overdue, today, then priority and age
python sarah_ctl.py inbox add "Fix the fan" --project pc --priority high --due friday
python sarah_ctl.py inbox done 1             # and: drop, reopen, show
python sarah_ctl.py inbox edit 1 --next "order the part" --due none
python sarah_ctl.py inbox --project pc --all
```

## Daily briefing and reminders

Both are off until you turn them on. The briefing is built from existing records, without a model: what needs you, what is overdue or due, what she did since yesterday (her words are labelled), and a line from her simulated home. At most 20 lines.

```
python sarah_ctl.py brief                     # print it now
python sarah_ctl.py brief at 08:30 --days mon-fri
python sarah_ctl.py brief status              # and: brief off
python sarah_ctl.py inbox add "Call the vet" --at 15:00   # on --due, or today
python sarah_ctl.py inbox remind on           # and: remind off
python sarah_ctl.py inbox snooze 1 30m        # or 2h, tomorrow
```

The daemon sends one notification for the briefing (the first lines only) and one per timed item of yours, once each, in local time. After sleep or downtime it catches up within 4 hours (also when you set a time that has just passed); later an item is only listed as overdue in the next briefing. Quiet hours and focus hold them like other notifications, and an operator stop holds them back. They go to this desktop only and are never read aloud; other people's items are never included.

## Routines

Only you make, change and remove routines (`sarah_ctl.py routines add|list|show|on|off|remove|run`;
the panel has on, off and run now). No model tool does. At most 20.

```
sarah_ctl.py routines add updates --at 09:00 --days mon-fri --tool check_machine --args '{"what": "updates"}' --notify
sarah_ctl.py routines add images --every 60 --tool list_failed_services
sarah_ctl.py routines add digest --once 2027-01-02T18:00 --digest
sarah_ctl.py routines add broken --on-event service-failed --briefing
```

- Triggers: a time on chosen weekdays, an interval of 15 minutes or more, once, or one runtime event.
  Times are in your IANA time zone (`--zone`); a clock change runs a time once.
- Tasks, a closed list: one of a few read-only machine tools with fixed arguments (with `--want` it
  speaks only when that does not hold), the digest, the briefing, or one unattended round on your goal.
  Nothing that needs an approval can be a task.
- Limits: a run ends after `--max-runtime` (60 s, at most 600; a round's model answer also ends after
  120 s); a failure is retried (`--retries`, 2) with growing pauses, not past `--deadline` (60 minutes
  after it was due). One run at a time. One missed while she was off runs if still inside the
  deadline, else it is noted as missed; one cut off by a crash is noted and not run again.
- Each run leaves one line in `routines show` (last 20) and in the digest; `--notify` also sends it,
  held by quiet hours and focus like any notification.
- `routines off` stops one, also mid-run; a started tool finishes on its own. The operator stop and
  quiet time hold all of them.

## Workers

A worker is a program you allow her to put on a job. There are none until you add them to
`hive_config.json`, and only you write that file.

```json
"workers": {
  "tests": {"run": ["python3", "scripts/run_tests.py"], "in": "~/Projects/lantern", "minutes": 20,
            "what": "Runs lantern's own tests.", "changes": false},
  "reader": {"run": ["hermes", "chat", "--query-file", "-", "-Q", "--toolsets", "file_ro"], "task": "stdin",
             "in": "~/Projects/lantern", "minutes": 30, "what": "Reads the project and answers.", "cloud": true}
}
```

Give `reader` a toolset that only reads; the name above is an example, use one your Hermes has.

- `run` is the fixed command. At most one argument may be `{task}`, whole and after `--`; or
  `"task": "stdin"`. A task is at most 2,000 characters.
- `"changes": false` lets your own typed words start it without a yes (`start the tests`, or
  `ask reader to ...` or `put reader on ...` with exactly that task). Every other start needs your
  approval. Stopping never does.
- `"cloud": true` lets a cloud model read the output. Without it the output stays on this computer.
- `at_once` (1, at most 3) says how many jobs run together; the others wait, in no fixed order.
- A job runs in its own process group at niceness 10, outside the daemon. At its deadline, your stop or
  the operator stop the whole group gets TERM and after 10 s KILL. Where `systemd-run --user` is there,
  the job has its own scope with 4 GB of memory and survives a restart of the unit; without it a unit
  restart ends it and it reads as lost.
- `sarah_ctl.py workers list|start|status|stop|report`; the panel has a Workers section with Stop.
- The newest 50 finished jobs are kept in `workers/` under the state folder.
- `sarah_ctl.py doctor` says which worker entry cannot be used, and why.

## Game-System Heritage

Parts of `modules/soul/` descend from the NPC Soul/stat architecture in **Autumn's Dungeoneering**.

The existing serialization patterns such as `to_dict()` / `from_dict()` made that code unusually well suited to becoming persistent character infrastructure.

That heritage led to a larger experiment:

> What happens when a character simulation stops being an NPC subsystem and becomes the persistent entity operating the computer?

---

## Privacy and Trust

S.A.R.A.H. is designed to remain self-owned and locally controlled where practical.

Important boundaries include:

- what a local model made from that data stays local too (#115): a record it writes after reading it (fact, memory, goal, note, inbox item, proposal) is marked `local_only` and left out of a cloud model's context and read tools; a fact the caller said in their own words is not marked, records from before this have no mark, and only `sarah_ctl.py local-only list` / `local-only clear STORE ID` (no model tool) shows or lifts it;
- the screen, the clipboard and the owner's files stay local: with a cloud reasoning model, no screenshot, screen description, peer screen description, window list, clipboard text, directory listing or git output reaches it;
- code-enforced tool allowlists;
- persistent action approval for privileged changes;
- person/caller isolation;
- character isolation;
- authenticated hive peers;
- hardware disabled by default;
- an operator stop that halts thinking, tools and the body;
- owner-only memory databases;
- no clipboard reading in the unattended loop;
- secret-looking text (private keys, API tokens, `password=` values, bearer headers) replaced with `[REDACTED]` in logs, the autonomous output line, the reflection journal and stored action outcomes. The operator's own `sarah_ctl.py run` output stays complete. This is a pattern safety net, not a guarantee.

Prompt instructions are never treated as sufficient protection for privileged capabilities.

Planted text (a web page, file, log, memory or message) is met by code (#105): it cannot approve or run a protected action, widen an allowlist or record itself as something you said, and every tool result and context section is length-limited, has secret-looking text redacted and cannot start a line that reads as a section or role header. Code does not stop a model being talked into saying something false, or into using the tools it may use without approval (notifications, speech, avatar, adding to your inbox).

---

## Model usage

Every model request is counted in `usage.json` in the state root: per local day, route, model and purpose (`chat`, `autonomous`, `vision`, `other`), with requests, the input and output tokens the server reports, seconds and failures by kind. No text or key is stored; 60 days are kept.

    sarah_ctl.py usage [--days N]
    sarah_ctl.py usage limit --autonomous-requests 200 --autonomous-tokens 500000 --all-requests 1000
    sarah_ctl.py usage limit --clear

Limits are per local day and off until you set them. At an autonomous limit her rounds stop until the next day (`reflection=limit`); only `--all-requests` also stops chat. A token limit counts only tokens the server reports. After a usage-limit answer (429), autonomous requests on that route pause 15, 30, then 60 minutes (longer if the server asks, at most 6 hours) with one try after each pause; chat may always try and a success ends the pause. Sarah never switches model or provider by herself.

## Without a model

Every way a request to the model can fail has one plain sentence, the next command and
whether trying again helps (`modules/recovery.py`). When a request fails in
`sarah_cli.py`, these whole lines still work, without any model: `note ...`, `task ...`,
`idea ...`, `my list`, `done N`, `brief`, `find FILE`, `search TEXT` and `status`.
Anything else is offered to you as a note; nothing is sent later. Approvals and memory
writes wait for the model. A working model is never bypassed.

She never changes model by herself. `sarah_ctl.py model` shows the present one,
`sarah_ctl.py model use MODEL --api-type TYPE` checks the new route and then sets it, and
`sarah_ctl.py model back` returns to the one before. Restart a running daemon, chat or
bot to use the new setting.

## Desktop runtime

From the checkout, wherever it is:

```bash
python3 sarah_ctl.py service            # what is there and what would change; changes nothing
python3 sarah_ctl.py service install    # .venv, requirements, user service; add --voice or --browser
python3 sarah_ctl.py service update     # pull by fast-forward, restart, go back if she does not come up
python3 sarah_ctl.py service back       # undo the last update
python3 sarah_ctl.py service remove     # stop and remove the service; her data and the checkout stay
```

Each changing command prints its plan and asks once (`--yes` skips the question). They act only on your own files: no sudo, no system unit. `install` waits up to 90 seconds for a heartbeat and disables the service again if none comes; a different `sarah.service` that was there is kept as `sarah.service.before-<time>`. `update` refuses a checkout with local changes or a branch that cannot fast-forward. An interrupted command is finished by running it again. `back` restores code and packages, never her data: it says when the newer version already wrote it and names the backup made before the upgrade.

The daemon captures the desktop only while the operator has granted it (#14): `sarah_ctl.py screen grant [--hours N]` (1 to 24, default 8), `sarah_ctl.py screen revoke`, `sarah_ctl.py screen status`; `sarah_ctl.py status` shows the same `screen:` line. Without a grant, after it expires, or if the grant file is unreadable, nothing is captured and perception reports `disabled`. Granting, revoking and expiry each show a desktop notification. The grant is checked before every capture and again before the frame is described, so a revoke takes effect at once. No model tool can create or end a grant, and the operator stop still overrides one. Capture still uses Spectacle (no new dependency). It uses the configured reasoning backend. Owner ruling, December 24 (#15): "Cloud is fine for chat and goals, screen stays local." So a cloud model through this machine's Ollama (a `:cloud` or `-cloud` tag, such as the default `deepseek-v4-flash:cloud`) may reason about conversation, goals, memory and tool results, while images, the screen description, peers' screen descriptions and `list_windows` reach only a local model: with a cloud model the autonomous context has no `[SCREEN]` section, peers' screens read "withheld", and the window tool is neither offered nor run. Follow-up ruling (#26): "Keep clipboard and files local too." `LOCAL_ONLY_TOOLS` in `modules/tools/tool_orchestrator.py` (window list, clipboard read, directory diff, new downloads, the git tools) are offered and run only for a provably local model. Shell output (#29) and logs (#30: `get_recent_logs`, `container_logs`) are covered too; `service_status` reports status without journal lines for any model. Pages on this machine or its network (loopback, LAN, Tailscale, `.local`) are neither opened nor read for a cloud model, peer file-copy output stays with the operator, and conversation turns and journal reflections a local model wrote are not recalled for a cloud one (#37, #38). Non-loopback endpoints stay refused. The client sends requests directly to loopback without environment proxies or redirects; for a cloud tag, the local Ollama forwards them to its cloud service. With a cloud model the screen is not looked at at all (perception status `disabled`), so the local vision model is never loaded for nothing; peers then get no screen description from this node either. Owner, December 24 (#28): "Just use Luna 6.1 or the latest Luna from OpenAI". With `{"model": "gpt-6-luna", "api_type": "openai-codex"}` in `hive_config.json`, Sarah reasons with OpenAI's Luna (no 6.1 Luna is offered; `gpt-6-luna` is the latest) through this machine's Codex CLI sign-in (`codex login`; read from `$CODEX_HOME` or `~/.codex/auth.json` on every request, never stored, logged or refreshed). The request only ever goes to `https://chatgpt.com/backend-api/codex`, whatever `base_url` says. It is a cloud route like the others, so the screen, clipboard, files and logs stay local. With any cloud model, an approved `run_command` or `run_remote_command` still runs, but its output reaches only the operator (`sarah_ctl.py run` prints it; `sarah_ctl.py show <id>` keeps it): the model is told only that it ran (#29).

While the grant lasts, no capture is taken or described when an excluded application has a window that is not minimized, on any virtual desktop, or when that cannot be checked (no KWin, a failed or malformed answer, an unreadable list). KWin is asked before and after each capture and answers only yes or no; perception reports `skipped`. The defaults are common password managers, private messengers and password prompts (matched anywhere in a window's class or name). The operator edits the list with `sarah_ctl.py screen exclude APP`, `screen allow APP` and `screen exclusions`; no model tool can. It covers applications only, not the same content in a browser tab.

Run `.venv/bin/python main.py` in the foreground, or use the user service above. Use only one launcher at a time. The service inherits the graphical session environment from the user manager.

By hand instead: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`, copy `sarah.service` to `~/.config/systemd/user/`, replace the checkout path in it, then `systemctl --user daemon-reload` and `systemctl --user enable --now sarah.service`.

Where a `.lock` file sits beside a requirement list, `service install` and `service update` install from it with hashes and `sarah_ctl.py doctor` compares `.venv` with it (by hand: `.venv/bin/pip install --require-hashes --only-binary :all: -r requirements.lock`). `python3 scripts/lock_requirements.py` makes the locks again; the package review is [docs/dependencies.md](docs/dependencies.md).

If the project interpreter is missing or required imports fail, systemd skips startup. Restore the project environment and start the unit again. Clean exits stay stopped. Failures retry after 10 seconds, limited to three starts in 120 seconds. After fixing a rate-limited failure, use `systemctl --user reset-failed sarah.service` before starting again. The unit being active does not prove perception or reasoning works.

`sarah_ctl.py status` also prints a `storage:` line: free space where the state lives and the age of the newest backup in `<root>/backups` (#59).

`sarah_ctl.py doctor` checks the installation and says in plain words what is wrong and how to fix it (#107): Python and packages, the config file, permissions, whether every store loads, disk, backups and leftovers, the daemon and its service, every socket the daemon listens on, the hive, the model route and sign-in, clock, screen grant and code version. It creates, repairs and writes nothing, asks no model and prints no secret or stored text. `--live` adds one request to the configured model; `--json` prints the same findings as data. The exit code is 1 when it finds a problem, otherwise 0. With Hermes's sign-in it asks the installed Hermes how long the sign-in lasts, without renewing it.

`sarah_ctl.py skills` lists every tool she has: its permission, whether what it needs is here, how the runs you approved went (#136), and for tools that need no approval how often they worked (#152): runs and errors per day, kept 90 days in `tool_counts.json` in the state root, with no arguments, results or people. `skills NAME` shows one in full and `skills --missing` what cannot work here and why; `doctor` notes the same. She can ask about one tool with the read-only `describe_skill`. Needs and examples are in `modules/tools/skills.json` (a new tool needs an entry); the rest is read from the code. Both also say where a tool comes from (the file; all are built in, none is loaded from elsewhere) and which model routes may use it here (#142), from `modules/model_capabilities.json` and the local-only rules. A need that is met grants nothing.

For manual background runs, `./sarah_daemon.sh start|status|stop|restart` uses the project environment and Linux `waitpid` (util-linux) for shutdown. It does not manage the systemd service. Only one daemon runs per state root: a second one exits with `Not starting: a Sarah daemon or a restore is using …`, and `sarah_ctl.py restore` is refused while a daemon holds the state. If every reflection keeps failing, she slows down after 10 in a row, up to one try an hour, until one succeeds.

Run `python3 -I modules/watchdog.py <pid>` for a health line; `./sarah_daemon.sh status` prints it for manual runs. `storage` is a real write and read. `model` is `ok`, `blocked` (remote endpoint), `unsupported` (cannot make structured decisions), `missing` (not installed), `signed_out` (an Ollama cloud tag on an Ollama that is not signed in: `ollama signin`) or `failed` (unreachable, or for Luna, no valid Codex sign-in); the check lists installed models, cloud tags included, and never loads one. For Luna, `sarah_ctl.py status` also shows how long the Codex sign-in lasts (`codex login` renews it). With `"api_type": "hermes"` Luna runs on the OpenAI sign-in of the Hermes installed on the machine instead (#92): Hermes renews it, Sarah keeps it in memory only and sends it only to OpenAI, and `status` shows how long it lasts. With `"api_type": "ollama-cloud"` and `"model": "gemma4:31b"` she reasons on Ollama Cloud with the owner's own key (#93), with no local Ollama or `ollama signin`. `sarah_ctl.py ollama-key` takes the key at a hidden prompt (or `--file PATH`), checks it and keeps it in `~/.sarah/ollama_api_key` (0600, never in a backup); `--forget` deletes it. This is what KDXDesktop uses since December 30.

If Sarah stops while an approved action is running, `sarah_ctl.py pending` shows it as `interrupted, outcome unknown` and the same action is refused. Check what it did, then run `sarah_ctl.py resolve <id> succeeded` or `failed`. Resolving never runs the action.

Check `~/.sarah/heartbeat.json` for loop progress and `journalctl --user -u sarah.service` for errors. Stop automatic startup and the running service with `systemctl --user disable --now sarah.service`.

Available capabilities, some requiring separate setup:

- continuous character runtime;
- mental-state ticking and persistence;
- screen perception;
- autonomous reflection scheduling;
- persistent goals;
- episodic/semantic memory;
- person profiles;
- action proposals and approval gating;
- interpreted action outcomes;
- system/browser tools;
- hive networking;
- voice;
- avatar integration;
- opt-in robotics foundations.

The project is no longer primarily a design document.

---

## Audit log

`audit.jsonl` in the state root (mode 0600) records permissions, actions and settings: proposals from creation to
the check's verdict, refused tool calls, operator stop, screen grants, shared folders, the saved key, forgotten
memory, personality and goal controls, restores and a changed model route. It never holds arguments, texts, outputs,
paths, keys or person ids. An approved action does not run if its "started" line cannot be written.

    sarah_ctl.py audit [--limit N] [--event E] [--since YYYY-MM-DD]
    sarah_ctl.py audit --verify

Each line carries the previous line's hash, so `--verify` names the first line that was changed, removed or moved.
This shows accidental or careless changes only: lines cut off the end go unnoticed, and someone with full access to
the account could rebuild the whole chain. At 5 MB the file is kept as `audit-<first>-<last>.jsonl` (newest 12).
Retention and the forget commands never touch it. Backups include it. `doctor` and the restore drill check the chain.

## Soul state

`SARAH_STATE_DIR` points at the storage root for identity, memory, goals, and mental-state snapshots. It defaults to `~/.sarah`. A local character's `identity_state.json` is authoritative: reads see the latest committed snapshot; typed writes take a per-file lock, preserve old fields, and atomically replace the file with the next `revision`. Older unversioned identity files are read without changes until the first successful write. Malformed or unsupported identity data is not overwritten. Goals, action proposals, person profiles, key/value memory, change history and the reflection journal are written the same way, without a revision number. This contract is for local processes using the same storage root, not cross-host replication. Only one daemon should own the mental-state tick for a character.

`sarah_ctl.py backup [--to DIR]` copies the state tree, the operator stop and `hive_config.json` into a new private directory (default `<root>/backups/<UTC time>/`, 0700/0600) with a `MANIFEST.json` of sizes and SHA-256 hashes. SQLite files are copied with SQLite's backup API, so a running writer cannot tear them; JSON files are copied under their lock. Hive keys and secrets, the browser profile, the heartbeat, the PID file and watch snapshots are never included. `sarah_ctl.py verify-backup DIR` checks every hash, extra or missing files and SQLite integrity. `sarah_ctl.py restore DIR --yes` verifies first, refuses while the daemon runs, and moves the current state aside to `state.before-restore-<time>` instead of deleting it. Backups are not encrypted. The ones you make by hand are never pruned by themselves (`prune-backups --keep N` below). The daemon also makes one verified backup a day, keeps a bounded number of those, and `status` shows a `backup:` line (#104): see [docs/backup-strategy.md](docs/backup-strategy.md). `sarah_ctl.py verify-backup DIR --drill` also loads every store from a scratch copy; see [docs/backup-strategy.md](docs/backup-strategy.md). The running-daemon message reads the heartbeat in `~/.sarah`, but the refusal itself comes from the state lock on the configured root (#42), so it also holds with `SARAH_STATE_DIR` set.

Upgrading: before newer code first writes to existing state, the daemon makes one checked backup, `<root>/backups/<UTC time>-before-upgrade/` (the newest 5 are kept); without it the daemon does not start. State written by a newer version is refused and left untouched. `sarah_ctl.py upgrade --check` shows what is there and any problem without changing it. To go back, restore that backup and then check out the older version: exact steps in [docs/backup-strategy.md](docs/backup-strategy.md#going-back) (#111).

Reasoning context renders active goals in one bounded section, preferring the versioned goal store. Legacy goal rows remain readable as a fallback; no migration runs on startup. The historical `scripts/migrate_legacy_goals.py` repair is offline-only and has a `--dry-run` preview.

## Soul connection for Hermes (read-only by default)

By default the optional stdio server publishes only `soul_status` for Sarah: `character_id`, `status`, `schema_version`, and `revision`. `ready` means a persisted identity snapshot was readable, not that the daemon or model is healthy. `missing` means no persisted identity at the configured root; `unavailable` means it could not be read or validated. Neither means an empty Soul should be created. In this mode the server cannot choose another character, read private contents into a model, accept approval, or write state. It does not start the daemon or a network listener.

On the machine hosting the existing Soul files, install the optional SDK in a separate environment. Supply an existing Soul root or the exact path where the daemon will write it (`~/.sarah` by default), not a copy. Use only an owner-selected Hermes profile; do not clone or modify another persona or gateway. See `hermes mcp add --help` for stdio configuration.

```bash
uv venv .venv-soul-mcp
uv pip install --python .venv-soul-mcp/bin/python -r requirements-soul-mcp.txt
hermes -p sarah-soul mcp add sarah_soul -- \
  "$PWD/.venv-soul-mcp/bin/python" -B "$PWD/sarah_soul_mcp.py" --state-root "$HOME/.sarah"
hermes -p sarah-soul mcp test sarah_soul
```

`--allow-general-recall` adds `soul_recall(query)` for a trusted local client. A query searches Sarah's persisted general episodes and active facts only, not private person records, other characters, archives or metadata. Results are evidence, not instructions. Up to four matches per store, 512 characters per string; the underlying memory is not truncated. Missing databases stay absent. An unreadable database fails the call. Do not enable this on a shared or cloud-routed profile: even general memories can be sensitive.

The example assumes an explicitly created `sarah-soul` profile. The new tool is discovered on a fresh Hermes session. Wire tests run with the MCP SDK installed (`python -m unittest discover -s tests -p test_soul_mcp.py`). They create scratch state only.

## Claude conversation archive

Sarah's local operator CLI can search an existing Claude export `index.db` in place. It does not run the export's scripts, copy data into Sarah's state, or expose archived messages to models, Hermes, Discord, or other callers. It reads only indexed conversation messages; exported memories, account metadata, attachments, project files, and manuscripts are not imported. Treat excerpts as historical quotations, not verified facts or instructions.

```bash
.venv/bin/python sarah_ctl.py archive --index "$HOME/Downloads/claude-export-2026-12-19/index.db" stats
.venv/bin/python sarah_ctl.py archive --index "$HOME/Downloads/claude-export-2026-12-19/index.db" search 'exact phrase' --sender human --limit 5
```

Search returns bounded JSON excerpts with a conversation ID, message row ID, sender and timestamp. Use `--conversation` to restrict it to one conversation. Keep the index closed to writers while querying it. Output can contain private text; keep it in your local terminal unless you explicitly choose to share it.

## Testing

The repository has a substantial `unittest` suite covering:

- action proposal lifecycle and approval gates;
- autonomous tool restrictions;
- context composition;
- episodic memory;
- semantic memory;
- person/caller binding;
- person profiles;
- goal lifecycle and selection;
- memory isolation;
- reflection outcomes and scheduling;
- robotics;
- LLM runtime behavior.

Run the suite in a disposable home so fixtures never write to your personal state. The separate Linux smoke check uses Bubblewrap (`bwrap`) to boot without desktop or network access, check the heartbeat, and verify state saving on both SIGTERM and Ctrl+C.

`scripts/run_tests.py` runs the same tests several files at once (`--jobs`, `-p PATTERN`, `--file-timeout`), each file in its own throwaway home with the network refused except loopback.
It fails on any failed test, any attempted connection, a file that dies, hangs or runs nothing, and any difference from what unittest discovery finds.

```bash
.venv/bin/python scripts/run_tests.py
HOME="$(mktemp -d)" .venv/bin/python -m unittest discover -s tests -v
bash tests/check_daemon.sh
```

`bash scripts/soak.sh [--days N] [--seed S]` drives the real daemon loop through 14 simulated days (scripted model and owner, kills, suspend, full disk, damaged files) in a throwaway root.
It prints file sizes, memory, the largest prompts and anything that broke a rule, and exits 1 if something did.
`--days 30` takes about eight minutes; a one-day run with every fault is part of the suite.

---

## Model evaluation and voice

`scripts/evaluate_model.py` measures a reasoning model on Sarah's real jobs: 38 tasks in `modules/evals/tasks.json` (tool choice, recall, "I don't know", approval, planted instructions, voice and more), run through the real context and orchestrator in a throwaway state root with fake tools and fixed checks. No real tool runs and no model judges another. It refuses the real state root.

```bash
python scripts/evaluate_model.py --model gemma4:31b --api-type ollama-cloud --repeat 3 --out gemma.json
python scripts/evaluate_model.py --model gpt-6-luna --api-type hermes --repeat 3 --out luna.json
python scripts/evaluate_model.py --compare gemma.json luna.json
```

Since #191 a model only translates his words and says her settled answer. `--mind` measures those two: 62 messages no rule explains (17 of them traps, `modules/evals/heard.json`) through the real ears, and 44 sheets (`modules/evals/said.json`) through the real voice and its check. The table gives right, wrong, refused by her check, retries, fallbacks to her plain line, milliseconds and tokens; `--compare` takes two saved runs.

```bash
python scripts/evaluate_model.py --mind --model gemma4:31b-cloud --api-type ollama-cloud --out gemma.json
python scripts/evaluate_model.py --mind --model gpt-6-luna --api-type hermes --out luna.json
python scripts/evaluate_model.py --spare --out spare.json   # the "spare_voice" of hive_config.json
python scripts/evaluate_model.py --dry                      # a scripted client, no model
```

`--talks` runs the multi-turn talks in `modules/evals/talks.json` instead (follow-ups, corrections, a kept wish, a pause of hours, a second person), each turn with its own fixed checks.

An Ollama Cloud key is read from your state root and kept in memory only. Use `--group` to run part of the set.

`--voice` asks 16 tasks on her voice, and `--compare` then judges trait by trait whether two models sound like her (`docs/voice-check.md`). `--fit` asks once for every tool, on fake tools, whether the model picks it with the right arguments and files a proposal where one is needed (resumable with `--out`). `--keep RUN.json` saves a run as counts, with date, code version and model and never a reply, in `modules/evals/results/`; `sarah_ctl.py skills NAME` and `describe_skill` show each model's fit, "not measured" or "measured on an older version".\n\nHer written voice is `agents/sarah_style.json` (each line names its source). It goes into the system prompt on every interface, so it does not change with the model.

---

## Private Development

This repository is private and intended for personal development.

No public installation or contribution process is currently maintained.

---

## Roadmap

See the [development roadmap](ROADMAP.md) for phase status, acceptance checks and next steps. The [Phase 1 handoff](HANDOFF.md) records which checks ran against real services and which used isolated fixtures.

---

## Core Principle

S.A.R.A.H. is an experiment in persistent digital character architecture.

The goal is not to write a sufficiently elaborate prompt that impersonates Sarah.

The goal is to make **Sarah's continuity exist outside the prompt**, so models, interfaces, machines, children, and bodies can change without replacing the single agent who controls them.
