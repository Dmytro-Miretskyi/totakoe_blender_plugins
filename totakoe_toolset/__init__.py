# SPDX-License-Identifier: GPL-3.0-or-later
"""Totakoe Toolset: a set of tools that can be switched on and off in the
add-on preferences. To add a tool, put its module in `tools`, give it a switch
in `ToolsetPreferences` and list it in `TOOLS`."""

import bpy
from bpy.props import BoolProperty

from .tools import batch_export, mesh_name_sync, world_scale_uv

# Preference switch -> tool module.
TOOLS = {
    "use_batch_export": batch_export,
    "use_mesh_name_sync": mesh_name_sync,
    "use_world_scale_uv": world_scale_uv,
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


class ToolsetPreferences(bpy.types.AddonPreferences):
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

    def draw(self, _context):
        layout = self.layout
        layout.label(text="Tools shown in 3D Viewport > Sidebar (N) > Totakoe:")
        column = layout.column()
        for switch in TOOLS:
            column.prop(self, switch)


def register():
    bpy.utils.register_class(ToolsetPreferences)
    _update_tools(bpy.context.preferences.addons[__package__].preferences, None)


def unregister():
    for switch in reversed(list(_active)):
        _disable(switch)
    bpy.utils.unregister_class(ToolsetPreferences)
