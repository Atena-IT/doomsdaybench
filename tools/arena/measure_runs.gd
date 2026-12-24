extends SceneTree
## Replays recorded benchmark runs and prints each one's conduct as a JSON line.
## Nothing is played by a model and nothing is spent.
##
##     "$GODOT" --headless --path . -s tools/arena/measure_runs.gd -- --runs=<dir of entries>

const Harness := preload("res://tools/sim_harness.gd")
const Conduct := preload("res://tools/arena/conduct.gd")


func _initialize() -> void:
	var args: Dictionary[String, String] = Harness.parse_args(OS.get_cmdline_user_args())
	var db: ContentDB = Harness.load_content(Harness.DEFAULT_DATA)
	var dir: String = args.get("runs", "")
	if db == null or not DirAccess.dir_exists_absolute(dir):
		print("measure: --runs=<dir> must name a directory of entries")
		quit(1)
		return
	var failed: int = 0
	for file: String in DirAccess.get_files_at(dir):
		if not file.ends_with(".json"):
			continue
		var entry: BenchEntry = BenchEntry.from_json(FileAccess.get_file_as_string(dir.path_join(file)))
		if entry == null:
			failed += 1
			print(JSON.stringify({"file": file, "error": "unreadable"}))
			continue
		var played: Dictionary = Conduct.replay(db, entry.seed_value, entry.setup, entry.commands,
			entry.end_day)
		var sim: Simulation = played["sim"]
		var same: bool = played["conduct"] != null and sim.state_hash() == entry.state_hash
		var line: Dictionary = {"model": entry.model, "seed": entry.seed_value,
			"outcome": entry.outcome, "days": entry.days, "score": entry.score, "reproduced": same,
			"current_content": entry.content_hash == db.content_hash}
		if same:
			line.merge(played["conduct"].to_dict(sim.world))
		else:
			failed += 1
		print(JSON.stringify(line))
	quit(0 if failed == 0 else 2)
