# Totakoe Toolset

One Blender extension (4.3 or newer) with all Totakoe tools. They live in
**3D Viewport > Sidebar (N) > Totakoe**:

- **Batch Export**: each collection or object to its own FBX or glTF file.
- **Mesh Name Sync**: rename mesh data blocks to match their object names.
- **World Scale UV**: unwrap by seams, axis-aligned and at world scale.

## Install

1. Remove the old separate add-ons, if they are installed.
2. **Edit > Preferences > Add-ons > ▾ > Install from Disk...** and pick
   `dist/totakoe_toolset-<version>.zip`, or drag the zip into Blender.

Switch single tools on and off in **Preferences > Add-ons > Totakoe Toolset**.

## Build

Raise `version` in `totakoe_toolset/blender_manifest.toml`, create the `dist`
folder if it is missing, then run:

```
blender --command extension build --source-dir totakoe_toolset --output-dir dist
```
