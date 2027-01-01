# Phase 3: her hands in the real world

Owner, January 1, 2027: "Start Phase 3". Read [A character first](character-first.md) before this: each piece is something she can do, none is a job she has.

| Piece | What she gains | Done when | Issue |
|---|---|---|---|
| Looking things up | Curiosity that reaches outside her home | He asks, or she wonders, and she knows it seconds later and says where from | #186 |
| His folders | She can leave something behind | A new file on request; moves and bins with a yes and an undo; nothing overwritten | #187 |
| Workers | Others do the boring part for her | A real job started, watched, stopped and reported from its receipt | #188 |
| A mind of her own machine | No internet does not switch her off | Cloud gone: she goes on; cloud back: she returns; a game keeps the graphics card | #189 |
| Memory, budgets, tests | What the plan calls essential and is still missing | Named by the independent check | #190 |

Exit test of the phase, from the roadmap: a routine talk offline, real searches in folders and projects he shared with a report, a restore of an archived model that is checked, a model swapped within a resource limit, and a receipt from a real worker.

## Decisions of the lead

- **Search goes through Ollama's web search**, with the key she already thinks with. One request on January 1 took 0.5 s and brought page text, so she needs no browser to read.
- **What may leave in a search:** his own words, or words of hers that a cloud model was already allowed to see. Nothing from a local-only record, no name, address, number or path of his.
- **She may look things up when she is alone**, a few times a day. `"web": {"alone": false}` turns that off.
- **A local model runs only after his explicit yes.** Until then the offline path is tested with a stand-in.
- **Plain commands stay hers to answer.** BRAIN-08 wants them answered without a model; that would put a machine in her place. Without a model they still work (#122).
