# SPDX-License-Identifier: GPL-3.0-or-later
"""Mesh Name Sync: rename mesh data blocks to match their object names."""

import bpy

from . import PANEL_CATEGORY
from .name_suffixes import active_suffixes, strip_suffixes


def _target_name(obj_name, prefix, separator, suffixes=()):
    """Name the mesh should get: '<prefix><separator><object name>', or just the
    object name when the prefix is empty. The suffixes are left out."""
    obj_name = strip_suffixes(obj_name, suffixes)
    return f"{prefix}{separator}{obj_name}" if prefix else obj_name


def _is_editable(mesh):
    """Linked (library) meshes can't be renamed."""
    return mesh.library is None


class OBJECT_OT_sync_mesh_names(bpy.types.Operator):
    """Rename each mesh data block to the name of the object that uses it"""
    bl_idname = "object.sync_mesh_names"
    bl_label = "Sync Mesh Names to Objects"
    bl_options = {'REGISTER', 'UNDO'}

    selected_only: bpy.props.BoolProperty(
        name="Selected Only",
        description="Only process selected objects (otherwise every mesh object in the file)",
        default=False,
    )
    rename_shared: bpy.props.BoolProperty(
        name="Rename Shared Meshes",
        description=(
            "If several objects share one mesh, rename it after the first object "
            "(alphabetically). Otherwise shared meshes are skipped"
        ),
        default=False,
    )
    prefix: bpy.props.StringProperty(
        name="Prefix",
        description="Text added before the object name (leave empty for no prefix)",
        default="mesh",
    )
    separator: bpy.props.StringProperty(
        name="Separator",
        description="Text placed between the prefix and the object name",
        default="_",
    )
    strip_suffixes: bpy.props.BoolProperty(
        name="Strip Engine Suffixes",
        description=(
            "Leave engine import suffixes out of the mesh name, so that 'Cube-col' gives "
            "'mesh_Cube'. The suffixes are set in the add-on preferences"
        ),
        default=True,
    )

    def execute(self, context):
        objects = context.selected_objects if self.selected_only else bpy.data.objects
        mesh_objects = sorted(
            (o for o in objects if o.type == 'MESH' and o.data is not None),
            key=lambda o: o.name,
        )

        suffixes = active_suffixes(context) if self.strip_suffixes else ()

        # mesh -> target object name (one target per mesh)
        targets = {}
        stripped = set()  # meshes whose object name had a suffix
        skipped_shared = 0
        skipped_linked = 0
        for obj in mesh_objects:
            mesh = obj.data
            if mesh in targets:
                continue
            if not _is_editable(mesh):
                skipped_linked += 1
                continue
            if mesh.users > 1 and not self.rename_shared:
                # users can include fake user; count real object users
                obj_users = sum(1 for o in bpy.data.objects if o.data == mesh)
                if obj_users > 1:
                    skipped_shared += 1
                    continue
            targets[mesh] = _target_name(obj.name, self.prefix, self.separator, suffixes)
            if strip_suffixes(obj.name, suffixes) != obj.name:
                stripped.add(mesh)

        # Stripped names go last: if there are both 'Cube' and 'Cube-col', the
        # mesh of 'Cube' gets the plain name.
        to_rename = {m: targets[m] for m in sorted(targets, key=lambda m: m in stripped)
                     if m.name != targets[m]}

        # Pass 1: move every mesh we're renaming to a temporary unique name,
        # so names that are currently "taken" by one of them become free
        # (handles swaps like A<->B without getting .001 suffixes).
        for i, mesh in enumerate(to_rename):
            mesh.name = f"__mesh_name_sync_tmp_{i}__"

        # Pass 2: assign the final names.
        renamed = 0
        conflicts = 0
        for mesh, name in to_rename.items():
            mesh.name = name
            renamed += 1
            if mesh.name != name:
                # Name is held by some other mesh we're not touching;
                # Blender added a suffix like ".001".
                conflicts += 1

        msg = f"Renamed {renamed} mesh(es)"
        extras = []
        if conflicts:
            extras.append(f"{conflicts} got a suffix (name used by another mesh)")
        if skipped_shared:
            extras.append(f"{skipped_shared} shared skipped")
        if skipped_linked:
            extras.append(f"{skipped_linked} linked skipped")
        if extras:
            msg += " — " + ", ".join(extras)
        self.report({'WARNING'} if conflicts else {'INFO'}, msg)
        return {'FINISHED'}


class VIEW3D_PT_mesh_name_sync(bpy.types.Panel):
    bl_label = "Mesh Name Sync"
    bl_idname = "VIEW3D_PT_mesh_name_sync"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = PANEL_CATEGORY
    bl_order = 1

    def draw(self, context):
        layout = self.layout
        settings = context.scene.mesh_name_sync

        col = layout.column(align=True)
        col.prop(settings, "prefix")
        col.prop(settings, "separator")
        layout.prop(settings, "strip_suffixes")
        suffixes = active_suffixes(context) if settings.strip_suffixes else ()
        source = "Cube" + (suffixes[0] if suffixes else "")
        example = _target_name(source, settings.prefix, settings.separator, suffixes)
        layout.label(text=f"Example: {source} > {example}", icon='INFO')

        col = layout.column(align=True)
        op = col.operator(OBJECT_OT_sync_mesh_names.bl_idname,
                          text="Sync All Mesh Names", icon='MESH_DATA')
        op.selected_only = False
        op.prefix = settings.prefix
        op.separator = settings.separator
        op.strip_suffixes = settings.strip_suffixes

        op = col.operator(OBJECT_OT_sync_mesh_names.bl_idname,
                          text="Sync Selected", icon='RESTRICT_SELECT_OFF')
        op.selected_only = True
        op.prefix = settings.prefix
        op.separator = settings.separator
        op.strip_suffixes = settings.strip_suffixes

        obj = context.active_object
        if obj and obj.type == 'MESH' and obj.data:
            box = layout.box()
            box.label(text=f"Object: {obj.name}", icon='OBJECT_DATA')
            expected = _target_name(obj.name, settings.prefix, settings.separator, suffixes)
            match = obj.data.name == expected
            box.label(text=f"Mesh: {obj.data.name}",
                      icon='CHECKMARK' if match else 'ERROR')


class MeshNameSyncSettings(bpy.types.PropertyGroup):
    prefix: bpy.props.StringProperty(
        name="Prefix",
        description="Text added before the object name (leave empty for no prefix)",
        default="mesh",
    )
    separator: bpy.props.StringProperty(
        name="Separator",
        description="Text placed between the prefix and the object name",
        default="_",
    )
    strip_suffixes: bpy.props.BoolProperty(
        name="Strip Engine Suffixes",
        description=(
            "Leave engine import suffixes out of the mesh name, so that 'Cube-col' gives "
            "'mesh_Cube'. The suffixes are set in the add-on preferences"
        ),
        default=True,
    )


classes = (MeshNameSyncSettings, OBJECT_OT_sync_mesh_names, VIEW3D_PT_mesh_name_sync)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.mesh_name_sync = bpy.props.PointerProperty(type=MeshNameSyncSettings)


def unregister():
    del bpy.types.Scene.mesh_name_sync
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
