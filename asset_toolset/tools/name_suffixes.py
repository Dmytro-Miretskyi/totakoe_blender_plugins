# SPDX-License-Identifier: GPL-3.0-or-later
"""Engine import suffixes, such as Godot's '-col', that tools can leave out of
the names they make from object names. Shared by the tools, not a tool itself."""

import re

from bpy.props import EnumProperty, StringProperty

ADDON = __package__.rpartition(".")[0]

# Suffixes Godot reads from node names. The ones for animations and materials
# are left out, as object names don't use them.
GODOT = ("-noimp", "-col", "-convcol", "-colonly", "-convcolonly", "-occ", "-occonly",
         "-navmesh", "-rigid", "-vehicle", "-wheel")
UNITY = tuple(f"_LOD{i}" for i in range(8))

PRESETS = {'GODOT': GODOT, 'UNITY': UNITY}

_COPY_NUMBER = re.compile(r"\.\d+$")  # ".001" that Blender adds to duplicates


def _update_settings(_self, context):
    context.preferences.is_dirty = True  # save them with the preferences


class NameSuffixPreferences:
    """Mixed into the add-on preferences."""

    suffix_preset: EnumProperty(
        name="Suffix Set",
        description="Suffixes in object names that are instructions for the engine's importer",
        items=[
            ('GODOT', "Godot", "Node suffixes of the Godot scene importer, such as -col"),
            ('UNITY', "Unity LOD", "Level of detail suffixes, _LOD0 to _LOD7"),
            ('CUSTOM', "Custom", "Your own list of suffixes"),
        ],
        default='GODOT', update=_update_settings,
    )
    suffix_custom: StringProperty(
        name="Suffixes",
        description="Suffixes separated by commas, each with its leading - or _",
        default=", ".join(GODOT), update=_update_settings,
    )


def active_suffixes(context):
    """Suffixes selected in the add-on preferences."""
    prefs = context.preferences.addons[ADDON].preferences
    if prefs.suffix_preset == 'CUSTOM':
        return tuple(s.strip() for s in prefs.suffix_custom.split(",") if s.strip())
    return PRESETS[prefs.suffix_preset]


def split_suffixes(name, suffixes):
    """Take the suffixes off the end of the name, ignoring case. Returns the name
    without them and the removed ones in lower case, last one first. A copy number
    stays: 'Cube-col.001' gives 'Cube.001' and ['-col']."""
    number = _COPY_NUMBER.search(name)
    number = number.group() if number else ""
    base = name[:len(name) - len(number)]
    # Longest first, so that a suffix can't hide a longer one that ends with it.
    ordered = sorted((s.lower() for s in suffixes if s), key=len, reverse=True)
    removed = []
    while True:
        for suffix in ordered:
            # A name that is nothing but a suffix is kept.
            if len(base) > len(suffix) and base.lower().endswith(suffix):
                base = base[:-len(suffix)]
                removed.append(suffix)
                break
        else:
            return base + number, removed


def strip_suffixes(name, suffixes):
    """The name without the suffixes, see split_suffixes()."""
    return split_suffixes(name, suffixes)[0]


def draw_settings(layout, prefs):
    layout.prop(prefs, "suffix_preset")
    if prefs.suffix_preset == 'CUSTOM':
        layout.prop(prefs, "suffix_custom")
    else:
        column = layout.column(align=True)
        suffixes = PRESETS[prefs.suffix_preset]
        for i in range(0, len(suffixes), 6):
            column.label(text="  ".join(suffixes[i:i + 6]))
