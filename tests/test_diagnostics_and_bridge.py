# -*- coding: utf-8 -*-
"""测试 Mine2Blend 转换器桥接报错格式化与诊断信息保留行为（无需 Blender GUI）。"""

import importlib
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ADDON_DIR = Path(__file__).resolve().parents[1]
ADDON_PARENT = ADDON_DIR.parent
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


def _install_fake_bpy():
    bpy = types.ModuleType("bpy")

    class _FakeProps:
        def __getattr__(self, _name):
            return lambda **kwargs: kwargs

    class _FakeOperator:
        def report(self, *_args, **_kwargs):
            pass

    bpy.props = _FakeProps()
    bpy.types = types.SimpleNamespace(
        Operator=_FakeOperator,
        Panel=object,
        PropertyGroup=object,
        AddonPreferences=object,
        Scene=object,
    )
    bpy.utils = types.SimpleNamespace(
        register_class=lambda _cls: None,
        unregister_class=lambda _cls: None,
    )
    bpy.app = types.SimpleNamespace(version_string="5.2.0")
    bpy.data = types.SimpleNamespace(collections={})

    bpy_extras = types.ModuleType("bpy_extras")
    bpy_extras_io = types.ModuleType("bpy_extras.io_utils")
    bpy_extras_io.ImportHelper = object

    mathutils = types.ModuleType("mathutils")
    mathutils.Vector = tuple

    sys.modules["bpy"] = bpy
    sys.modules["bpy_extras"] = bpy_extras
    sys.modules["bpy_extras.io_utils"] = bpy_extras_io
    sys.modules["mathutils"] = mathutils


class DiagnosticsAndBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _install_fake_bpy()
        cls.converter_bridge = importlib.import_module("mcblock_mine2blend.core.converter_bridge")
        cls.diagnostics_ops = importlib.import_module("mcblock_mine2blend.operators.diagnostics_ops")
        cls.import_ops = importlib.import_module("mcblock_mine2blend.operators.import_ops")

    def test_format_converter_failure_recognizes_oom(self):
        msg = self.converter_bridge.format_converter_failure(
            134,
            "方块数: 574235",
            "FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory",
        )
        self.assertIn("内存不足", msg)
        self.assertIn("JavaScript heap out of memory", msg)

        msg_generic = self.converter_bridge.format_converter_failure(2, "", "Unknown flag")
        self.assertIn("转换器退出码 2", msg_generic)
        self.assertIn("Unknown flag", msg_generic)

    def test_run_litematic_converter_failure_attaches_log_and_output_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "big.litematic")
            with open(proj, "wb") as handle:
                handle.write(b"stub")
            out_dir = os.path.join(tmp, "out")
            fake_status = self.converter_bridge.ConverterStatus(
                ready=True,
                platform_key="win-x64",
                executable_path="converter.cmd",
                resource_dir=tmp,
            )
            fake_completed = subprocess.CompletedProcess(
                args=["converter.cmd"],
                returncode=134,
                stdout="方块数: 574235\n",
                stderr="FATAL ERROR: Reached heap limit Allocation failed - JavaScript heap out of memory\n",
            )
            with mock.patch.object(self.converter_bridge, "get_converter_status", return_value=fake_status), \
                 mock.patch.object(self.converter_bridge.path_utils, "get_cache_root", return_value=tmp), \
                 mock.patch.object(self.converter_bridge.path_utils, "build_output_dir", return_value=out_dir), \
                 mock.patch.object(self.converter_bridge.subprocess, "run", return_value=fake_completed):
                with self.assertRaises(self.converter_bridge.ConverterError) as ctx:
                    self.converter_bridge.run_litematic_converter(proj)

            err = ctx.exception
            self.assertEqual(err.returncode, 134)
            self.assertEqual(err.output_dir, out_dir)
            self.assertTrue(os.path.isfile(err.log_path))
            self.assertIn("内存不足", str(err))

    def test_check_converter_preserves_previous_conversion_error(self):
        settings = types.SimpleNamespace(
            last_error="超大投影转换内存不足（OOM）",
            last_error_category="转换失败",
            last_message="",
        )
        ctx = types.SimpleNamespace(scene=types.SimpleNamespace(mine2blend=settings))
        ready_status = self.converter_bridge.ConverterStatus(
            ready=True,
            platform_key="win-x64",
            executable_path="x.cmd",
            resource_dir=".",
            message="已找到内置转换器",
        )
        op = self.diagnostics_ops.MINE2BLEND_OT_check_converter()
        with mock.patch.object(self.converter_bridge, "get_converter_status", return_value=ready_status):
            res = op.execute(ctx)

        self.assertEqual(res, {"FINISHED"})
        self.assertEqual(settings.last_message, "已找到内置转换器")
        self.assertEqual(settings.last_error_category, "转换失败")
        self.assertIn("内存不足", settings.last_error)

        # 如果是“转换器不可用”引起的错误，恢复可用后应自动清除
        settings.last_error_category = "转换器不可用"
        settings.last_error = "未找到内置转换器"
        with mock.patch.object(self.converter_bridge, "get_converter_status", return_value=ready_status):
            op.execute(ctx)
        self.assertEqual(settings.last_error, "")
        self.assertEqual(settings.last_error_category, "")

    def test_import_operator_preserves_log_excerpt_and_seconds_on_converter_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = os.path.join(tmp, "big.litematic")
            with open(proj, "wb") as handle:
                handle.write(b"stub")
            log_file = os.path.join(tmp, "converter.log")
            with open(log_file, "w", encoding="utf-8") as handle:
                handle.write("line1\nFATAL ERROR: JavaScript heap out of memory\n")

            settings = types.SimpleNamespace(
                projection_path=proj,
                include_blocks=True,
                include_block_entities=True,
                include_entities=True,
                last_error="",
                last_error_category="",
                last_progress_step="",
                last_conversion_seconds=0.0,
                last_import_seconds=0.0,
                last_total_seconds=0.0,
                last_cleared_object_count=0,
                last_imported_object_count=0,
                last_performance_warning="",
                last_output_dir="",
                last_log_excerpt="",
            )
            addon_prefs = types.SimpleNamespace(preferences=types.SimpleNamespace(log_excerpt_lines=20))
            ctx = types.SimpleNamespace(
                scene=types.SimpleNamespace(mine2blend=settings),
                window_manager=types.SimpleNamespace(
                    progress_begin=lambda *_: None,
                    progress_update=lambda *_: None,
                    progress_end=lambda: None,
                ),
                preferences=types.SimpleNamespace(addons={"mcblock_mine2blend": addon_prefs}),
            )

            err = self.converter_bridge.ConverterError(
                "超大投影转换内存不足（OOM）",
                log_path=log_file,
                output_dir=tmp,
                returncode=134,
            )
            op = self.import_ops.MINE2BLEND_OT_import_litematic()
            with mock.patch.object(self.converter_bridge, "run_litematic_converter", side_effect=err):
                res = op.execute(ctx)

            self.assertEqual(res, {"CANCELLED"})
            self.assertEqual(settings.last_error_category, "转换失败")
            self.assertEqual(settings.last_output_dir, tmp)
            self.assertIn("JavaScript heap out of memory", settings.last_log_excerpt)
            self.assertGreaterEqual(settings.last_conversion_seconds, 0.0)


if __name__ == "__main__":
    unittest.main()
