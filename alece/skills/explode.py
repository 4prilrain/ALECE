"""Blender CLI: two technical views, exclusively from checked export meshes."""

import json
from pathlib import Path

import bpy
from mathutils import Vector

cfg = json.loads(Path("input.json").read_bytes())
w, h = cfg["size"]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 6
scene.cycles.use_denoising = True
scene.render.resolution_x = 1280
scene.render.resolution_y = 960
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.world = bpy.data.worlds.new("Studio")
scene.world.color = (0.65, 0.7, 0.8)

objects = []


def load(name, rgb, lift):
    bpy.ops.wm.stl_import(filepath=str(Path(name + ".stl").resolve()))
    obj = bpy.context.object
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb, 1)
    shader.inputs["Roughness"].default_value = 0.48
    obj.data.materials.clear()
    mat.diffuse_color = (*rgb, 1)
    obj.data.materials.append(mat)
    objects.append((obj, lift))
    return obj


load("base", (0.026, 0.06, 0.10), -37)
load("board", (0.018, 0.29, 0.18), 0)
if Path("parts.stl").exists():
    load("parts", (0.125, 0.155, 0.19), 0)
load("lid", (0.68, 0.76, 0.79), 54)
cap = load("cap", (0.02, 0.31, 0.38), 24)
for i, sw in enumerate(cfg["keys"]):
    obj = cap if i == 0 else cap.copy()
    if i:
        scene.collection.objects.link(obj)
        objects.append((obj, 24))
    obj.location = (*cfg["positions"][sw], 4.3)
for location, power in [((-65, -40, 215), 650000), ((w + 45, h + 50, 140), 350000)]:
    bpy.ops.object.light_add(type="AREA", location=location)
    light = bpy.context.object
    light.data.energy = power
    light.data.shape = "DISK"
    light.data.size = 170
    light.rotation_euler = (
        (Vector((w / 2, h / 2, 0)) - light.location).to_track_quat("-Z", "Y").to_euler()
    )
bpy.ops.object.camera_add()
cam = scene.camera = bpy.context.object
cam.data.type = "ORTHO"
cam.data.clip_end = 1500
for view, delta in [
    ("assembled", Vector((120, -250, 280))),
    ("exploded", Vector((140, -260, 145))),
]:
    if view == "exploded":
        for obj, dz in objects:
            obj.location.z += dz
    cam.rotation_euler = (-delta).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()
    inv = cam.rotation_euler.to_matrix().transposed()
    pts = [
        inv @ (obj.matrix_world @ Vector(p))
        for obj, _ in objects
        for p in obj.bound_box
    ]
    lo, hi = [Vector([op(axis) for axis in zip(*pts)]) for op in (min, max)]
    cam.location = inv.transposed() @ ((lo + hi) / 2) + delta
    cam.data.ortho_scale = 1.08 * max(hi.x - lo.x, (hi.y - lo.y) * 4 / 3)
    scene.render.filepath = str(Path(view + ".png").resolve())
    bpy.ops.render.render(write_still=True)
