# SPDX-License-Identifier: GPL-3.0-or-later
"""World Scale UV: unwrap selected meshes along their seams, orient the islands
to the 3D axes and scale them to real-world size."""

import bpy
import numpy as np
from bpy.props import EnumProperty, FloatProperty, IntProperty, PointerProperty

from . import PANEL_CATEGORY

MAX_UV_MAPS = 8  # Blender's limit per mesh

# An island counts as horizontal (no usable Z direction) below this
# area-weighted mean of sin^2(slope).
FLAT_LIMIT = 0.01

# Faces of similar slope form one surface. The largest one decides whether the
# island is horizontal if it covers at least this share of the island's area.
SLOPE_STEP = 5.0  # degrees
DOMINANT_SHARE = 0.25

# Edges this close to a target direction set the island's angle, if they make up
# at least EDGE_SHARE of all edges (weighted by length and face area).
EDGE_TOLERANCE = 2.0  # degrees
EDGE_SHARE = 0.2


# ---------------------------------------------------------------------------
# UV math (plain numpy)
# ---------------------------------------------------------------------------

def find_islands(loop_uv, loop_vert, loop_edge, poly_start, poly_total, edge_seam):
    """Return (island index of every polygon, number of islands).

    Polygons are connected when they share a non-seam edge whose UVs coincide.
    """
    poly_count = len(poly_start)
    loop_count = len(loop_vert)
    loop_poly = np.repeat(np.arange(poly_count), poly_total)

    next_loop = np.arange(1, loop_count + 1)
    next_loop[poly_start + poly_total - 1] = poly_start

    # UVs at both ends of each loop's edge, ordered by vertex index so that
    # neighbouring polygons (which walk the edge in opposite ways) compare equal.
    this = np.arange(loop_count)
    swap = loop_vert > loop_vert[next_loop]
    first = np.where(swap, next_loop, this)
    second = np.where(swap, this, next_loop)
    edge_uv = np.hstack((loop_uv[first], loop_uv[second]))

    order = np.argsort(loop_edge, kind="stable")
    a, b = order[:-1], order[1:]
    linked = (
        (loop_edge[a] == loop_edge[b])
        & ~edge_seam[loop_edge[a]]
        & (np.abs(edge_uv[a] - edge_uv[b]).max(axis=1) < 1e-5)
    )

    parent = list(range(poly_count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for p, q in zip(loop_poly[a[linked]].tolist(), loop_poly[b[linked]].tolist()):
        p, q = root(p), root(q)
        if p != q:
            parent[q] = p

    roots = np.array([root(i) for i in range(poly_count)])
    unique, island = np.unique(roots, return_inverse=True)
    return island.reshape(-1), len(unique)


def is_mostly_flat(tri_island, count, area, slope_sq):
    """Return a bool per island: is its dominant surface horizontal?

    Bevels spread over many slopes, so they rarely outweigh a flat face.
    slope_sq: sin^2 of every triangle's slope.
    """
    bins = int(round(90.0 / SLOPE_STEP)) + 1
    slope = np.degrees(np.arcsin(np.sqrt(np.clip(slope_sq, 0.0, 1.0))))
    index = tri_island * bins + np.rint(slope / SLOPE_STEP).astype(np.intp)

    def histogram(weights):
        # Add the neighbouring bins, so a surface on a bin border isn't split.
        h = np.bincount(index, weights=weights, minlength=count * bins)
        h = np.pad(h.reshape(count, bins), ((0, 0), (1, 1)))
        return h[:, :-2] + h[:, 1:-1] + h[:, 2:]

    areas = histogram(area)
    best = areas.argmax(axis=1)
    island = np.arange(count)
    best_area = areas[island, best]
    best_slope = histogram(area * slope_sq)[island, best]
    return (
        (best_area >= DOMINANT_SHARE * np.bincount(tri_island, area, count))
        & (best_slope <= FLAT_LIMIT * best_area)
    )


def edge_signal(loop_uv, loop_co, loop_island, count, poly_start, poly_total,
                poly_normal, axes, use_z):
    """Return (squared U direction per island, bool array of usable islands).

    Edges that run along a target direction vote for the island's angle,
    weighted by their length and the area of their face, so long edges of large
    faces win over bevels. poly_normal has the length of twice the face's area.
    """
    next_loop = np.arange(1, len(loop_uv) + 1)
    next_loop[poly_start + poly_total - 1] = poly_start
    edge = loop_co[next_loop] - loop_co
    length = np.linalg.norm(edge, axis=1)
    edge = edge / np.maximum(length, 1e-20)[:, None]
    uv = loop_uv[next_loop] - loop_uv
    uv = uv[:, 0] + 1j * uv[:, 1]
    uv_length = np.abs(uv)
    uv = uv / np.maximum(uv_length, 1e-20)

    axis_x, axis_y, axis_z = axes
    size = np.linalg.norm(poly_normal, axis=1)
    normal = poly_normal / np.maximum(size, 1e-30)[:, None]
    level = np.cross(axis_z, normal)
    slope_sq = (level * level).sum(axis=1)
    level = level / np.maximum(np.sqrt(slope_sq), 1e-20)[:, None]
    uphill = np.cross(normal, level)

    # Upright islands: level edges go on U, uphill ones on V.
    # Horizontal islands: X on U, Y on V.
    loop_use_z = use_z[loop_island]
    on_u = np.where(loop_use_z[:, None], np.repeat(level, poly_total, axis=0), axis_x)
    on_v = np.where(loop_use_z[:, None], np.repeat(uphill, poly_total, axis=0), axis_y)
    limit = np.cos(np.radians(EDGE_TOLERANCE))
    along_u = np.abs((edge * on_u).sum(axis=1)) > limit
    along_v = np.abs((edge * on_v).sum(axis=1)) > limit

    # Faces that suit the island's rule badly have an unreliable target.
    face_slope = np.repeat(slope_sq, poly_total)
    weight = length * np.repeat(size, poly_total)
    weight = weight * np.where(loop_use_z, face_slope, 1.0 - face_slope)
    weight = np.where(uv_length > 1e-12, weight, 0.0)

    def total(values):
        return np.bincount(loop_island, weights=values, minlength=count)

    vote = weight * uv**2 * (along_u.astype(float) - along_v)
    signal = total(vote.real) + 1j * total(vote.imag)
    voted = total(weight * (along_u | along_v))
    # The second test rejects votes that contradict each other.
    usable = (voted > EDGE_SHARE * total(weight)) & (np.abs(signal) > 0.5 * voted)
    return signal, usable


def orient_and_scale(loop_uv, loop_co, loop_island, count, poly_start, poly_total,
                     tri_loops, axes, tile_size):
    """Rotate each island to the 3D axes and scale it to world size.

    loop_co: (L, 3) position of every face corner in metres.
    axes:    3x3, rows are the X, Y, Z directions to align to.
    Returns (new UVs, bool array of islands that have no usable area).
    """
    tri_island = loop_island[tri_loops[:, 0]]
    tri_uv = loop_uv[tri_loops]
    tri_co = loop_co[tri_loops]

    e1, e2 = tri_co[:, 1] - tri_co[:, 0], tri_co[:, 2] - tri_co[:, 0]
    d1, d2 = tri_uv[:, 1] - tri_uv[:, 0], tri_uv[:, 2] - tri_uv[:, 0]
    normal = np.cross(e1, e2)
    normal_sq = np.maximum((normal * normal).sum(axis=1), 1e-30)
    normal_len = np.sqrt(normal_sq)
    area = normal_len * 0.5
    uv_area = np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) * 0.5

    def total(values):
        if np.iscomplexobj(values):
            return total(values.real) + 1j * total(values.imag)
        return np.bincount(tri_island, weights=values, minlength=count)

    def project(axis):
        """UV direction (unit complex number) of a 3D axis on every triangle,
        and how much of that axis lies in the triangle's plane (0..1)."""
        a = (np.cross(axis, e2) * normal).sum(axis=1) / normal_sq
        b = (np.cross(e1, axis) * normal).sum(axis=1) / normal_sq
        uv = a[:, None] * d1 + b[:, None] * d2
        direction = uv[:, 0] + 1j * uv[:, 1]
        length = np.abs(direction)
        direction = np.where(length > 1e-20, direction / np.maximum(length, 1e-20), 0)
        dot = (normal @ axis) / normal_len
        return direction, np.sqrt(np.clip(1.0 - dot * dot, 0.0, 1.0))

    axis_x, axis_y, axis_z = axes
    x_dir, x_amount = project(axis_x)
    y_dir, y_amount = project(axis_y)
    z_dir, z_amount = project(axis_z)

    # Squaring a direction doubles its angle, so opposite directions add up
    # instead of cancelling out (e.g. a strip that wraps around a box).
    # A direction that belongs on V is 90 degrees from U: its square is negated.
    level = np.cross(axis_z, normal / normal_len[:, None])
    a = (np.cross(level, e2) * normal).sum(axis=1) / normal_sq
    b = (np.cross(e1, level) * normal).sum(axis=1) / normal_sq
    level_uv = a[:, None] * d1 + b[:, None] * d2
    level_dir = level_uv[:, 0] + 1j * level_uv[:, 1]
    level_dir = level_dir / np.maximum(np.abs(level_dir), 1e-20)

    upright = total(area * z_amount**2 * (level_dir**2 - z_dir**2)) * 0.5
    flat = total(area * ((x_amount * x_dir) ** 2 - (y_amount * y_dir) ** 2)) * 0.5

    area_sum = total(area)
    uv_area_sum = total(uv_area)
    use_z = (
        (np.abs(upright) > FLAT_LIMIT * area_sum)
        & ~is_mostly_flat(tri_island, count, area, z_amount**2)
    )

    # Straight edges give the exact angle; without them use the face average.
    poly_count = len(poly_start)
    tri_poly = np.repeat(np.arange(poly_count), poly_total)[tri_loops[:, 0]]
    poly_normal = np.column_stack([
        np.bincount(tri_poly, weights=normal[:, i], minlength=poly_count) for i in range(3)
    ])
    edges, use_edges = edge_signal(
        loop_uv, loop_co, loop_island, count, poly_start, poly_total,
        poly_normal, axes, use_z
    )
    signal = np.where(use_edges, edges, np.where(use_z, upright, flat))
    rotation = np.exp(-0.5j * np.angle(signal))

    # The angle is known up to 180 degrees: prefer +Z up, else +X (+Y) right.
    up = (total(area * z_amount * z_dir) * rotation).imag
    right_x = (total(area * x_amount * x_dir) * rotation).real
    right_y = (total(area * y_amount * y_dir) * rotation).real
    tiny = 1e-3 * area_sum
    right = np.where(np.abs(right_x) > tiny, right_x, right_y)
    sign = np.where(use_z & (np.abs(up) > tiny), up, right)
    rotation = np.where(sign < 0, -rotation, rotation)

    failed = (uv_area_sum < 1e-14) | (area_sum < 1e-14)
    scale = np.sqrt(area_sum / np.where(failed, 1.0, uv_area_sum)) / tile_size
    transform = np.where(failed, 1.0, rotation * scale)

    result = (loop_uv[:, 0] + 1j * loop_uv[:, 1]) * transform[loop_island]
    return np.column_stack((result.real, result.imag)), failed


def lay_out(loop_uv, loop_island, count, spacing):
    """Place islands in rows from (0, 0) without rotating or scaling them."""
    low = np.full((count, 2), np.inf)
    high = np.full((count, 2), -np.inf)
    np.minimum.at(low, loop_island, loop_uv)
    np.maximum.at(high, loop_island, loop_uv)
    size = high - low

    padded = size + spacing
    row_width = max(padded[:, 0].max(), np.sqrt((padded[:, 0] * padded[:, 1]).sum()) * 1.1)

    position = np.zeros((count, 2))
    x = y = row_height = 0.0
    for i in np.argsort(-size[:, 1], kind="stable"):
        width, height = padded[i]
        if x > 0.0 and x + width > row_width * (1.0 + 1e-6):
            x = 0.0
            y += row_height
            row_height = 0.0
        position[i] = x, y
        x += width
        row_height = max(row_height, height)

    return loop_uv + (position - low)[loop_island]


# ---------------------------------------------------------------------------
# Blender side
# ---------------------------------------------------------------------------

def read(collection, attribute, dtype, width=1):
    data = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(attribute, data)
    return data.reshape(-1, width) if width > 1 else data


def unwrap_copy(context, obj, method):
    """Unwrap a temporary copy of obj that has its transform applied.

    Working on a copy keeps object scale from distorting the result, and leaves
    the original's selection, hidden faces, pins and shape keys alone.
    Returns the copy's object; the caller removes it.
    """
    mesh = obj.data.copy()
    temp = bpy.data.objects.new("world_scale_uv_temp", mesh)
    try:
        context.scene.collection.objects.link(temp)
        if mesh.shape_keys:
            temp.shape_key_clear()

        matrix = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
        co = read(mesh.vertices, "co", np.float32, 3) @ matrix.T
        mesh.vertices.foreach_set("co", co.astype(np.float32).ravel())

        while mesh.uv_layers:
            mesh.uv_layers.remove(mesh.uv_layers[0])
        mesh.uv_layers.new(name="UVMap", do_init=False)
        mesh.update()

        space = context.space_data
        if space and space.type == 'VIEW_3D' and space.local_view:
            temp.local_view_set(space, True)

        temp.select_set(True)
        context.view_layer.objects.active = temp
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            bpy.ops.mesh.reveal(select=True)
            bpy.ops.mesh.select_all(action='SELECT')
            bpy.ops.uv.unwrap(
                method=method,
                fill_holes=True,
                correct_aspect=False,
                margin=0.001,
            )
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
    except Exception:
        remove_copy(temp)
        raise
    return temp


def remove_copy(temp):
    mesh = temp.data
    bpy.data.objects.remove(temp)
    bpy.data.meshes.remove(mesh)


def compute_uvs(context, obj, settings):
    """Return (UVs per face corner, number of islands that failed)."""
    temp = unwrap_copy(context, obj, settings.method)
    try:
        mesh = temp.data
        loop_uv = read(mesh.uv_layers[0].uv, "vector", np.float32, 2).astype(np.float64)
        loop_vert = read(mesh.loops, "vertex_index", np.intc)
        poly_start = read(mesh.polygons, "loop_start", np.intc)
        poly_total = read(mesh.polygons, "loop_total", np.intc)
        poly_island, count = find_islands(
            loop_uv,
            loop_vert,
            read(mesh.loops, "edge_index", np.intc),
            poly_start,
            poly_total,
            read(mesh.edges, "use_seam", bool),
        )
        loop_island = np.repeat(poly_island, poly_total)

        mesh.calc_loop_triangles()
        tri_loops = read(mesh.loop_triangles, "loops", np.intc, 3)
        co = read(mesh.vertices, "co", np.float32, 3).astype(np.float64)
    finally:
        remove_copy(temp)

    units = context.scene.unit_settings
    if units.system != 'NONE':
        co *= units.scale_length  # Blender units -> metres

    if settings.axes == 'LOCAL':
        axes = np.array(obj.matrix_world.to_quaternion().to_matrix()).T
    else:
        axes = np.eye(3)

    loop_uv, failed = orient_and_scale(
        loop_uv, co[loop_vert], loop_island, count, poly_start, poly_total,
        tri_loops, axes, settings.tile_size
    )
    return lay_out(loop_uv, loop_island, count, settings.spacing), int(failed.sum())


def write_uvs(mesh, index, loop_uv):
    """Write UVs to UV map `index`, creating maps up to it when missing."""
    while len(mesh.uv_layers) <= index:
        if mesh.uv_layers.new(name="UVMap") is None:
            raise RuntimeError("could not create the UV map")
    mesh.uv_layers[index].uv.foreach_set("vector", loop_uv.astype(np.float32).ravel())
    mesh.uv_layers.active_index = index
    mesh.update()


class WorldUVOptions:
    """Properties shared by the panel settings and the operator."""

    method: EnumProperty(
        name="Method",
        description="Unwrapping algorithm",
        items=(
            ('ANGLE_BASED', "Angle Based", "Good general-purpose result for organic shapes"),
            ('CONFORMAL', "Conformal", "Fast; good for simple and hard-surface shapes"),
            ('MINIMUM_STRETCH', "Minimum Stretch", "Minimizes both angle and area distortion"),
        ),
        default='ANGLE_BASED',
    )
    uv_index: IntProperty(
        name="UV Map",
        description="Index of the UV map to write. It is created if missing "
                    "and overwritten if it exists",
        default=0, min=0, max=MAX_UV_MAPS - 1,
    )
    tile_size: FloatProperty(
        name="Meters per UV Tile",
        description="World size, in meters, covered by the 0..1 UV range",
        default=1.0, min=0.0001, soft_max=100.0, precision=3,
    )
    axes: EnumProperty(
        name="Axes",
        description="3D axes the islands are oriented to",
        items=(
            ('WORLD', "World", "Use the world X, Y and Z axes"),
            ('LOCAL', "Local", "Use each object's own axes, for rotated objects"),
        ),
        default='WORLD',
    )
    spacing: FloatProperty(
        name="Island Spacing",
        description="Gap between islands, in UV units",
        default=0.02, min=0.0, soft_max=1.0, precision=3,
    )


OPTION_NAMES = tuple(WorldUVOptions.__annotations__)


class WorldUVSettings(WorldUVOptions, bpy.types.PropertyGroup):
    pass


class UV_OT_world_scale_unwrap(WorldUVOptions, bpy.types.Operator):
    """Unwrap the selected meshes by their seams at world scale"""
    bl_idname = "uv.world_scale_unwrap"
    bl_label = "Generate World Scale UVs"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.area and context.area.type != 'VIEW_3D':
            return False
        return context.mode in {'OBJECT', 'EDIT_MESH'} and any(
            obj.type == 'MESH' for obj in context.selected_objects
        )

    def execute(self, context):
        view_layer = context.view_layer
        selected = list(context.selected_objects)
        active = view_layer.objects.active
        editing = list(context.objects_in_mode) if context.mode == 'EDIT_MESH' else []
        if editing:
            bpy.ops.object.mode_set(mode='OBJECT')

        problems = []
        done = set()
        try:
            for obj in selected:
                obj.select_set(False)
            for obj in selected:
                # Objects sharing one mesh also share UVs: process it once.
                if obj.type != 'MESH' or obj.data in done:
                    continue
                mesh = obj.data
                if mesh.library:
                    problems.append(f"{obj.name}: linked mesh is read-only")
                    continue
                if not mesh.polygons:
                    problems.append(f"{obj.name}: mesh has no faces")
                    continue
                try:
                    loop_uv, failed = compute_uvs(context, obj, self)
                    write_uvs(mesh, self.uv_index, loop_uv)
                except RuntimeError as error:
                    problems.append(f"{obj.name}: {error}")
                    continue
                done.add(mesh)
                if failed:
                    problems.append(
                        f"{obj.name}: {failed} island(s) could not be unwrapped, "
                        "check seams and zero-area faces"
                    )
        finally:
            view_layer.objects.active = active
            if editing:
                # mode_set affects every selected mesh, so select only the
                # objects that were being edited until it has run.
                for obj in editing:
                    obj.select_set(True)
                bpy.ops.object.mode_set(mode='EDIT')
            for obj in selected:
                obj.select_set(True)

        for problem in problems:
            self.report({'WARNING'}, problem)
        if not done:
            return {'CANCELLED'}
        if not problems:
            self.report({'INFO'}, f"Generated UV map {self.uv_index} on {len(done)} mesh(es)")
        return {'FINISHED'}


class VIEW3D_PT_world_scale_uv(bpy.types.Panel):
    bl_label = "World Scale UV"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = PANEL_CATEGORY
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        settings = context.scene.world_scale_uv

        column = layout.column()
        for name in OPTION_NAMES:
            column.prop(settings, name)

        operator = layout.operator(UV_OT_world_scale_unwrap.bl_idname, icon='UV')
        for name in OPTION_NAMES:
            setattr(operator, name, getattr(settings, name))


classes = (WorldUVSettings, UV_OT_world_scale_unwrap, VIEW3D_PT_world_scale_uv)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.world_scale_uv = PointerProperty(type=WorldUVSettings)


def unregister():
    del bpy.types.Scene.world_scale_uv
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
