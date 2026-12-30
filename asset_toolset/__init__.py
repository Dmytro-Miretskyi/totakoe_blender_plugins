# SPDX-License-Identifier: GPL-3.0-or-later
"""Asset Toolset: a set of tools that can be switched on and off in the
add-on preferences. To add a tool, put its module in `tools`, give it a switch
in `ToolsetPreferences` and list it in `TOOLS`."""

import bpy
from bpy.props import BoolProperty

from .tools import batch_export, mesh_name_sync, name_suffixes, slope_overlay, world_scale_uv

# Preference switch -> tool module.
TOOLS = {
    "use_batch_export": batch_export,
    "use_mesh_name_sync": mesh_name_sync,
    "use_world_scale_uv": world_scale_uv,
    "use_slope_overlay": slope_overlay,
}

_active = []  # switches of the tools that are registered now


def _enable(switch):
    if switch not in _active:
        TOOLS[switch].register()
        _active.append(switch)


def _disable(switch):
    if switch in _active:
        _active.remove(switch)
        TOOLS[switch].unregister()


def _update_tools(prefs, _context):
    for switch in TOOLS:
        if getattr(prefs, switch):
            _enable(switch)
        else:
            _disable(switch)


class ToolsetPreferences(batch_export.BatchExportPreferences,
                         name_suffixes.NameSuffixPreferences,
                         slope_overlay.SlopeOverlayPreferences, bpy.types.AddonPreferences):
    bl_idname = __package__

    use_batch_export: BoolProperty(
        name="Batch Export",
        description="Export each collection or object to its own FBX or glTF file",
        default=True, update=_update_tools,
    )
    use_mesh_name_sync: BoolProperty(
        name="Mesh Name Sync",
        description="Rename mesh data blocks to match their object names",
        default=True, update=_update_tools,
    )
    use_world_scale_uv: BoolProperty(
        name="World Scale UV",
        description="Unwrap selected meshes by seams, axis-aligned and at world scale",
        default=True, update=_update_tools,
    )
    use_slope_overlay: BoolProperty(
        name="Slope Overlay",
        description="Color faces in the viewport by slope: moderate, steep or wall",
        default=True, update=_update_tools,
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="Tools shown in 3D Viewport > Sidebar (N) > Toolset:")
        column = layout.column()
        for switch in TOOLS:
            column.prop(self, switch)

        if self.use_batch_export:
            box = layout.box()
            box.label(text="Batch Export")
            batch_export.draw_settings(box, self)

        if self.use_batch_export or self.use_mesh_name_sync:
            box = layout.box()
            box.label(text="Engine Suffixes (Batch Export, Mesh Name Sync)")
            name_suffixes.draw_settings(box, self)

        if self.use_slope_overlay:
            box = layout.box()
            box.label(text="Slope Overlay")
            slope_overlay.draw_settings(box, self)


def register():
    # The preferences refer to this class, so it is needed even if the tool is off.
    bpy.utils.register_class(batch_export.BatchExportSuffixRule)
    bpy.utils.register_class(ToolsetPreferences)
    prefs = bpy.context.preferences.addons[__package__].preferences
    batch_export.add_default_rules(prefs)
    _update_tools(prefs, None)


def unregister():
    for switch in reversed(list(_active)):
        _disable(switch)
    bpy.utils.unregister_class(ToolsetPreferences)
    bpy.utils.unregister_class(batch_export.BatchExportSuffixRule)
