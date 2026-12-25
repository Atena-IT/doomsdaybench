Play one game of Doomsday, a strategy game, and win it.

- `/game/brief.md`: the rules and the format of a decision. Read it first.
- `/game/inbox/`: the world, one file per decision day. `day-0000.md` is the whole of it; each later file holds only what
  changed since the one before.
- `/game/decisions/`: every decision you made, with its day and what came of it.
- `/notes`: yours. Write any notes, analysis or scripts you like.

`/game` is read-only, and a decision that was made is final. You can go back through both folders whenever you like.

You decide once per turn. Do what you want to first; the last message of your turn is your decision, and nothing but the
JSON object the brief describes. The world then moves on, and the next message is the day and the file with its new state.
The game takes up to 250 decisions. Nobody is there to answer questions.

Day 0: /game/inbox/day-0000.md
