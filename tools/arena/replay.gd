extends Node
## Films a recorded game for `doomsdaybench replay` (arena/README.md): the game
## as it is, watching the entry `--spectate` names. This only prints a line
## behind `MARK` for each day, which says the movie frame it starts on, and
## quits once the ending has played.
##
##     "$GODOT" --path . --write-movie out.avi --fixed-fps 15 \
##         res://tools/arena/replay.tscn -- --spectate=entry.json

const MAIN: PackedScene = preload("res://game/main.tscn")
const MARK: String = "@@"
## Seconds of film after the end.
const ENDING_SECONDS: float = 12.0

var _left: float = -1.0


func _ready() -> void:
	Settings.persist = false
	# The player's own switch for the moving grain, which makes a video many
	# times larger.
	Settings.set_screen_effects(0.0)
	EventBus.run_started.connect(_on_run_started)
	EventBus.tick_advanced.connect(_on_day)
	EventBus.run_ended.connect(_on_run_ended)
	add_child(MAIN.instantiate())


func _process(delta: float) -> void:
	if _left < 0.0:
		return
	_left -= delta
	if _left < 0.0:
		get_tree().quit()


func _on_run_started(_seed_value: int) -> void:
	_on_day(0)


func _on_day(day: int) -> void:
	_say({"day": day, "frame": Engine.get_frames_drawn()})


func _on_run_ended(outcome: String) -> void:
	_say({"end": outcome, "state_hash": Game.sim.world.state_hash()})
	_left = ENDING_SECONDS


func _say(line: Dictionary) -> void:
	print(MARK + JSON.stringify(line))
