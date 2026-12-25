Play one game of Doomsday, a strategy game, and win it.

- `/game/brief.md`: the rules and the format of a decision. Read it first.
- `/game/inbox/`: the world, one file per decision day. `day-0000.md` is the whole of it; each later file holds only what
  changed since the one before.
- `/game/decisions/`: every decision you made, with its day and what came of it.
- `/notes`: yours. Write any notes, analysis or scripts you like.

`/game` is read-only, and a decision that was sent is final. You can go back through both folders whenever you like.

To decide, write the JSON object the brief describes to a file and send it:

    play /notes/decision.json

`play` answers with what changed, which is also the new file in the inbox. Then decide again. The game is over when
`play` says so, after up to 250 decisions. Nobody is there to answer questions, and a game you leave early is lost: keep
playing until it is over.
