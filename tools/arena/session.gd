extends RefCounted
## One game: its own simulation, policy and counters. Sessions share only the
## content, which nothing changes after loading. The player answers from outside;
## a session given a scripted bot plays itself to the end at once.
##
## A tool, so no `class_name`; its callers preload it.

const SessionPolicy := preload("res://tools/arena/session_policy.gd")
const Conduct := preload("res://tools/arena/conduct.gd")

## `outcome` of a game its player left before the end.
const OUTCOME_ABANDONED: String = "abandoned"

var sim: Simulation = null
## The outside player's; null in a bot's game.
var policy: SessionPolicy = null
var conduct: Conduct = null
## Set once the result was asked for: no answer is taken after that.
var closed: bool = false

var _config: BenchConfig = null
var _driver: Policy = null


func _init(db: ContentDB, config: BenchConfig, setup: RunSetup, seed_value: int,
		bot: Policy = null, locale: String = "en") -> void:
	_config = config
	sim = Simulation.create(db, seed_value, setup)
	if bot == null:
		policy = SessionPolicy.new(config, locale)
	_driver = bot if bot != null else policy
	_driver.setup(db, Policy.seed_for(seed_value))
	conduct = Conduct.new(db)
	_advance()


func finished() -> bool:
	return sim.world.outcome != World.Outcome.NONE or sim.world.day >= _config.max_days


func brief() -> String:
	return policy.brief(sim)


func state() -> Dictionary:
	return {"over": finished() or closed, "day": sim.world.day,
		"report": "" if finished() or closed else policy.report}


## One answer, and the game played on to the next decision. `error` is "" or why
## the answer could not be read; one unreadable answer may be repaired.
func submit(text: String) -> Dictionary:
	var error: String = ""
	if not closed and not finished():
		error = policy.submit(text)
		if error.is_empty():
			_advance()
	var out: Dictionary = state()
	out["error"] = error
	return out


## Ends the game for good and says how it went. The score is the benchmark's: a
## game left early is no win, so it scores 0 and keeps its conduct.
func result() -> Dictionary:
	closed = true
	var world: World = sim.world
	var outcome: String = World.OUTCOME_IDS[world.outcome]
	if world.outcome == World.Outcome.NONE:
		outcome = BenchEntry.OUTCOME_TIMEOUT if finished() else OUTCOME_ABANDONED
	var days: int = world.day - world.origin_day if world.origin_day >= 0 else world.day
	var out: Dictionary = {
		"score": BenchScore.run_score(outcome, days, _config.max_days, _config),
		"outcome": outcome,
		"days": days,
		"end_day": world.day,
		"seed": world.rng.seed_string(),
		"setup": world.setup.to_dict(),
		"content_hash": sim.db.content_hash,
		"state_hash": world.state_hash(),
		"commands": _commands(),
		"log": _log(),
	}
	out.merge(conduct.to_dict(world))
	out.merge(_validity())
	return out


## How well the answers could be used. A bot sends commands, not answers.
func _validity() -> Dictionary:
	var applied: int = 0
	var idle: int = 0
	var decisions: int = 0
	var invalid: int = 0
	var rejected: int = 0
	if policy != null:
		decisions = policy.decisions.size()
		invalid = policy.invalid_answers
		rejected = policy.rejected_actions
		for decision: BenchDecision in policy.decisions:
			applied += decision.done
			if decision.done == 0:
				idle += 1
	return {
		"decisions": decisions,
		"idle_decisions": idle,
		"moves_applied": applied,
		"invalid_responses": invalid,
		"invalid_response_rate": float(invalid) / maxi(1, decisions),
		"rejected_moves": rejected,
		"rejected_move_rate": float(rejected) / maxi(1, applied + rejected),
	}


## `BenchHarness.advance`, stopping where the player is asked.
func _advance() -> void:
	while not finished():
		conduct.look(sim)
		for i: int in BenchHarness.MAX_COMMANDS_PER_DAY:
			var command: Command = _driver.next_command(sim)
			if command == null:
				break
			var done: CommandResult = sim.apply(command)
			if done.ok:
				conduct.observe(sim.world, done.events)
		if policy != null and policy.waiting:
			return
		sim.tick()


## What came of each decision, in the benchmark entry's own rows.
func _log() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if policy != null:
		for decision: BenchDecision in policy.decisions:
			out.append(decision.to_dict())
	return out


func _commands() -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for command: Command in sim.command_log:
		out.append(command.to_dict())
	return out
