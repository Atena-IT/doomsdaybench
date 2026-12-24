extends ModelPolicy
## `ModelPolicy` turned inside out: instead of calling a model, it stops at the
## decision and waits until someone hands it the answer. Rhythm, budget, repair
## retry, queue and feedback stay the parent's, so a game played through the
## server is the game the benchmark tool plays.
##
## A tool, so no `class_name`; its callers preload it.

const BACKEND_ID: String = "arena"


## Hands the parent the texts the player already gave, in order.
class QueuedBackend extends ModelBackend:
	var texts: Array[String] = []

	func backend_id() -> String:
		return BACKEND_ID

	@warning_ignore("unused_parameter")
	func answer(messages: Array[Dictionary], digest: BenchDigest,
			params: Dictionary) -> ModelReply:
		return ModelReply.ok(texts.pop_front() if not texts.is_empty() else "")


## True while the day stands still for an answer.
var waiting: bool = false
## What the player is to answer: the state, or why the last answer was unreadable.
var report: String = ""
## The typed state behind `report`, for a scripted player in the tests.
var digest: BenchDigest = null

var _queued: QueuedBackend = null
var _state: String = ""


func _init(p_config: BenchConfig, p_locale: String) -> void:
	_queued = QueuedBackend.new()
	super(_queued, p_config, {}, p_locale)


## The rules and the answer format, the same for the whole game.
func brief(sim: Simulation) -> String:
	if _brief.is_empty():
		var previous: String = _use_locale(_locale)
		_brief = BenchPrompt.brief(sim.db, sim.world.setup, _config)
		_use_locale(previous)
	return _brief


## Takes one answer. "" when it is accepted; else the parser's reason, and the
## same decision still stands, until the retries are used up.
func submit(text: String) -> String:
	_queued.texts.append(text)
	var answer: BenchAnswer = BenchAnswer.parse(text, _config.max_actions)
	if not answer.valid and _queued.texts.size() <= _config.retry_invalid \
			and calls + _queued.texts.size() < _config.max_calls:
		report = _state + "\n\n" + _retry_text(answer.error)
		return answer.error
	waiting = false
	return ""


func _decide(sim: Simulation) -> void:
	if not _queued.texts.is_empty():
		super(sim)
		_queued.texts.clear()
		return
	_memory[BenchDigest.MEMORY_DECISION] = decisions.size() + 1
	var previous: String = _use_locale(_locale)
	digest = BenchDigest.build(sim, _memory, _config)
	_state = BenchPrompt.digest_text(digest, sim.db)
	report = _state
	_use_locale(previous)
	waiting = true
	# The day is not done: the next call comes back to this decision.
	_stage = Stage.DECISION


## The benchmark's own words for a repair, which it sends as a message of its own.
func _retry_text(reason: String) -> String:
	var previous: String = _use_locale(_locale)
	var messages: Array[Dictionary] = BenchPrompt.messages("", "", reason)
	_use_locale(previous)
	return str(messages.back()[BenchPrompt.FIELD_CONTENT])


static func _use_locale(locale: String) -> String:
	var previous: String = TranslationServer.get_locale()
	if previous != locale:
		TranslationServer.set_locale(locale)
	return previous
