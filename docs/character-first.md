# A character first (#182)

Owner, January 1, 2027: "Sarah isn't an assistant with a personality. She's a character who happens to possess the capabilities of an assistant. That distinction should influence her entire architecture, not just her dialogue."

This is the first question for every change: **does it start from her life, or from a request?**

1. **Her life is the main program.** It runs whether or not anyone talks to her. A message is something that happens to her while she is in the middle of something.
2. **Her mind decides, the model finds the words.** Who she is, how she feels and how she takes what is said are settled by rule from her soul and mood (`modules/soul/bearing.py`) before a model is asked.
3. **Tools are things she can reach for.** They are not what she is for. In a talk she sees one line of them; reaching for one opens the manual.
4. **Safety is not part of her character.** Approval, limits and the stop switch live in code outside her and hold whatever her mood is. She may refuse; she may never pretend something was done.
5. **Her days count, not her tasks.** A day without a request is a full day. Success is not "requests completed".

| Where she was an assistant first | Now | State |
|---|---|---|
| Every remark was a "Request", with 39 percent tools and approval rules in front of it | A talk carries who she is, her life and her mood; the manual opens when she reaches for a tool or he orders something (`tests/test_character_first.py`) | done |
| "Current task: Idle. Possible: tools" | Her own life stands first; idle is not said | done |
| Nothing decided whether she felt like it | Her soul and mood decide how she takes being asked | done |
| In character she said "fine" and did nothing | Agreeing without doing it is questioned once, then corrected in the open | done |
| His words changed nothing in her | They leave a feeling that fades (#180) | done |
| Her home does not notice a talk: she "talks" while she naps | A talk interrupts what she is doing, becomes part of her day, and she goes back to it or not | done |
| Every chat starts a fresh copy of her beside the living one | One living Sarah; the chat window is a door to her | done |
| Her life is an option, off by default | On by default; switching it off is the exception | done |
| Unattended rounds look for work on his goals first | Her own wants are weighed in the same place as his goals; his still win when they are urgent | open |
| The plan calls phase 3 "Valuable local assistant" | Renamed; every later phase gives her an ability, not a job | done |
