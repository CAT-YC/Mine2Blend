"""通过正式导入操作器验证同名保留导入、并排与镂空邻面回归。

blender -b --factory-startup --python-exit-code 1 --python 本文件 --
  --addon-parent 插件上级目录 --work-dir 独立临时目录
"""
import argparse
import gzip
import json
import math
from pathlib import Path
import struct
import sys

import addon_utils
import bpy


TARGETS = ('stonecutter', 'short_grass', 'tall_grass', 'fern', 'large_fern', 'dead_bush', 'oak_leaves')


def write_schematic(path, target):
    blocks = {}
    def put(x, y, z, state):
        blocks[(x, y, z)] = 'minecraft:' + state
    for x in range(11):
        for y in range(1, 4):
            put(x, y, 0, 'barrel[facing=south,open=false]' if x % 3 == 2 else 'chest[facing=south,type=single,waterlogged=false]')
        put(x, 0, 0, 'polished_deepslate')
        put(x, 0, 2, 'granite')
        put(x, 0, 3, 'deepslate_bricks')
        if x in (3, 4, 5):
            if target == 'stonecutter':
                put(x, 0, 1, 'stonecutter[facing=north]')
            else:
                put(x, 0, 1, 'grass_block[snowy=false]')
                if target in ('tall_grass', 'large_fern'):
                    put(x, 1, 1, target + '[half=lower]')
                    put(x, 2, 1, target + '[half=upper]')
                else:
                    put(x, 1, 1, target)
        else:
            put(x, 0, 1, 'crafting_table' if x in (0, 8) else 'loom[facing=south]' if x in (1, 7) else 'ender_chest[facing=south,waterlogged=false]' if x in (2, 6) else 'stone')
    states = ['minecraft:air', *dict.fromkeys(blocks.values())]
    ids = {state: i for i, state in enumerate(states)}
    data = bytes(ids.get(blocks.get((x, y, z)), 0) for y in range(4) for z in range(4) for x in range(11))
    def string(value):
        encoded = value.encode('utf8')
        return struct.pack('>H', len(encoded)) + encoded
    def tag(kind, name, payload):
        return bytes([kind]) + string(name) + payload
    palette = b''.join(tag(3, state, struct.pack('>i', i)) for i, state in enumerate(states)) + b'\0'
    body = b''.join((tag(3, 'Version', struct.pack('>i', 2)),
        tag(2, 'Width', struct.pack('>h', 11)), tag(2, 'Height', struct.pack('>h', 4)), tag(2, 'Length', struct.pack('>h', 4)),
        tag(10, 'Palette', palette), tag(7, 'BlockData', struct.pack('>i', len(data)) + data))) + b'\0'
    path.write_bytes(gzip.compress(tag(10, 'Schematic', body), mtime=0))


def x_bounds(objects):
    positions = [(obj.matrix_world @ vertex.co).x for obj in objects for vertex in obj.data.vertices]
    return min(positions), max(positions)


def geometry(objects):
    return sorted((
        tuple(tuple(vertex.co) for vertex in obj.data.vertices),
        tuple(tuple(polygon.vertices) for polygon in obj.data.polygons),
        tuple(tuple(corner.uv) for corner in obj.data.uv_layers['UVMap'].data),
    ) for obj in objects)


def import_projection(settings):
    existing = set(bpy.data.objects)
    assert bpy.ops.mine2blend.import_litematic() == {'FINISHED'}, settings.last_error
    assert not settings.last_error, settings.last_error
    bpy.context.view_layer.update()
    objects = [obj for obj in set(bpy.data.objects) - existing if obj.type == 'MESH']
    assert objects, '没有新导入网格'
    return objects


def run(addon_parent, work):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(addon_parent.resolve()))
    addon_utils.enable('mcblock_mine2blend', default_set=True, persistent=False)
    bpy.context.preferences.addons['mcblock_mine2blend'].preferences.cache_root_path = str(work / 'cache')
    settings = bpy.context.scene.mine2blend
    settings.emissive_enabled = True
    results = []
    for target in TARGETS:
        for split, scale in ((False, 1.0), (True, .5)):
            for obj in list(bpy.context.scene.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            settings.collection_prefix = f'回归_{target}_{split}'
            settings.split_collections = split
            settings.scale_factor = scale
            settings.center_model = True
            settings.place_on_ground = True
            settings.clear_before_import = False
            settings.auto_arrange = True
            source = work / (target + '.schem')
            write_schematic(source, target)
            settings.projection_path = str(source)
            first = import_projection(settings)
            first_bounds = x_bounds(first)
            first_geometry = geometry(first)
            first_transforms = [obj.matrix_world.copy() for obj in first]
            second = import_projection(settings)
            second_bounds = x_bounds(second)
            assert second_bounds[0] >= first_bounds[1] + 1.999, (
                f'{target} split={split}: 自动并排遗漏同名旧模型，包围盒重叠 {first_bounds} / {second_bounds}')
            assert x_bounds(first) == first_bounds
            assert [obj.matrix_world for obj in first] == first_transforms, '并排改变了旧模型位置'
            assert geometry(first) == first_geometry == geometry(second), '并排改变了几何或原始UV'
            third = import_projection(settings)
            third_bounds = x_bounds(third)
            assert third_bounds[0] >= second_bounds[1] + 1.999, '第三次导入未避让之前两份'
            assert geometry(third) == first_geometry
            for obj in third:
                assert all(math.isfinite(v) for corner in obj.data.uv_layers['UVMap'].data for v in corner.uv)
            # 用户显式关闭并排时保持居中位置，不擅自覆盖这个选项。
            settings.auto_arrange = False
            fourth = import_projection(settings)
            assert x_bounds(fourth) == first_bounds
            assert geometry(fourth) == first_geometry
            results.append({'target': target, 'split': split, 'scale': scale,
                'first': first_bounds, 'second': second_bounds, 'third': third_bounds})
            print('REIMPORT_CASE_PASS ' + json.dumps(results[-1]), flush=True)
    # 默认同名替换路径只留下最新模型，不受保留多份的并排修复影响。
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    settings.collection_prefix = '默认替换回归'
    settings.scale_factor = 1
    settings.split_collections = True
    settings.clear_before_import = True
    settings.auto_arrange = True
    settings.projection_path = str(work / 'stonecutter.schem')
    first = import_projection(settings)
    expected = geometry(first)
    expected_bounds = x_bounds(first)
    second = import_projection(settings)
    collection = bpy.data.collections[settings.last_collection_name]
    assert set(obj for obj in collection.all_objects if obj.type == 'MESH') == set(second)
    assert geometry(second) == expected and x_bounds(second) == expected_bounds
    (work / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf8')
    print(f'REIMPORT_OVERLAP_PASS {bpy.app.version_string}: {len(results)} 组及默认替换通过', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--addon-parent', type=Path, required=True)
    parser.add_argument('--work-dir', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.work_dir.mkdir(parents=True, exist_ok=False)
    run(args.addon_parent, args.work_dir.resolve())
