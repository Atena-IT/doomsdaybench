extends SceneTree
## Holds many games at once for the Arena's server (arena/README.md): one JSON
## request a line on stdin, one reply a line on stdout behind `MARK`, which sets
## it apart from the engine's own output. It opens no port and knows no secret:
## who may play which game is the server's to decide.
##
##     "$GODOT" --headless --path . -s tools/arena/worker.gd

const Harness := preload("res://tools/sim_harness.gd")
const Session := preload("res://tools/arena/session.gd")
const MARK: String = "@@"
const NEWLINE: int = 10
## Said rather than left to a closed stdin, which Windows does not always report.
const STOP: String = "stop"

var _db: ContentDB = null
var _config: BenchConfig = null
var _games: Dictionary[String, Session] = {}


func _initialize() -> void:
	_db = Harness.load_content(Harness.DEFAULT_DATA)
	_config = BenchConfig.load_file()
	if _db == null or _config == null:
		quit(1)
		return
	_say({"ready": true, "content_hash": _db.content_hash, "max_actions": _config.max_actions})
	while true:
		var line: String = _read_line()
		if line.is_empty() or line == STOP:
			break
		_say(_handle(JSON.parse_string(line)))
	quit(0)


## "" once stdin is closed. A byte at a time: a longer read pads what has arrived
## with zeros on Windows, and may wait for the rest elsewhere.
func _read_line() -> String:
	var line: PackedByteArray = []
	while true:
		var read: PackedByteArray = OS.read_buffer_from_stdin(1)
		if read.is_empty() or read[0] == 0:
			return ""
		if read[0] == NEWLINE:
			return line.get_string_from_utf8().strip_edges()
		line.append(read[0])
	return ""


func _say(reply: Dictionary) -> void:
	print(MARK + JSON.stringify(reply))


func _handle(parsed: Variant) -> Dictionary:
	if typeof(parsed) != TYPE_DICTIONARY:
		return {"error": "not a request"}
	var request: Dictionary = parsed
	var game: String = str(request.get("game", ""))
	var op: String = str(request.get("op", ""))
	if op == "start":
		return _start(game, request)
	if not _games.has(game):
		return {"error": "unknown game"}
	match op:
		"submit":
			var out: Dictionary = _games[game].submit(str(request.get("answer", "")))
			# `error` is the worker's own; an unreadable answer is the game's news.
			out["unreadable"] = out["error"]
			out.erase("error")
			return out
		"result":
			return _games[game].result()
		"drop":
			_games.erase(game)
			return {}
	return {"error": "unknown op"}


func _start(game: String, request: Dictionary) -> Dictionary:
	var fields: Dictionary = _config.setup.duplicate(true)
	fields["difficulty"] = str(request.get("difficulty", ""))
	var setup: RunSetup = RunSetup.from_dict(fields)
	var problem: String = setup.validate(_db)
	if not problem.is_empty():
		return {"error": problem}
	var bot: Policy = null
	if request.has("bot"):
		bot = Policy.create(str(request["bot"]))
		if bot == null:
			return {"error": "unknown bot"}
	var session: Session = Session.new(_db, _config, setup, int(request.get("seed", 0)), bot)
	_games[game] = session
	var out: Dictionary = session.state()
	if bot == null:
		out["brief"] = session.brief()
	return out
