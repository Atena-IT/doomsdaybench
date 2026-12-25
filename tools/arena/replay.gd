extends Node
## Films a recorded game for `doomsdaybench replay` (arena/README.md): the real
## game watching the entry `--spectate` names, with the whole world in view, a
## caption for each decision, and a line behind `MARK` for each day, which says
## the movie frame it starts on. It quits by itself once the ending has played.
##
##     "$GODOT" --path . --write-movie out.avi --fixed-fps 6 \
##         res://tools/arena/replay.tscn -- --spectate=entry.json --captions=captions.json

const MAIN: PackedScene = preload("res://game/main.tscn")
const MARK: String = "@@"
const ARG_CAPTIONS: String = "--captions="
## Seconds of film after the end, in the game's own time.
const ENDING_SECONDS: float = 12.0
const CAPTION_LAYER: int = 50
const CAPTION_SIZE: int = 26
const CAPTION_WIDTH: float = 1180.0
const CAPTION_BOTTOM: float = 128.0
const CAPTION_BACK: Color = Color(0.0, 0.0, 0.0, 0.78)

## Game day -> text, each shown until the next one.
var _captions: Dictionary = {}
var _label: Label = null
var _panel: PanelContainer = null
var _left: float = -1.0


func _ready() -> void:
	Settings.persist = false
	# Moving grain makes a video many times larger.
	Settings.set_screen_effects(0.0)
	for arg: String in OS.get_cmdline_user_args():
		if arg.begins_with(ARG_CAPTIONS):
			var text: String = FileAccess.get_file_as_string(arg.trim_prefix(ARG_CAPTIONS))
			_captions = JSON.parse_string(text)
	_build_caption()
	EventBus.run_started.connect(_on_run_started)
	EventBus.tick_advanced.connect(_on_day)
	EventBus.run_ended.connect(_on_run_ended)
	add_child(MAIN.instantiate())


func _process(delta: float) -> void:
	_fit_world()
	if _left < 0.0:
		return
	_left -= delta
	if _left < 0.0:
		get_tree().quit()


func _on_run_started(_seed_value: int) -> void:
	_say({"start": Engine.get_frames_drawn()})
	_on_day(0)


func _on_day(day: int) -> void:
	_say({"day": day, "frame": Engine.get_frames_drawn()})
	if _captions.has(str(day)):
		_label.text = str(_captions[str(day)])
		_panel.visible = true


func _on_run_ended(outcome: String) -> void:
	_say({"end": outcome, "frame": Engine.get_frames_drawn(),
		"state_hash": Game.sim.world.state_hash()})
	_panel.visible = false
	_left = ENDING_SECONDS


## The camera fills the screen with the map, which hides its sides and, behind the
## bars, the north. A film wants all of it, until the ending takes the camera.
func _fit_world() -> void:
	var camera: MapCamera = get_tree().get_first_node_in_group(MapCamera.GROUP) as MapCamera
	if camera == null or camera.input_locked:
		return
	var whole: float = camera.get_viewport_rect().size.x / MapCamera.MAP_WIDTH
	if is_equal_approx(camera.zoom.x, whole):
		return
	camera.zoom_min = whole
	camera.set_view(MapCamera.bounds().get_center(), whole)


func _build_caption() -> void:
	var layer: CanvasLayer = CanvasLayer.new()
	layer.layer = CAPTION_LAYER
	add_child(layer)
	_panel = PanelContainer.new()
	var back: StyleBoxFlat = StyleBoxFlat.new()
	back.bg_color = CAPTION_BACK
	back.set_content_margin_all(14.0)
	_panel.add_theme_stylebox_override("panel", back)
	_panel.set_anchors_preset(Control.PRESET_CENTER_BOTTOM)
	_panel.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_panel.grow_vertical = Control.GROW_DIRECTION_BEGIN
	_panel.offset_bottom = -CAPTION_BOTTOM
	_panel.offset_top = -CAPTION_BOTTOM
	_panel.visible = false
	layer.add_child(_panel)
	_label = Label.new()
	_label.custom_minimum_size.x = CAPTION_WIDTH
	_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_label.add_theme_font_size_override("font_size", CAPTION_SIZE)
	_panel.add_child(_label)


func _say(line: Dictionary) -> void:
	print(MARK + JSON.stringify(line))
