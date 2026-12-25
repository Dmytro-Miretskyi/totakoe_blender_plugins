# SPDX-License-Identifier: GPL-3.0-or-later
"""Slope Overlay: tint faces in the viewport by how steep they are in world
space. Draws on top of the scene and never changes materials or meshes."""

from math import cos, degrees, radians

import bpy
import gpu
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, FloatProperty, FloatVectorProperty

from . import PANEL_CATEGORY

ADDON = __package__.rpartition(".")[0]

# Added to the cosine of the limits, so that a face modelled at exactly the
# limit angle falls into the steeper class despite rounding (about 0.001 deg).
LIMIT_EPSILON = 1e-5

# How far the overlay is moved towards the viewer, in normalized depth. In
# perspective the same step covers far more distance, so it has to be smaller.
DEPTH_OFFSET_PERSPECTIVE = 5e-7
DEPTH_OFFSET_ORTHOGRAPHIC = 5e-6

VERTEX_SOURCE = """
void main()
{
    normal = normalMatrix * faceNormal;
    gl_Position = viewProjectionModel * vec4(position, 1.0);
    /* Slightly closer than the surface, to not flicker with it. */
    gl_Position.z -= settings.limits.z * gl_Position.w;
}
"""

FRAGMENT_SOURCE = """
vec3 srgb_to_linear(vec3 c)
{
    return mix(c / 12.92, pow((c + 0.055) / 1.055, vec3(2.4)), step(0.04045, c));
}

void main()
{
    float up = normalize(normal).z;
    vec4 color = settings.moderate;
    if (up <= settings.limits.y) {
        color = settings.wall;
    }
    else if (up <= settings.limits.x) {
        color = settings.steep;
    }
    fragColor = vec4(srgbTarget ? srgb_to_linear(color.rgb) : color.rgb, color.a);
}
"""


# ---------------------------------------------------------------------------
# Settings (stored in the add-on preferences)
# ---------------------------------------------------------------------------

def _redraw_viewports():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _update_settings(_self, context):
    context.preferences.is_dirty = True  # save them with the preferences
    _redraw_viewports()


def _color(name, description, default):
    return FloatVectorProperty(
        name=name, description=description, default=default,
        subtype='COLOR_GAMMA', size=4, min=0.0, max=1.0, update=_update_settings,
    )


class SlopeOverlayPreferences:
    """Mixed into the add-on preferences."""

    slope_steep_angle: FloatProperty(
        name="Steep From",
        description="Faces at this angle to the ground or above are steep, below it moderate",
        default=radians(35.0), min=0.0, max=radians(180.0),
        subtype='ANGLE', update=_update_settings,
    )
    slope_wall_angle: FloatProperty(
        name="Wall From",
        description="Faces at this angle to the ground or above are walls",
        default=radians(45.0), min=0.0, max=radians(180.0),
        subtype='ANGLE', update=_update_settings,
    )
    slope_moderate_color: _color(
        "Moderate", "Color and opacity of moderate slopes", (0.1, 0.8, 0.2, 0.5))
    slope_steep_color: _color(
        "Steep", "Color and opacity of steep slopes", (1.0, 0.7, 0.0, 0.5))
    slope_wall_color: _color(
        "Wall", "Color and opacity of walls", (0.9, 0.1, 0.1, 0.5))


def _preferences(context):
    return context.preferences.addons[ADDON].preferences


def draw_settings(layout, prefs):
    column = layout.column(align=True)
    column.prop(prefs, "slope_steep_angle")
    column.prop(prefs, "slope_wall_angle")

    steep = f"{degrees(prefs.slope_steep_angle):.4g}°"
    wall = f"{degrees(prefs.slope_wall_angle):.4g}°"
    column = layout.column(align=True)
    for prop, text in (
        ("slope_moderate_color", f"Moderate: below {steep}"),
        ("slope_steep_color", f"Steep: {steep} to {wall}"),
        ("slope_wall_color", f"Wall: {wall} and above"),
    ):
        split = column.split(factor=0.25, align=True)
        split.prop(prefs, prop, text="")
        split.label(text=text)

    if prefs.slope_steep_angle >= prefs.slope_wall_angle:
        layout.label(text="Nothing is steep: Wall From is not above Steep From",
                     icon='ERROR')


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

_shader = None
_draw_handler = None
# Kept between redraws: the GPU may read it after the draw callback has returned.
_settings_buffer = None

# (original data uid, evaluated mesh pointer) -> GPUBatch, None without faces.
_batches = {}
# (scene, view layer) -> [(batch, world matrix, normal matrix, object)]
_draw_lists = {}


def _clear_cache():
    _batches.clear()
    _draw_lists.clear()


def _get_shader():
    global _shader
    if _shader is None:
        interface = gpu.types.GPUStageInterfaceInfo("slope_overlay_interface")
        interface.flat('VEC3', "normal")

        info = gpu.types.GPUShaderCreateInfo()
        info.typedef_source(
            "struct SlopeSettings { vec4 moderate; vec4 steep; vec4 wall; vec4 limits; };")
        info.uniform_buf(0, "SlopeSettings", "settings")
        info.push_constant('MAT4', "viewProjectionModel")
        info.push_constant('MAT3', "normalMatrix")
        info.push_constant('BOOL', "srgbTarget")  # set by Blender on bind
        info.vertex_in(0, 'VEC3', "position")
        info.vertex_in(1, 'VEC3', "faceNormal")
        info.vertex_out(interface)
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source(VERTEX_SOURCE)
        info.fragment_source(FRAGMENT_SOURCE)
        _shader = gpu.shader.create_from_info(info)
    return _shader


def _read(collection, attribute, size, dtype):
    values = np.empty(len(collection) * size, dtype=dtype)
    collection.foreach_get(attribute, values)
    return values.reshape(-1, size) if size > 1 else values


def _create_batch(mesh, skip_hidden):
    mesh.calc_loop_triangles()
    triangles = mesh.loop_triangles
    corners = _read(triangles, "vertices", 3, np.int32)
    faces = _read(triangles, "polygon_index", 1, np.int32)
    if skip_hidden and len(faces):
        shown = ~_read(mesh.polygons, "hide", 1, bool)[faces]
        corners, faces = corners[shown], faces[shown]
    if not len(faces):
        return None

    positions = _read(mesh.vertices, "co", 3, np.float32)[corners.ravel()]
    normals = _read(mesh.polygons, "normal", 3, np.float32)[np.repeat(faces, 3)]

    layout = gpu.types.GPUVertFormat()
    layout.attr_add(id="position", comp_type='F32', len=3, fetch_mode='FLOAT')
    layout.attr_add(id="faceNormal", comp_type='F32', len=3, fetch_mode='FLOAT')
    buffer = gpu.types.GPUVertBuf(layout, len(positions))
    buffer.attr_fill("position", positions)
    buffer.attr_fill("faceNormal", normals)
    return gpu.types.GPUBatch(type='TRIS', buf=buffer)


def _get_batch(obj):
    """Batch for an evaluated object, reused until its geometry changes."""
    original = obj.original
    key = (original.data.session_uid, obj.data.as_pointer())
    if key not in _batches:
        if original.type == 'MESH' and original.data.is_editmode:
            # The evaluated mesh is only up to date after a conversion.
            _batches[key] = _create_batch(obj.to_mesh(), skip_hidden=True)
            obj.to_mesh_clear()
        else:
            _batches[key] = _create_batch(obj.data, skip_hidden=False)
    return _batches[key]


def _build_draw_list(depsgraph):
    items = []
    for instance in depsgraph.object_instances:
        obj = instance.object
        if (obj.type != 'MESH' or not instance.show_self
                or obj.display_type in {'WIRE', 'BOUNDS'}):
            continue
        matrix = instance.matrix_world.copy()
        normal_matrix = matrix.to_3x3()
        if abs(normal_matrix.determinant()) < 1e-20:
            continue  # scaled to zero
        batch = _get_batch(obj)
        if batch is None:
            continue
        normal_matrix = normal_matrix.inverted().transposed()
        # Instances are shown and hidden together with their instancer.
        owner = instance.parent if instance.is_instance else obj
        items.append((batch, matrix, normal_matrix, owner.original))
    return items


def _draw():
    global _settings_buffer
    context = bpy.context
    space = context.space_data
    if not context.window_manager.show_slope_overlay or not space.overlay.show_overlays:
        return

    view_layer = context.view_layer
    list_key = (context.scene.session_uid, view_layer.name)
    if list_key not in _draw_lists:
        _draw_lists[list_key] = _build_draw_list(context.evaluated_depsgraph_get())

    prefs = _preferences(context)
    region_data = context.region_data
    settings = np.array((
        *prefs.slope_moderate_color, *prefs.slope_steep_color, *prefs.slope_wall_color,
        cos(prefs.slope_steep_angle) + LIMIT_EPSILON,
        cos(prefs.slope_wall_angle) + LIMIT_EPSILON,
        DEPTH_OFFSET_PERSPECTIVE if region_data.is_perspective else DEPTH_OFFSET_ORTHOGRAPHIC,
        0.0,
    ), dtype=np.float32)

    if _settings_buffer is None:
        _settings_buffer = gpu.types.GPUUniformBuf(settings)
    else:
        _settings_buffer.update(settings)

    shader = _get_shader()
    shader.bind()
    shader.uniform_block("settings", _settings_buffer)
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('LESS_EQUAL')
    gpu.state.depth_mask_set(False)

    view_projection = region_data.perspective_matrix
    visible = {}
    for batch, matrix, normal_matrix, owner in _draw_lists[list_key]:
        if owner not in visible:
            visible[owner] = owner.visible_get(view_layer=view_layer, viewport=space)
        if visible[owner]:
            shader.uniform_float("viewProjectionModel", view_projection @ matrix)
            shader.uniform_float("normalMatrix", normal_matrix)
            batch.draw(shader)

    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('NONE')


# ---------------------------------------------------------------------------
# Cache invalidation
# ---------------------------------------------------------------------------

@persistent
def _on_depsgraph_update(_scene, depsgraph):
    """Runs after every scene change and frame change."""
    if not _draw_lists and not _batches:
        return
    _draw_lists.clear()
    changed = {
        update.id.original.data.session_uid for update in depsgraph.updates
        if update.is_updated_geometry and isinstance(update.id, bpy.types.Object)
        and update.id.original.data
    }
    if changed:
        for key in [key for key in _batches if key[0] in changed]:
            del _batches[key]


@persistent
def _on_reload(*_args):
    """Undo, redo and file loading replace the data the cache refers to."""
    _clear_cache()


HANDLERS = (
    (bpy.app.handlers.depsgraph_update_post, _on_depsgraph_update),
    (bpy.app.handlers.frame_change_post, _on_depsgraph_update),
    (bpy.app.handlers.undo_post, _on_reload),
    (bpy.app.handlers.redo_post, _on_reload),
    (bpy.app.handlers.load_pre, _on_reload),
    (bpy.app.handlers.load_post, _on_reload),
)


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def _update_toggle(_self, _context):
    _clear_cache()
    _redraw_viewports()


def _draw_overlay_toggle(self, context):
    """Added to the viewport's Overlays popover, next to Face Orientation."""
    column = self.layout.column()
    column.active = context.space_data.overlay.show_overlays
    column.prop(context.window_manager, "show_slope_overlay")


class VIEW3D_PT_slope_overlay(bpy.types.Panel):
    bl_label = "Slope Overlay"
    bl_idname = "VIEW3D_PT_slope_overlay"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = PANEL_CATEGORY
    bl_order = 3

    def draw(self, context):
        layout = self.layout
        layout.prop(context.window_manager, "show_slope_overlay",
                    text="Show Slopes", icon='OVERLAY', toggle=True)
        if not context.space_data.overlay.show_overlays:
            layout.label(text="Overlays are off in this viewport", icon='INFO')
        draw_settings(layout, _preferences(context))


def register():
    global _draw_handler
    bpy.types.WindowManager.show_slope_overlay = BoolProperty(
        name="Slope Overlay",
        description="Color faces by slope: moderate, steep or wall",
        default=False, update=_update_toggle,
    )
    bpy.utils.register_class(VIEW3D_PT_slope_overlay)
    bpy.types.VIEW3D_PT_overlay_geometry.append(_draw_overlay_toggle)
    for handlers, function in HANDLERS:
        handlers.append(function)
    _draw_handler = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_VIEW')


def unregister():
    global _draw_handler, _shader, _settings_buffer
    bpy.types.SpaceView3D.draw_handler_remove(_draw_handler, 'WINDOW')
    _draw_handler = None
    for handlers, function in HANDLERS:
        handlers.remove(function)
    bpy.types.VIEW3D_PT_overlay_geometry.remove(_draw_overlay_toggle)
    bpy.utils.unregister_class(VIEW3D_PT_slope_overlay)
    _redraw_viewports()
    del bpy.types.WindowManager.show_slope_overlay
    _clear_cache()
    _shader = None
    _settings_buffer = None
