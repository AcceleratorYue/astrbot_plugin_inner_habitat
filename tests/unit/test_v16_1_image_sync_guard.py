from __future__ import annotations

import sys
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from core.models import HomeState  # noqa: E402
from core.wardrobe import WardrobeEngine, WardrobeState, analyze_generate_image_enrichment  # noqa: E402


class TestV161ImageSyncGuard(unittest.TestCase):
    def test_01_reference_image_and_explicit_scene_never_overwritten(self) -> None:
        # Exact real-world failure case: use_context_images=True + explicit dress & pearl frame
        args_real = {
            "aspect_ratio": "3:4",
            "persona": "星澜",
            "prompt": (
                "参考第一张引用图的构图与氛围，去掉手机界面按钮和文字水印。"
                "画面主体为星澜的半身像，置身于深色背景中一圈精致的白色珍珠椭圆画框内；"
                "保持星澜原本的人设外貌、异色瞳、金色双子座发卡与深蓝紫星空裙装。"
            ),
            "use_context_images": True,
        }
        self.assertEqual(analyze_generate_image_enrichment(args_real), (False, False, False))

        # Reference image flag alone without text cues also backs off
        self.assertEqual(
            analyze_generate_image_enrichment(
                {"persona": "星澜", "prompt": "微笑半身像", "use_context_images": True}
            ),
            (False, False, False),
        )
        self.assertEqual(
            analyze_generate_image_enrichment(
                {"persona": "星澜", "prompt": "微笑半身像", "reference_images": ["/tmp/ref.png"]}
            ),
            (False, False, False),
        )

    def test_02_creative_external_scene_vs_daily_home_selfie(self) -> None:
        # Creative external scene without explicit outfit: may wear current outfit, MUST NOT force bedroom nook!
        eo, es, ep = analyze_generate_image_enrichment(
            {"persona": "星澜", "preset": "立绘", "prompt": "站在海边沙滩上看夕阳烟花，海风吹起长发"}
        )
        self.assertEqual((eo, es, ep), (True, False, False))

        # Genuine daily selfie: enriches outfit, home corner, and props!
        eo2, es2, ep2 = analyze_generate_image_enrichment(
            {"persona": "星澜", "preset": "自拍", "prompt": "拍张日常自拍看看你现在在干嘛"}
        )
        self.assertEqual((eo2, es2, ep2), (True, True, True))

        # Explicit custom outfit + scene in prompt: keeps both untouched!
        eo3, es3, ep3 = analyze_generate_image_enrichment(
            {"persona": "星澜", "prompt": "身着汉服站在雪地古亭里赏梅"}
        )
        self.assertEqual((eo3, es3, ep3), (False, False, False))

        # Specialty preset like 设定图 / 头像: untouched
        self.assertEqual(
            analyze_generate_image_enrichment({"persona": "星澜", "preset": "设定图", "prompt": "角色三视图"}),
            (False, False, False),
        )

        # Verify selective build_scene_prompt flags work accurately
        ward = WardrobeState()
        home = HomeState(current_corner="bed_nook", lighting="warm_lamp", weather="clear_night")
        only_outfit = WardrobeEngine.build_scene_prompt(
            wardrobe=ward, home=home, include_outfit=True, include_scene=False, include_props=False
        )
        self.assertIn("Wearing:", only_outfit)
        self.assertNotIn("Scene:", only_outfit)


if __name__ == "__main__":
    unittest.main(verbosity=2)
