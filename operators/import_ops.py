import os
import time

import bpy
from bpy_extras.io_utils import ImportHelper

from ..core import blender_importer, converter_bridge, diagnostics, material_audit, path_utils


def _set_progress(context, step: str, value: int) -> None:
    settings = context.scene.mine2blend
    settings.last_progress_step = step
    try:
        context.window_manager.progress_update(value)
    except Exception:
        pass


def _fail(settings, category: str, message: str) -> None:
    settings.last_error_category = category
    settings.last_error = message


def _reset_probe(settings) -> None:
    settings.probe_blocks = -1
    settings.probe_block_entities = -1
    settings.probe_entities = -1
    settings.probe_entities_modelled = -1
    settings.probe_entities_placeholder = -1
    settings.probe_source_path = ""


def _run_probe(context, settings, source_path: str) -> bool:
    """扫描三类数量填进面板。失败不算错误，只是不显示预览。"""
    try:
        probe = converter_bridge.probe_projection(source_path, context)
    except converter_bridge.ConverterError:
        _reset_probe(settings)
        return False
    counts = probe.get("counts") if isinstance(probe, dict) else None
    if not isinstance(counts, dict):
        _reset_probe(settings)
        return False
    settings.probe_blocks = int(counts.get("blocks", 0))
    settings.probe_block_entities = int(counts.get("blockEntities", 0))
    settings.probe_entities = int(counts.get("entities", 0))
    settings.probe_entities_modelled = int(counts.get("entitiesModelled", 0))
    settings.probe_entities_placeholder = int(counts.get("entitiesPlaceholder", 0))
    settings.probe_source_path = source_path
    return True


class MINE2BLEND_OT_choose_litematic(bpy.types.Operator, ImportHelper):
    bl_idname = "mine2blend.choose_litematic"
    bl_label = "选择投影文件"
    bl_description = "选择一个 .litematic 或 .schem 投影文件"

    filename_ext = ".litematic"
    filter_glob: bpy.props.StringProperty(default="*.litematic;*.schem", options={"HIDDEN"})

    def execute(self, context):
        settings = context.scene.mine2blend
        settings.projection_path = self.filepath
        settings.last_error = ""
        settings.last_error_category = ""
        # 顺手扫一遍数量，面板上直接显示三类各有多少（约 0.2 秒，不用等完整导入）
        _run_probe(context, settings, self.filepath)
        settings.last_message = f"已选择：{os.path.basename(self.filepath)}"
        self.report({"INFO"}, settings.last_message)
        return {"FINISHED"}


class MINE2BLEND_OT_probe_projection(bpy.types.Operator):
    bl_idname = "mine2blend.probe_projection"
    bl_label = "刷新数量"
    bl_description = "扫描投影文件，统计方块 / 方块实体 / 自带实体各有多少（不导入）"

    def execute(self, context):
        settings = context.scene.mine2blend
        source_path = (settings.projection_path or "").strip()
        if not source_path or not os.path.isfile(source_path):
            _fail(settings, "文件校验失败", "请先选择 .litematic / .schem 文件")
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}
        if not _run_probe(context, settings, source_path):
            _fail(settings, "扫描失败", "扫描失败，请查看诊断日志")
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}
        settings.last_error = ""
        settings.last_message = (
            f"方块 {settings.probe_blocks} · 方块实体 {settings.probe_block_entities} "
            f"· 自带实体 {settings.probe_entities}"
        )
        self.report({"INFO"}, settings.last_message)
        return {"FINISHED"}


class MINE2BLEND_OT_import_litematic(bpy.types.Operator):
    bl_idname = "mine2blend.import_litematic"
    bl_label = "导入投影"
    bl_description = "把选中的 .litematic / .schem 转换为 OBJ 并导入当前 Blender 场景"

    def execute(self, context):
        settings = context.scene.mine2blend
        source_path = (settings.projection_path or "").strip()
        total_start = time.perf_counter()

        settings.last_error = ""
        settings.last_error_category = ""
        settings.last_progress_step = "准备导入"
        settings.last_conversion_seconds = 0.0
        settings.last_import_seconds = 0.0
        settings.last_total_seconds = 0.0
        settings.last_cleared_object_count = 0
        settings.last_imported_object_count = 0
        settings.last_performance_warning = ""
        if not source_path:
            _fail(settings, "文件校验失败", "请先选择 .litematic / .schem 文件")
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}
        if not os.path.isfile(source_path):
            _fail(settings, "文件校验失败", "投影文件不存在，请重新选择")
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}
        if not source_path.lower().endswith((".litematic", ".schem")):
            _fail(settings, "文件校验失败", "只支持 .litematic / .schem 文件")
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}

        try:
            context.window_manager.progress_begin(0, 100)
        except Exception:
            pass

        sections = converter_bridge.sections_from_settings(settings)
        if not sections:
            _fail(settings, "导入范围为空", "「导入内容」至少要勾选一项")
            try:
                context.window_manager.progress_end()
            except Exception:
                pass
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}

        try:
            _set_progress(context, "转换 Litematic", 15)
            conversion_start = time.perf_counter()
            converter_result = converter_bridge.run_litematic_converter(
                source_path, context, sections=sections
            )
            settings.last_conversion_seconds = time.perf_counter() - conversion_start
        except converter_bridge.ConverterError as exc:
            settings.last_conversion_seconds = time.perf_counter() - conversion_start
            _fail(settings, "转换失败", str(exc))
            output_dir = getattr(exc, "output_dir", "") or ""
            if output_dir:
                settings.last_output_dir = output_dir
            log_path = getattr(exc, "log_path", "") or ""
            try:
                addon_key = __package__.split(".operators")[0]
                excerpt_lines = context.preferences.addons[addon_key].preferences.log_excerpt_lines
            except Exception:
                excerpt_lines = 80
            settings.last_log_excerpt = diagnostics.read_log_excerpt(log_path, excerpt_lines)
            settings.last_progress_step = "转换失败"
            settings.last_total_seconds = time.perf_counter() - total_start
            try:
                context.window_manager.progress_end()
            except Exception:
                pass
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}

        collection_name = path_utils.collection_name_for_source(settings.collection_prefix, source_path)
        replacement_target = bpy.data.collections.get(collection_name) if settings.clear_before_import else None
        import_collection_name = collection_name
        if replacement_target is not None:
            import_collection_name = collection_name[:40] + "_importing"
            suffix = 1
            while any(c.name == import_collection_name or c.name.startswith(import_collection_name + "_") for c in bpy.data.collections):
                import_collection_name = collection_name[:40] + f"_importing_{suffix}"
                suffix += 1

        try:
            _set_progress(context, "导入 OBJ 到 Blender", 60)
            import_start = time.perf_counter()
            placeholders = converter_result.metadata.get("entityPlaceholders")
            import_result = blender_importer.import_obj_file(
                converter_result.obj_path,
                collection_name=import_collection_name,
                scale_factor=settings.scale_factor,
                center_model=settings.center_model,
                place_on_ground=settings.place_on_ground,
                parent_name=settings.collection_prefix,
                split_collections=settings.split_collections,
                entity_placeholders=(
                    placeholders
                    if settings.include_entities and settings.entity_placeholder_empties
                       and isinstance(placeholders, list)
                    else None
                ),
                lantern_emission=settings.lantern_emission,
                lantern_strength=settings.lantern_strength,
                lantern_auxiliary=settings.lantern_auxiliary,
                lantern_power=settings.lantern_power,
                lantern_limit=settings.lantern_limit,
                emissive_enabled=settings.emissive_enabled,
                emissive_multiplier=settings.emissive_multiplier,
            )
            if replacement_target is not None:
                _set_progress(context, "提交同名模型替换", 88)
                removed, renamed = blender_importer.commit_staged_projection(import_result["collection"], replacement_target)
                settings.last_cleared_object_count = removed
                import_result["collection"] = replacement_target
                import_result["section_counts"] = {renamed.get(name, name): count for name, count in import_result["section_counts"].items()}
            settings.last_import_seconds = time.perf_counter() - import_start
        except blender_importer.ImporterError as exc:
            if replacement_target is not None:
                blender_importer.delete_projection_collection(import_collection_name, prefix=settings.collection_prefix)
            _fail(settings, "Blender 导入失败", f"Blender 导入失败：{exc}")
            settings.last_progress_step = "Blender 导入失败"
            settings.last_total_seconds = time.perf_counter() - total_start
            try:
                context.window_manager.progress_end()
            except Exception:
                pass
            self.report({"ERROR"}, settings.last_error)
            return {"CANCELLED"}

        if settings.auto_arrange:
            existing_objects = blender_importer.mine2blend_objects_excluding(
                settings.collection_prefix, collection_name
            )
            # 占位空物体要跟着一起平移，否则并排第二个建筑时它们会留在第一个建筑那边
            movable = list(import_result.get("objects", []))
            movable.extend(import_result.get("placeholders", []))
            # 保留同名旧模型时，新旧网格在同一个集合，仍需避让旧网格。
            # 按整个集合排除会漏掉这些旧对象，使镂空面与邻面重叠渲染。
            movable_set = set(movable)
            existing_objects.extend(
                obj for obj in import_result["collection"].all_objects
                if obj not in movable_set
            )
            blender_importer.arrange_beside_existing(movable, existing_objects)

        _set_progress(context, "整理诊断信息", 85)
        metadata = converter_result.metadata
        imported_objects = import_result.get("objects", [])
        width, height, depth = diagnostics.metadata_size(metadata)
        settings.last_source_name = os.path.basename(source_path)
        settings.last_output_dir = converter_result.output_dir
        settings.last_collection_name = collection_name
        settings.last_imported_object_count = len(imported_objects)
        settings.last_block_count = diagnostics.metadata_int(metadata, "blockCount")
        settings.last_width = width
        settings.last_height = height
        settings.last_depth = depth
        settings.last_material_count = diagnostics.metadata_int(metadata, "materialCount")
        settings.last_face_count = diagnostics.metadata_int(metadata, "faceCount") or diagnostics.count_faces(
            imported_objects
        )
        perf_warning = diagnostics.performance_warning(
            settings.last_block_count,
            settings.last_face_count,
        )
        if metadata.get("autoCulledLargeProjection"):
            cull_note = "超大投影已自动剔除实心内部面以降低内存与面数。"
            perf_warning = f"{cull_note} {perf_warning}".strip() if perf_warning else cull_note
        settings.last_performance_warning = perf_warning
        entity_counts = metadata.get("entityCounts")
        if isinstance(entity_counts, dict) and entity_counts:
            settings.last_entity_summary = " ".join(
                f"{name}×{count}" for name, count in entity_counts.items()
            )
        else:
            settings.last_entity_summary = ""
        settings.last_entity_placeholder_count = import_result.get("placeholder_count", 0)
        unknown_variants = metadata.get("unknownPaintingVariants")
        settings.last_unknown_painting_variants = (
            ", ".join(unknown_variants) if isinstance(unknown_variants, list) and unknown_variants else ""
        )
        settings.last_converter_version = str(metadata.get("converterVersion") or "")
        settings.last_resource_version = str(metadata.get("resourceVersion") or "")
        settings.last_log_excerpt = diagnostics.read_log_excerpt(
            converter_result.log_path,
            context.preferences.addons[__package__.split(".operators")[0]].preferences.log_excerpt_lines,
        )
        fixed = import_result.get("fixed", {})
        settings.last_material_fix_closest = fixed.get("closest", 0)
        settings.last_material_fix_tint = fixed.get("tint", 0)
        settings.last_material_fix_alpha = fixed.get("alpha", 0)
        settings.last_material_fix_alpha_mode = fixed.get("alpha_mode", 0)
        audit = material_audit.audit_mtl(converter_result.mtl_path)
        settings.last_material_issue_count = len(audit.get("issues") or [])
        settings.last_material_audit = material_audit.format_audit_summary(audit)
        settings.last_total_seconds = time.perf_counter() - total_start
        settings.last_error_category = ""
        settings.last_progress_step = "完成"
        settings.last_message = (
            f"导入完成：{settings.last_imported_object_count} 个对象，"
            f"{fixed.get('materials', 0)} 个材质，"
            f"耗时 {diagnostics.format_seconds(settings.last_total_seconds)}"
        )
        lighting = import_result.get('lighting', {})
        if lighting.get('skipped'):
            settings.last_message += '；%d盏灯笼达到辅助点光上限，仍保留自发光' % lighting['skipped']
        _set_progress(context, "完成", 100)
        try:
            context.window_manager.progress_end()
        except Exception:
            pass
        if settings.last_performance_warning:
            self.report({"WARNING"}, settings.last_performance_warning)
        self.report({"INFO"}, settings.last_message)
        return {"FINISHED"}


class MINE2BLEND_OT_clear_imports(bpy.types.Operator):
    bl_idname = "mine2blend.clear_imports"
    bl_label = "清空全部投影"
    bl_description = "删除全部 Mine2Blend 投影合集及其对象"

    def execute(self, context):
        settings = context.scene.mine2blend
        removed = blender_importer.clear_collections_by_prefix(settings.collection_prefix)
        if removed:
            settings.last_message = f"已清空 {removed} 个对象"
        else:
            settings.last_message = "当前没有可清空的对象"
        settings.last_error = ""
        self.report({"INFO"}, settings.last_message)
        return {"FINISHED"}


class MINE2BLEND_OT_delete_projection(bpy.types.Operator):
    bl_idname = "mine2blend.delete_projection"
    bl_label = "删除该投影"
    bl_description = "从场景中删除这个投影合集及其所有对象"

    collection_name: bpy.props.StringProperty(default="")

    def execute(self, context):
        settings = context.scene.mine2blend
        if not self.collection_name:
            self.report({"WARNING"}, "未指定要删除的投影")
            return {"CANCELLED"}
        removed = blender_importer.delete_projection_collection(
            self.collection_name, settings.collection_prefix
        )
        if settings.last_collection_name == self.collection_name:
            settings.last_collection_name = ""
        settings.last_message = f"已删除投影 {self.collection_name}（{removed} 个对象）"
        settings.last_error = ""
        self.report({"INFO"}, settings.last_message)
        return {"FINISHED"}


_CLASSES = (
    MINE2BLEND_OT_choose_litematic,
    MINE2BLEND_OT_probe_projection,
    MINE2BLEND_OT_import_litematic,
    MINE2BLEND_OT_clear_imports,
    MINE2BLEND_OT_delete_projection,
)


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
