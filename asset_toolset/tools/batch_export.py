# SPDX-License-Identifier: GPL-3.0-or-later
"""Batch Export: write each collection or each object to its own FBX / glTF file."""

import ast
import os
import re

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       IntProperty, StringProperty)
from bpy.types import Operator, Panel, PropertyGroup
from mathutils import Matrix

from . import PANEL_CATEGORY
from .name_suffixes import active_suffixes, split_suffixes

ADDON = __package__.rpartition(".")[0]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name):
    name = _INVALID_CHARS.sub("_", name).strip(" .")
    return name or "unnamed"


def iter_parents(ob):
    p = ob.parent
    while p is not None:
        yield p
        p = p.parent


def roots_of(objects):
    """Objects in the list whose parent chain contains no other object of the list."""
    objset = set(objects)
    return [o for o in objects if not any(p in objset for p in iter_parents(o))]


def collection_folders(view_layer):
    """Map objects to the relative folder of their collection, nested like the
    collections. Objects that are only in the Scene Collection are left out. For an
    object in several collections the first visible one in Outliner order counts."""
    visible, hidden = {}, {}

    def visit(layer_collection, parent_folder):
        for child in layer_collection.children:
            folder = os.path.join(parent_folder, safe_filename(child.name))
            if not child.exclude:
                found = visible if child.is_visible else hidden
                for ob in child.collection.objects:
                    found.setdefault(ob, folder)
            visit(child, folder)

    visit(view_layer.layer_collection, "")
    return {**hidden, **visible}


def operator_exists(idname):
    module, name = idname.split(".")
    try:
        getattr(getattr(bpy.ops, module), name).get_rna_type()
        return True
    except (KeyError, AttributeError):
        return False


def filter_kwargs(idname, kwargs):
    """Drop arguments the installed exporter version does not know about."""
    module, name = idname.split(".")
    rna = getattr(getattr(bpy.ops, module), name).get_rna_type()
    valid = {p.identifier for p in rna.properties}
    return {k: v for k, v in kwargs.items() if k in valid}


# ---- Operator presets (of the regular exporters and of the batch dialogs) --

# Keys that a preset must never override: the batch exporter controls them.
_PRESET_SKIP = {
    "filepath", "directory", "filename", "files", "filter_glob", "check_existing",
    "use_selection", "use_visible", "use_active_collection",
    "use_active_collection_with_nested", "use_active_scene", "collection",
}

_preset_items_cache = {}


def _preset_files(op_id):
    found = {}
    for d in bpy.utils.preset_paths(f"operator/{op_id}/"):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for f in names:
            if f.lower().endswith(".py"):
                found.setdefault(os.path.splitext(f)[0], os.path.join(d, f))
    return found


def _preset_items(op_id, none_item=("NONE", "Custom (options below)", "Use the options shown below")):
    items = [none_item]
    for key in _preset_files(op_id):
        items.append((key, bpy.path.display_name(key), f"Use the saved preset '{key}'"))
    # Blender needs Python to keep a reference to dynamic enum strings.
    return _preset_items_cache.setdefault((op_id, tuple(items)), items)


def read_preset(op_id, key):
    path = _preset_files(op_id).get(key)
    if not path:
        return {}
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"\s*op\.(\w+)\s*=\s*(.+?)\s*$", line)
            if not m or m.group(1) in _PRESET_SKIP:
                continue
            try:
                out[m.group(1)] = ast.literal_eval(m.group(2))
            except (ValueError, SyntaxError):
                pass
    return out


# --------------------------------------------------------------------------
# Default presets of the batch dialogs (stored in the add-on preferences)
# --------------------------------------------------------------------------

_NO_DEFAULT = ("NONE", "None", "Start with the options that were used last")


def _default_preset_enum(op_id, name_prop, label):
    """Drop-down for a preset name kept in the string property `name_prop`. An enum
    alone would store an index, which changes when presets are added or removed."""
    def items(_self, _context):
        return _preset_items(op_id, _NO_DEFAULT)

    def get(self):
        keys = [item[0] for item in items(self, None)]
        name = getattr(self, name_prop)
        return keys.index(name) if name in keys else 0

    def set(self, index):
        setattr(self, name_prop, items(self, None)[index][0] if index else "")
        bpy.context.preferences.is_dirty = True  # save it with the preferences

    return EnumProperty(
        name=label, items=items, get=get, set=set,
        description="Preset saved in the batch export dialog that is applied when "
                    "the dialog opens",
    )


def _update_rule(_self, context):
    context.preferences.is_dirty = True  # save the rules with the preferences


class BatchExportSuffixRule(PropertyGroup):
    """How the files of objects with a certain name suffix are named."""

    object_suffix: StringProperty(
        name="Object Suffix", update=_update_rule,
        description="The rule applies to objects whose name ends with this, e.g. '-col'. "
                    "It is left out of the file name",
    )
    file_suffix: StringProperty(
        name="File Suffix", update=_update_rule,
        description="Added to the file name instead. Leave empty for the plain name",
    )
    create_copy: BoolProperty(
        name="Create Copy", update=_update_rule,
        description="Export the object a second time, to a file with the copy suffix",
    )
    copy_suffix: StringProperty(
        name="Copy Suffix", update=_update_rule,
        description="Added to the file name of the copy",
    )


# object_suffix, file_suffix, create_copy, copy_suffix
_DEFAULT_RULES = (
    ("-col", "", True, "_col"),
    ("-colonly", "_col", False, ""),
)


def add_default_rules(prefs):
    """Fill in the default rules once, so that deleted ones don't come back."""
    if prefs.export_rules_initialized:
        return
    for object_suffix, file_suffix, create_copy, copy_suffix in _DEFAULT_RULES:
        rule = prefs.export_suffix_rules.add()
        rule.object_suffix = object_suffix
        rule.file_suffix = file_suffix
        rule.create_copy = create_copy
        rule.copy_suffix = copy_suffix
    prefs.export_rules_initialized = True


class PREFERENCES_OT_batch_export_rule_add(Operator):
    """Add a file name rule"""
    bl_idname = "preferences.batch_export_rule_add"
    bl_label = "Add Rule"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        context.preferences.addons[ADDON].preferences.export_suffix_rules.add()
        context.preferences.is_dirty = True
        return {'FINISHED'}


class PREFERENCES_OT_batch_export_rule_remove(Operator):
    """Remove this file name rule"""
    bl_idname = "preferences.batch_export_rule_remove"
    bl_label = "Remove Rule"
    bl_options = {'INTERNAL'}

    index: IntProperty()

    def execute(self, context):
        context.preferences.addons[ADDON].preferences.export_suffix_rules.remove(self.index)
        context.preferences.is_dirty = True
        return {'FINISHED'}


class BatchExportPreferences:
    """Mixed into the add-on preferences."""

    export_suffix_rules: CollectionProperty(type=BatchExportSuffixRule)
    export_rules_initialized: BoolProperty(options={'HIDDEN'})

    export_fbx_preset_name: StringProperty(options={'HIDDEN'})
    export_gltf_preset_name: StringProperty(options={'HIDDEN'})
    export_fbx_preset: _default_preset_enum(
        "export_scene.batch_fbx", "export_fbx_preset_name", "FBX Default Preset")
    export_gltf_preset: _default_preset_enum(
        "export_scene.batch_gltf", "export_gltf_preset_name", "glTF Default Preset")


def draw_settings(layout, prefs):
    for op_id, prop in (("export_scene.batch_fbx", "export_fbx_preset"),
                        ("export_scene.batch_gltf", "export_gltf_preset")):
        layout.prop(prefs, prop)
        name = getattr(prefs, prop + "_name")
        if name and name not in _preset_files(op_id):
            layout.label(text=f"Preset '{name}' no longer exists", icon='ERROR')

    layout.label(text="File Name Rules (Split By Object):")
    column = layout.column(align=True)
    if prefs.export_suffix_rules:
        row = column.row(align=True)
        for text in ("Object Suffix", "File Suffix", "Create Copy", "Copy Suffix"):
            row.label(text=text)
        row.label(text="", icon='BLANK1')
    for i, rule in enumerate(prefs.export_suffix_rules):
        row = column.row(align=True)
        row.prop(rule, "object_suffix", text="")
        row.prop(rule, "file_suffix", text="")
        row.prop(rule, "create_copy", text="Copy", toggle=True)
        sub = row.row(align=True)
        sub.active = rule.create_copy
        sub.prop(rule, "copy_suffix", text="")
        row.operator(PREFERENCES_OT_batch_export_rule_remove.bl_idname,
                     text="", icon='X').index = i
    column.operator(PREFERENCES_OT_batch_export_rule_add.bl_idname, icon='ADD')


# --------------------------------------------------------------------------
# Shared batch logic
# --------------------------------------------------------------------------

class BatchExportBase:
    exporter_idname = ""   # e.g. "export_scene.fbx"
    default_preset_prop = ""  # add-on preference with the name of the default preset

    directory: StringProperty(
        name="Folder", subtype='DIR_PATH',
        description="Folder the files are written to",
    )
    filter_folder: BoolProperty(default=True, options={'HIDDEN'})

    batch_mode: EnumProperty(
        name="Split By",
        items=[
            ('COLLECTION', "Collection", "Export each collection as a separate file"),
            ('OBJECT', "Object", "Export each object as a separate file"),
        ],
        default='COLLECTION',
    )
    collection_scope: EnumProperty(
        name="Collections",
        items=[
            ('TOP_LEVEL', "Top Level",
             "One file per top-level collection, including the objects of its nested collections"),
            ('ALL', "Every Collection",
             "One file per collection at any depth, containing only the objects directly inside it"),
        ],
        default='TOP_LEVEL',
    )
    export_loose: BoolProperty(
        name="Loose Objects File", default=True,
        description="Also export objects sitting directly in the Scene Collection, "
                    "to a file named after the scene",
    )
    include_children: BoolProperty(
        name="Keep Hierarchies", default=True,
        description="Export each top-level object together with its children in one file, "
                    "instead of every object on its own",
    )
    use_collection_folders: BoolProperty(
        name="Collection Folders", default=False,
        description="Put each file in a folder named after the object's collection. "
                    "Nested collections make nested folders. Objects outside of any "
                    "collection go directly to the chosen folder",
    )
    use_file_folders: BoolProperty(
        name="Folder per Object / Collection", default=False,
        description="Make a folder for each exported object or collection, e.g. "
                    "'Cube/Cube.fbx'. Copies made by the File Name Rules go to the same "
                    "folder. With Collection Folders, these folders are made inside the "
                    "collection folders",
    )
    only_selected: BoolProperty(
        name="Selected Only", default=False,
        description="Object mode: only selected objects. "
                    "Collection mode: only collections that contain a selected object",
    )
    skip_hidden: BoolProperty(
        name="Skip Hidden", default=True,
        description="Ignore objects hidden in the viewport. When off, objects hidden with H "
                    "or the monitor icon are temporarily unhidden for the export",
    )
    move_to_origin: BoolProperty(
        name="Move to Origin", default=False,
        description="Object mode: put each exported object at the world origin. "
                    "Collection mode: shift by the collection's Instance Offset "
                    "(Object Properties > Collections). The scene is restored afterwards",
    )
    strip_suffixes: BoolProperty(
        name="Strip Engine Suffixes", default=True,
        description="Leave engine import suffixes out of the file names, so that "
                    "'Cube-col' is saved as 'Cube'. Objects keep their names. "
                    "The suffixes are set in the add-on preferences",
    )
    use_suffix_rules: BoolProperty(
        name="File Name Rules", default=True,
        description="Name files by the suffix of the object, e.g. save 'Cube-col' as both "
                    "'Cube' and 'Cube_col'. The rules are set in the add-on preferences",
    )
    name_prefix: StringProperty(name="Prefix", default="")
    name_suffix: StringProperty(name="Suffix", default="")

    # -- to be provided by subclasses
    def exporter_kwargs(self):
        raise NotImplementedError

    def file_extension(self, kwargs):
        raise NotImplementedError

    def draw_exporter_options(self, layout):
        pass

    def apply_default_preset(self, context):
        """Apply the options of the default preset, except for the folder."""
        prefs = context.preferences.addons[ADDON].preferences
        default = getattr(prefs, self.default_preset_prop)
        if not default:
            return
        op_id = f"export_scene.{self.bl_idname.rpartition('_OT_')[2]}"
        if default not in _preset_files(op_id):
            self.report({'WARNING'}, f"Default preset '{default}' no longer exists")
            return
        for name, value in read_preset(op_id, default).items():
            # Options passed by the caller win; ones left from the last run don't count.
            if name not in self.properties.bl_rna.properties or self.properties.is_property_set(name):
                continue
            try:
                setattr(self, name, value)
            except TypeError:  # e.g. an exporter preset that was deleted
                self.report({'WARNING'}, f"Default preset '{default}': cannot set {name} to {value!r}")

    # -- UI -----------------------------------------------------------------
    def invoke(self, context, event):
        if not self.directory:
            self.directory = os.path.dirname(bpy.data.filepath) or os.path.expanduser("~")
        self.apply_default_preset(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False

        box = layout.box()
        box.label(text="Batch", icon='FILE_FOLDER')
        box.prop(self, "batch_mode")
        if self.batch_mode == 'COLLECTION':
            box.prop(self, "collection_scope")
            box.prop(self, "export_loose")
        else:
            box.prop(self, "include_children")
            box.prop(self, "strip_suffixes")
            box.prop(self, "use_suffix_rules")
            box.prop(self, "use_collection_folders")
        box.prop(self, "use_file_folders",
                 text="Folder per Collection" if self.batch_mode == 'COLLECTION'
                 else "Folder per Object")
        box.prop(self, "only_selected")
        box.prop(self, "skip_hidden")
        box.prop(self, "move_to_origin")
        box.prop(self, "name_prefix")
        box.prop(self, "name_suffix")

        box = layout.box()
        box.label(text="Exporter", icon='EXPORT')
        box.prop(self, "preset")
        if self.preset == 'NONE':
            self.draw_exporter_options(box)

    # -- Gather what goes into which file -----------------------------------
    def _usable(self, context, ob):
        vl_obj = context.view_layer.objects.get(ob.name)
        if vl_obj is None or vl_obj != ob:
            return False  # not in this view layer (excluded collection, other scene...)
        if self.skip_hidden and not ob.visible_get():
            return False
        return True

    def gather_jobs(self, context):
        """Return a list of (file_name, [objects], offset_or_None)."""
        jobs = []
        selected = set(context.selected_objects)

        if self.batch_mode == 'OBJECT':
            pool = context.selected_objects if self.only_selected else context.view_layer.objects
            objs = [o for o in pool if self._usable(context, o)]
            if self.include_children:
                for root in roots_of(objs):
                    members = [root] + [c for c in root.children_recursive if self._usable(context, c)]
                    offset = root.matrix_world.translation.copy() if self.move_to_origin else None
                    jobs.append((root.name, members, offset))
            else:
                for o in objs:
                    offset = o.matrix_world.translation.copy() if self.move_to_origin else None
                    jobs.append((o.name, [o], offset))
            return jobs

        # --- COLLECTION mode
        scene_coll = context.scene.collection
        if self.collection_scope == 'TOP_LEVEL':
            colls = list(scene_coll.children)
            members_of = lambda c: c.all_objects
        else:
            colls, seen, stack = [], set(), list(scene_coll.children)
            while stack:
                c = stack.pop(0)
                if c in seen:
                    continue
                seen.add(c)
                colls.append(c)
                stack.extend(c.children)
            members_of = lambda c: c.objects

        for c in colls:
            objs = [o for o in members_of(c) if self._usable(context, o)]
            if not objs:
                continue
            if self.only_selected and not selected.intersection(objs):
                continue
            offset = c.instance_offset.copy() if self.move_to_origin else None
            jobs.append((c.name, objs, offset))

        if self.export_loose:
            loose = [o for o in scene_coll.objects if self._usable(context, o)]
            if loose and (not self.only_selected or selected.intersection(loose)):
                jobs.append((context.scene.name, loose, None))
        return jobs

    def name_jobs(self, context, jobs):
        """Apply the engine suffix options to the file names. Returns a list of
        (file_name, [objects], offset_or_None, [file_suffixes]), with one file to write
        per file suffix. Names that had no suffix go first: if both 'Cube' and
        'Cube-col' are exported, 'Cube' gets the plain name."""
        suffixes, rules = [], {}
        if self.batch_mode == 'OBJECT':
            if self.strip_suffixes:
                suffixes.extend(active_suffixes(context))
            if self.use_suffix_rules:
                prefs = context.preferences.addons[ADDON].preferences
                for rule in prefs.export_suffix_rules:
                    key = rule.object_suffix.strip().lower()
                    if key:
                        rules.setdefault(key, rule)
                suffixes.extend(rules)

        intact, stripped = [], []
        for name, objs, offset in jobs:
            new_name, removed = split_suffixes(name, suffixes)
            rule = next((rules[s] for s in removed if s in rules), None)
            file_suffixes = [rule.file_suffix if rule else ""]
            if rule and rule.create_copy:
                file_suffixes.append(rule.copy_suffix)
            (stripped if removed else intact).append((new_name, objs, offset, file_suffixes))
        return intact + stripped

    # -- Run ---------------------------------------------------------------
    def _export_one(self, context, path, objs, offset, kwargs):
        vl = context.view_layer
        hidden_state = []
        moved = []
        try:
            if not self.skip_hidden:
                for o in objs:
                    hidden_state.append((o, o.hide_get(), o.hide_viewport, o.hide_select))
                    o.hide_viewport = False
                    o.hide_set(False)
                    o.hide_select = False

            if offset is not None and offset.length_squared > 0.0:
                shift = Matrix.Translation(-offset)
                for o in roots_of(objs):
                    moved.append((o, o.matrix_basis.copy()))
                    o.matrix_world = shift @ o.matrix_world
                vl.update()

            for o in vl.objects:
                o.select_set(False)
            for o in objs:
                try:
                    o.select_set(True)
                except RuntimeError:
                    pass
            selectable = [o for o in objs if o.select_get()]
            if not selectable:
                return "nothing selectable (hidden collection?)"
            vl.objects.active = selectable[0]

            module, name = self.exporter_idname.split(".")
            getattr(getattr(bpy.ops, module), name)(filepath=path, **kwargs)
            skipped = len(objs) - len(selectable)
            return f"{skipped} object(s) could not be selected and were left out" if skipped else None
        finally:
            for o, basis in moved:
                o.matrix_basis = basis
            for o, hide, hide_vp, hide_sel in hidden_state:
                o.hide_viewport = hide_vp
                o.hide_set(hide)
                o.hide_select = hide_sel
            if moved:
                vl.update()

    def execute(self, context):
        if not operator_exists(self.exporter_idname):
            self.report({'ERROR'}, f"Exporter '{self.exporter_idname}' is not available. "
                                   "Enable its add-on in Preferences")
            return {'CANCELLED'}

        directory = bpy.path.abspath(self.directory)
        if not directory:
            self.report({'ERROR'}, "Choose an output folder")
            return {'CANCELLED'}
        os.makedirs(directory, exist_ok=True)

        if context.view_layer.objects.active and context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')

        jobs = self.gather_jobs(context)
        if not jobs:
            self.report({'WARNING'}, "Nothing to export")
            return {'CANCELLED'}
        jobs = self.name_jobs(context, jobs)
        folders = {}
        if self.batch_mode == 'OBJECT' and self.use_collection_folders:
            folders = collection_folders(context.view_layer)

        kwargs = self.exporter_kwargs()
        ext = self.file_extension(kwargs)
        kwargs = filter_kwargs(self.exporter_idname, kwargs)

        vl = context.view_layer
        prev_selected = list(context.selected_objects)
        prev_active = vl.objects.active

        used_paths, written, problems = set(), 0, []
        wm = context.window_manager
        wm.progress_begin(0, len(jobs))
        try:
            for i, (name, objs, offset, file_suffixes) in enumerate(jobs):
                # A hierarchy goes to the folder of its root, the first object.
                folder = os.path.join(directory, folders.get(objs[0], ""))
                base = safe_filename(f"{self.name_prefix}{name}{self.name_suffix}")
                stem, n = base, 1
                while True:
                    # Lower case path -> path. An object and its copy get the same
                    # number, and are one file if their names are equal.
                    paths = {}
                    # Named without the file suffix, so that copies stay together.
                    file_folder = os.path.join(folder, stem) if self.use_file_folders else folder
                    for file_suffix in file_suffixes:
                        file_name = safe_filename(stem + file_suffix)
                        path = os.path.join(file_folder, file_name + ext)
                        paths.setdefault(path.lower(), path)
                    if used_paths.isdisjoint(paths):
                        break
                    stem = f"{base}_{n}"
                    n += 1
                used_paths.update(paths)
                for path in paths.values():
                    try:
                        os.makedirs(os.path.dirname(path), exist_ok=True)
                        note = self._export_one(context, path, objs, offset, kwargs)
                        if note and note.startswith("nothing"):
                            problems.append(f"{name}: {note}")
                        else:
                            written += 1
                            if note:
                                problems.append(f"{name}: {note}")
                    except (RuntimeError, OSError) as exc:
                        problems.append(f"{name}: {exc}")
                wm.progress_update(i + 1)
        finally:
            wm.progress_end()
            for o in vl.objects:
                o.select_set(False)
            for o in prev_selected:
                try:
                    o.select_set(True)
                except (RuntimeError, ReferenceError):
                    pass
            vl.objects.active = prev_active

        for p in problems:
            print("Batch export:", p)
        if problems:
            self.report({'WARNING'}, f"Exported {written} file(s) to {directory}; "
                                     f"{len(problems)} problem(s), see the system console")
        else:
            self.report({'INFO'}, f"Exported {written} file(s) to {directory}")
        return {'FINISHED'}


_AXES = [(a, a, "") for a in ('X', 'Y', 'Z', '-X', '-Y', '-Z')]


# --------------------------------------------------------------------------
# FBX
# --------------------------------------------------------------------------

def _fbx_presets(self, context):
    return _preset_items("export_scene.fbx")


class EXPORT_SCENE_OT_batch_fbx(BatchExportBase, Operator):
    """Export each collection or each object to its own FBX file"""
    bl_idname = "export_scene.batch_fbx"
    bl_label = "Batch Export FBX"
    bl_options = {'PRESET'}
    exporter_idname = "export_scene.fbx"
    default_preset_prop = "export_fbx_preset_name"

    preset: EnumProperty(name="Preset", items=_fbx_presets,
                         description="Use a preset saved in the regular FBX exporter")

    fbx_scale: FloatProperty(name="Scale", default=1.0, min=0.001, max=1000.0)
    fbx_apply_scale_options: EnumProperty(
        name="Apply Scalings",
        items=[('FBX_SCALE_NONE', "All Local", ""),
               ('FBX_SCALE_UNITS', "FBX Units Scale", ""),
               ('FBX_SCALE_CUSTOM', "FBX Custom Scale", ""),
               ('FBX_SCALE_ALL', "FBX All", "")],
        default='FBX_SCALE_NONE',
    )
    fbx_axis_forward: EnumProperty(name="Forward", items=_AXES, default='-Z')
    fbx_axis_up: EnumProperty(name="Up", items=_AXES, default='Y')
    fbx_apply_modifiers: BoolProperty(name="Apply Modifiers", default=True)
    fbx_smoothing: EnumProperty(
        name="Smoothing",
        items=[('OFF', "Normals Only", ""), ('FACE', "Face", ""), ('EDGE', "Edge", "")],
        default='FACE',
    )
    fbx_add_leaf_bones: BoolProperty(name="Add Leaf Bones", default=False)
    fbx_bake_anim: BoolProperty(name="Bake Animation", default=True)
    fbx_embed_textures: BoolProperty(name="Embed Textures", default=False)

    def draw_exporter_options(self, layout):
        for p in ("fbx_scale", "fbx_apply_scale_options", "fbx_axis_forward", "fbx_axis_up",
                  "fbx_apply_modifiers", "fbx_smoothing", "fbx_add_leaf_bones",
                  "fbx_bake_anim", "fbx_embed_textures"):
            layout.prop(self, p)
        if self.fbx_axis_forward[-1] == self.fbx_axis_up[-1]:
            layout.label(text="Forward and Up must use different axes", icon='ERROR')

    def exporter_kwargs(self):
        if self.preset != 'NONE':
            kw = read_preset("export_scene.fbx", self.preset)
        else:
            kw = dict(
                global_scale=self.fbx_scale,
                apply_scale_options=self.fbx_apply_scale_options,
                axis_forward=self.fbx_axis_forward,
                axis_up=self.fbx_axis_up,
                use_mesh_modifiers=self.fbx_apply_modifiers,
                mesh_smooth_type=self.fbx_smoothing,
                add_leaf_bones=self.fbx_add_leaf_bones,
                bake_anim=self.fbx_bake_anim,
                path_mode='COPY' if self.fbx_embed_textures else 'AUTO',
                embed_textures=self.fbx_embed_textures,
            )
        kw.update(use_selection=True, use_visible=False, use_active_collection=False,
                  check_existing=False)
        return kw

    def file_extension(self, kwargs):
        return ".fbx"


# --------------------------------------------------------------------------
# glTF / GLB
# --------------------------------------------------------------------------

def _gltf_presets(self, context):
    return _preset_items("export_scene.gltf")


class EXPORT_SCENE_OT_batch_gltf(BatchExportBase, Operator):
    """Export each collection or each object to its own glTF / GLB file"""
    bl_idname = "export_scene.batch_gltf"
    bl_label = "Batch Export glTF 2.0"
    bl_options = {'PRESET'}
    exporter_idname = "export_scene.gltf"
    default_preset_prop = "export_gltf_preset_name"

    preset: EnumProperty(name="Preset", items=_gltf_presets,
                         description="Use a preset saved in the regular glTF exporter")

    gltf_format: EnumProperty(
        name="Format",
        items=[('GLB', "glTF Binary (.glb)", "Single binary file"),
               ('GLTF_SEPARATE', "glTF Separate (.gltf + .bin + textures)", "")],
        default='GLB',
    )
    gltf_yup: BoolProperty(name="+Y Up", default=True)
    gltf_apply_modifiers: BoolProperty(name="Apply Modifiers", default=True)
    gltf_materials: EnumProperty(
        name="Materials",
        items=[('EXPORT', "Export", ""), ('PLACEHOLDER', "Placeholder", ""), ('NONE', "No Export", "")],
        default='EXPORT',
    )
    gltf_animations: BoolProperty(name="Animations", default=True)
    gltf_draco: BoolProperty(name="Draco Compression", default=False)

    def draw_exporter_options(self, layout):
        for p in ("gltf_format", "gltf_yup", "gltf_apply_modifiers", "gltf_materials",
                  "gltf_animations", "gltf_draco"):
            layout.prop(self, p)

    def exporter_kwargs(self):
        if self.preset != 'NONE':
            kw = read_preset("export_scene.gltf", self.preset)
        else:
            kw = dict(
                export_format=self.gltf_format,
                export_yup=self.gltf_yup,
                export_apply=self.gltf_apply_modifiers,
                export_materials=self.gltf_materials,
                export_animations=self.gltf_animations,
                export_draco_mesh_compression_enable=self.gltf_draco,
            )
        kw.update(use_selection=True, use_visible=False, use_active_collection=False,
                  check_existing=False)
        return kw

    def file_extension(self, kwargs):
        return ".glb" if kwargs.get("export_format", "GLB") == 'GLB' else ".gltf"


# --------------------------------------------------------------------------
# Panel and registration
# --------------------------------------------------------------------------

class VIEW3D_PT_batch_export(Panel):
    bl_label = "Batch Export"
    bl_idname = "VIEW3D_PT_batch_export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = PANEL_CATEGORY
    bl_order = 0

    def draw(self, context):
        col = self.layout.column(align=True)
        col.operator(EXPORT_SCENE_OT_batch_fbx.bl_idname, icon='EXPORT')
        col.operator(EXPORT_SCENE_OT_batch_gltf.bl_idname, icon='EXPORT')


# BatchExportSuffixRule is registered together with the add-on preferences.
classes = (PREFERENCES_OT_batch_export_rule_add, PREFERENCES_OT_batch_export_rule_remove,
           EXPORT_SCENE_OT_batch_fbx, EXPORT_SCENE_OT_batch_gltf, VIEW3D_PT_batch_export)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
