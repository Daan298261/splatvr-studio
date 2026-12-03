extends Node3D

## Opens the baked metric scene.ply with the recording camera height.

func _ready() -> void:
	var manifest := _read_manifest("res://vive-scene.json")
	var height := float(manifest.get("captureHeightM", 1.65))
	var camera := $XROrigin3D/XRCamera3D as XRCamera3D
	camera.position.y = height
	var desktop := get_node_or_null("DesktopCamera") as Camera3D
	if desktop:
		desktop.position.y = height
	_load_splats("res://scene.ply")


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
	for class_name in ["GaussianSplatting", "GaussianSplat", "GaussianSplat3D"]:
		if not ClassDB.class_exists(class_name):
			continue
		var node: Node = ClassDB.instantiate(class_name)
		parent.add_child(node)
		if node.has_method("load_ply"):
			node.call("load_ply", path)
		elif "ply_path" in node:
			node.set("ply_path", path)
		elif "data_path" in node:
			node.set("data_path", path)
		else:
			push_error("GDGS node %s has no PLY input" % class_name)
		return
	push_error("This Godot build has no GDGS splat node. scene.ply is at %s" % path)
