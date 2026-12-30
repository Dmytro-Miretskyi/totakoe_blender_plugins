# Asset Toolset

A Blender extension with tools for preparing and exporting game-ready assets.
All tools are in **3D Viewport > Sidebar (N) > Toolset**. Requires Blender 4.3
or newer.

## Tools

### Batch Export

Exports many FBX or glTF / GLB files in one go. Click **Batch Export FBX** or
**Batch Export glTF 2.0**, choose a folder and set the options in the file
dialog:

- **Split By**: one file per collection or one file per object. Files are named
  after the collection or object, with an optional prefix and suffix.
- **Collections**: top-level collections with everything nested in them, or
  every collection separately.
- **Loose Objects File**: also export objects that are not in any collection, to
  a file named after the scene.
- **Keep Hierarchies**: export a parent and its children in one file.
- **Strip Engine Suffixes**: when splitting by object, leave
  [engine suffixes](#engine-suffixes) out of the file names, so `Cube-colonly`
  is saved as `Cube.fbx`. If `Cube` is exported too, it gets the plain name and
  the other file becomes `Cube_1.fbx`. Objects inside the files keep their names.
- **File Name Rules**: when splitting by object, name files by the suffix of the
  object, see [below](#file-name-rules).
- **Collection Folders**: when splitting by object, put each file in a folder
  named after the object's collection. Nested collections make nested folders.
  Objects outside of any collection go directly to the chosen folder, and an
  object in several collections is exported once, to the first visible one.
- **Folder per Object** / **Folder per Collection** (depends on **Split By**):
  make a folder for each exported object or collection, e.g. `Cube/Cube.fbx`.
  With **Collection Folders**, these folders are made inside the collection
  folders.
- **Selected Only** and **Skip Hidden**: limit what is exported.
- **Move to Origin**: place each object at the world origin, or shift each
  collection by its instance offset. The scene is restored afterwards.
- **Preset**: use a preset saved in Blender's regular FBX or glTF exporter, or
  set the most common exporter options directly.

All options of the dialog can be saved with the preset menu at its top. One of
these presets can be made the default for FBX and one for glTF in
**Preferences > Add-ons > Asset Toolset**. It is applied each time the dialog
opens, except for the folder. Without a default, the options used last are kept.

#### File name rules

Rules choose the file names for objects with a certain name suffix, and can
export the object to a second file. Edit them in **Preferences > Add-ons > Asset
Toolset**. The default rules are:

| Object Suffix | File Suffix | Create Copy | Copy Suffix | `Cube` + suffix is saved as |
| ------------- | ----------- | ----------- | ----------- | --------------------------- |
| `-col`        |             | yes         | `_col`      | `Cube.fbx`, `Cube_col.fbx`  |
| `-colonly`    | `_col`      | no          |             | `Cube_col.fbx`              |

Objects without a matching rule are named as usual. The object suffix is always
left out of the file name, even with **Strip Engine Suffixes** off. Both files
have the same content, and objects inside them keep their names. With **Keep
Hierarchies**, the name of the top-level object counts.

If a name is taken, the file and its copy get the same number: with a separate
`Cube` in the scene, `Cube-col` gives `Cube_1.fbx` and `Cube_1_col.fbx`.

With **Folder per Object**, the folder is named without the file or copy suffix,
so all files of an object stay together: `Cube-col` gives `Cube/Cube.fbx` and
`Cube/Cube_col.fbx`, and `Cube-colonly` gives `Cube/Cube_col.fbx`.

### Mesh Name Sync

Renames mesh data blocks after the objects that use them, for example `Cube` to
`mesh_Cube`. The prefix and separator are configurable; leave the prefix empty
to use the object name alone. With **Strip Engine Suffixes** on,
[engine suffixes](#engine-suffixes) are left out: `Cube-colonly` gives
`mesh_Cube`.

**Sync All Mesh Names** processes every mesh object in the file, **Sync
Selected** only the selected ones. Linked meshes are skipped. So are meshes
shared by several objects, unless **Rename Shared Meshes** is on in the
operator's redo panel.

### World Scale UV

Unwraps the selected meshes along their seams, aligns the UV islands to the 3D
axes and scales them to real-world size, so texture density is the same on
every object.

- **Method**: Angle Based, Conformal or Minimum Stretch.
- **UV Map**: index of the UV map to write. It is created if missing and
  overwritten if it exists.
- **Meters per UV Tile**: world size covered by the 0..1 UV range.
- **Axes**: align islands to the world axes or to each object's own axes.
- **Island Spacing**: gap between islands, in UV units.

Islands keep their real scale, so they can extend beyond the 0..1 range. Use
the result with tiling textures.

### Slope Overlay

Colors faces in the viewport by their angle to the ground, similar to Blender's
Face Orientation overlay. Materials, meshes and renders are not affected.

| Class    | Default angle  | Default color |
| -------- | -------------- | ------------- |
| Moderate | below 35°      | green         |
| Steep    | 35° up to 45°  | orange        |
| Wall     | 45° and above  | red           |

Turn it on with **Show Slopes** in the Toolset tab or **Slope Overlay** in the
viewport's **Overlays** menu. The angles, colors and opacity are set in the
add-on preferences and can also be changed in the Toolset tab; they apply to all
files.

The angle is measured in world space, with object transforms and modifiers
applied. Faces that point down, such as ceilings, count as walls.

## Engine suffixes

Some engines read import instructions from the end of object names, for example
`-col` in Godot. Batch Export and Mesh Name Sync can leave them out of the names
they create. Choose the set in **Preferences > Add-ons > Asset Toolset**:

- **Godot** (default): `-noimp`, `-col`, `-convcol`, `-colonly`, `-convcolonly`,
  `-occ`, `-occonly`, `-navmesh`, `-rigid`, `-vehicle`, `-wheel`
- **Unity LOD**: `_LOD0` to `_LOD7`
- **Custom**: your own list, separated by commas

Upper and lower case are treated the same. Blender's copy numbers are kept:
`Cube-col.001` becomes `Cube.001`.

## Install

In Blender, open **Edit > Preferences > Add-ons > ▾ > Install from Disk...** and
pick `asset_toolset-<version>.zip`, or drag the zip into the Blender window.

To switch single tools on or off, use the checkboxes in **Preferences >
Add-ons > Asset Toolset**.

## Build

Double-click `build.bat`. It shows the newest Blender found in Program Files:
press Enter to use it, or enter the path of another `blender.exe`. The result is
`dist/asset_toolset-<version>.zip`.

The version number is set in `asset_toolset/blender_manifest.toml`.

## License

GPL-3.0-or-later
