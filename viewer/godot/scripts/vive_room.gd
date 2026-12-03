extends Node3D

## Opens the baked metric scene.ply with the recording camera height.
## On the desktop camera, W A S D move and Q/E move up and down. Shift moves faster.
## Right-drag looks around. Left and Right snap by 45 degrees. R recenters.
## The right controller stick snaps and its AX button recenters in OpenXR.

const SNAP_DEGREES := 45.0
const MOVE_SPEED := 1.6
var _snapped := false
var _was_recenter := false
var _looking := false

func _ready() -> void:
	var manifest := _read_manifest("res://vive-scene.json")
	var height := float(manifest.get("captureHeightM", 1.65))
	var camera := $XROrigin3D/XRCamera3D as XRCamera3D
	camera.position.y = height
	var desktop := get_node_or_null("DesktopCamera") as Camera3D
	if desktop:
		desktop.position.y = height
	_load_splats("res://scene.ply")


func _process(delta: float) -> void:
	_fly_desktop(delta)
	var right := get_node_or_null("XROrigin3D/RightHand") as XRController3D
	if right == null:
		return
	var stick := right.get_vector2("primary")
	if stick.x <= -0.6 and not _snapped:
		_snap(-SNAP_DEGREES)
		_snapped = true
	elif stick.x >= 0.6 and not _snapped:
		_snap(SNAP_DEGREES)
		_snapped = true
	elif abs(stick.x) < 0.3:
		_snapped = false
	var recenter := right.is_button_pressed("ax_button")
	if recenter and not _was_recenter:
		_recenter()
	_was_recenter = recenter


func _unhandled_input(event: InputEvent) -> void:
	var desktop := get_node_or_null("DesktopCamera") as Camera3D
	if event is InputEventMouseButton:
		var button := event as InputEventMouseButton
		if button.button_index == MOUSE_BUTTON_RIGHT:
			_looking = button.pressed and desktop != null and desktop.current
			Input.mouse_mode = Input.MOUSE_MODE_CAPTURED if _looking else Input.MOUSE_MODE_VISIBLE
		return
	if event is InputEventMouseMotion and _looking and desktop != null:
		var motion := event as InputEventMouseMotion
		desktop.rotation.y -= motion.relative.x * 0.005
		desktop.rotation.x = clampf(
			desktop.rotation.x - motion.relative.y * 0.005,
			deg_to_rad(-80.0),
			deg_to_rad(80.0)
		)
		return
	if not (event is InputEventKey and event.pressed and not event.echo):
		return
	var key := event as InputEventKey
	if key.keycode == KEY_LEFT:
		_snap(-SNAP_DEGREES)
	elif key.keycode == KEY_RIGHT:
		_snap(SNAP_DEGREES)
	elif key.keycode == KEY_R:
		_recenter()


func _fly_desktop(delta: float) -> void:
	var desktop := get_node_or_null("DesktopCamera") as Camera3D
	if desktop == null or not desktop.current:
		return
	var forward := -desktop.global_transform.basis.z
	forward.y = 0.0
	if forward.length_squared() < 0.0001:
		forward = Vector3(0.0, 0.0, -1.0)
	forward = forward.normalized()
	var right := desktop.global_transform.basis.x
	right.y = 0.0
	right = right.normalized()
	var move := Vector3.ZERO
	if Input.is_key_pressed(KEY_W):
		move += forward
	if Input.is_key_pressed(KEY_S):
		move -= forward
	if Input.is_key_pressed(KEY_D):
		move += right
	if Input.is_key_pressed(KEY_A):
		move -= right
	if Input.is_key_pressed(KEY_Q):
		move.y += 1.0
	if Input.is_key_pressed(KEY_E):
		move.y -= 1.0
	if move == Vector3.ZERO:
		return
	var step := move.normalized() * MOVE_SPEED * delta
	if Input.is_key_pressed(KEY_SHIFT):
		step *= 2.5
	desktop.global_position += step


func _snap(degrees: float) -> void:
	$XROrigin3D.rotate_y(deg_to_rad(degrees))


func _recenter() -> void:
	var origin := $XROrigin3D as XROrigin3D
	var camera := $XROrigin3D/XRCamera3D as XRCamera3D
	origin.position = Vector3(-camera.position.x, 0.0, -camera.position.z)
	origin.rotation.y = -camera.rotation.y


func _read_manifest(path: String) -> Dictionary:
	if not FileAccess.file_exists(path):
		push_error("vive-scene.json is missing")
		return {}
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(path))
	if typeof(parsed) != TYPE_DICTIONARY:
		push_error("vive-scene.json is invalid")
		return {}
	return parsed


func _load_splats(path: String) -> void:
	var parent := $Splats
	if ClassDB.class_exists("GaussianSplatNode"):
		var decoder := load("res://addons/gdgs/importers/decoders/standard_ply_decoder.gd")
		var builder := load("res://addons/gdgs/importers/builders/gaussian_resource_builder.gd")
		var decoded: Dictionary = decoder.decode(path)
		if not bool(decoded.get("ok", false)):
			push_error("GDGS could not read %s" % path)
			return
		var built: Dictionary = builder.build(decoded["canonical"])
		if not bool(built.get("ok", false)):
			push_error("GDGS could not build %s" % path)
			return
		var node: Node = ClassDB.instantiate("GaussianSplatNode")
		parent.add_child(node)
		node.set("gaussian", built["resource"])
		return
	for splat_type in ["GaussianSplatting", "GaussianSplat", "GaussianSplat3D"]:
		if not ClassDB.class_exists(splat_type):
			continue
		var node: Node = ClassDB.instantiate(splat_type)
		parent.add_child(node)
		if node.has_method("load_ply"):
			node.call("load_ply", path)
		elif "ply_path" in node:
			node.set("ply_path", path)
		elif "data_path" in node:
			node.set("data_path", path)
		else:
			push_error("GDGS node %s has no PLY input" % splat_type)
		return
	push_error("This Godot build has no GDGS splat node. scene.ply is at %s" % path)
