from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .biorhythm import BiorhythmState
from .models import HomeState, ItemState, make_id

try:
    from astrbot.api import logger
except ImportError:  # pragma: no cover
    import logging

    logger = logging.getLogger("inner_habitat.wardrobe")


# Canonical character appearance anchor WITHOUT hardcoded dress, so wardrobe outfits render cleanly
XINGLAN_BASE_IDENTITY_PROMPT = (
    "Xinglan (Hoshiumi Mira), an anime whale girl. Fluffy wavy long hair with a blue-to-violet gradient, "
    "waist-length, curled ends, and an ahoge on top. Head wear: deep blue-violet cat ears shaped like whale fins, "
    "bound with a white lace hairband, plus a pair of small fin-ears beside her face. On the left side of her bangs, "
    "a GOLD Gemini zodiac glyph hair clip (♊, astrological symbol, NOT a Roman numeral), linked to a star-shaped "
    "pendant chain, with a blue ribbon bow on each side. Eyes: heterochromatic and strictly directional — "
    "HER LEFT EYE (viewer's right) is clear bright blue with a starburst highlight; HER RIGHT EYE (viewer's left) "
    "is vivid violet with a starburst highlight. A smooth deep blue-violet whale tail with small spots trails behind her.\n\n"
    "Rendering contract for every image: she is always a 2D anime character — cel-shaded, clean crisp lineart, "
    "flat vibrant colors, anime proportions and simplified facial features. Never photorealistic, never a photograph, never a 3D render."
)

WARDROBE_BASE_PERSONA_NAME = "星澜_换装底模"
WARDROBE_PRESET_PREFIX = "穿搭·"

_CORNER_SCENE_EN = {
    "windowsill": "sitting near a cozy sunlit/moonlit seaside windowsill overlooking ocean waves and starry horizon, tiny shells and glass trinkets on the sill",
    "tea_corner": "in a warm cozy tea corner beside a wooden low table with a teapot and teacup",
    "desk": "at a neat wooden craft and diary desk with stationery, sketchbooks and tiny star stamps",
    "shelf": "standing beside a wooden display shelf holding keepsake trinkets and framed postcards",
    "bed_nook": "curled up in a soft cushioned bedroom nook with fluffy pillows, blanket and a warm bedside nightlight",
}

_WEATHER_EN = {
    "微风晴朗": "clear gentle ocean breeze outside",
    "薄雾柔云": "soft misty clouds drifting outside the window",
    "细雨敲窗": "gentle raindrops streaking on the window glass",
    "潮水微涨": "high tide shimmering softly along the sea horizon",
    "澄澈星夜": "deep clear starry night sky outside the window",
}

_LIGHTING_EN = {
    "清透微凉的清晨海光": "crisp pale morning coastal daylight",
    "柔和清亮的日光": "soft bright natural indoor daylight",
    "窗外雨雾漫进来的柔灰天光": "diffused rainy-day cool window light",
    "橘紫色落日余晖漫过窗台": "warm orange-violet sunset glow across the room",
    "室内暖黄小灯和窗外夜色相映": "warm amber indoor lamp light contrasting with night sky",
    "软垫边亮着一盏暖黄小台灯": "cozy warm amber bedside lamp lighting",
    "只留窗外星光的熄灯夜色": "dim quiet room lit only by soft starlight through the window",
    "暗灯微凉的夜雨静谧": "quiet dim night rain atmosphere",
}


@dataclass(slots=True)
class OutfitPreset:
    outfit_id: str
    name: str
    outfit_prompt: str
    description_zh: str = ""
    suitable_phases: list[str] = field(default_factory=list)
    image_gen_preset: str = "自拍"
    reference_images: list[str] = field(default_factory=list)
    unlocked: bool = True
    provenance: str = "默认衣柜"
    created_at: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OutfitPreset":
        return cls(
            outfit_id=str(data.get("outfit_id") or make_id("outfit")),
            name=str(data.get("name") or "未命名穿搭"),
            outfit_prompt=str(data.get("outfit_prompt") or ""),
            description_zh=str(data.get("description_zh") or ""),
            suitable_phases=[str(x) for x in (data.get("suitable_phases") or []) if str(x)],
            image_gen_preset=str(data.get("image_gen_preset") or "自拍"),
            reference_images=[str(x) for x in (data.get("reference_images") or []) if str(x)],
            unlocked=bool(data.get("unlocked", True)),
            provenance=str(data.get("provenance") or "默认衣柜"),
            created_at=float(data.get("created_at", 0.0) or 0.0),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "outfit_id": self.outfit_id,
            "name": self.name,
            "outfit_prompt": self.outfit_prompt,
            "description_zh": self.description_zh,
            "suitable_phases": list(self.suitable_phases),
            "image_gen_preset": self.image_gen_preset,
            "reference_images": list(self.reference_images),
            "unlocked": self.unlocked,
            "provenance": self.provenance,
            "created_at": self.created_at,
        }


def default_outfits() -> list[OutfitPreset]:
    now = time.time()
    return [
        OutfitPreset(
            outfit_id="default_star_sea",
            name="星海常服",
            description_zh="标志性的深蓝紫露腰星空短裙配白色荷叶边泡泡袖、金色星星腰链与厚底玛丽珍鞋。",
            outfit_prompt=(
                "bare-midriff deep blue-violet starry mini dress with a cross halter neckline and white frilled edges, "
                "detached white frilled bubble sleeves, gold waist chain, large bow on the back with a four-pointed star pendant, "
                "star-shaped thigh ring on HER RIGHT leg, white frilled ankle socks, blue-violet platform Mary Jane shoes"
            ),
            suitable_phases=["morning_clear", "daytime_steady", "evening_bright"],
            image_gen_preset="自拍",
            unlocked=True,
            provenance="本命常服",
            created_at=now,
        ),
        OutfitPreset(
            outfit_id="cozy_sea_salt_pajamas",
            name="软绵海盐睡衣",
            description_zh="浅海蓝云朵纹针织睡衣套装，配毛绒软拖鞋与松散星点发带，适合夜晚窝进软垫。",
            outfit_prompt=(
                "cozy oversized pale sky-blue cloud-patterned knit pajama top and matching comfy shorts, "
                "tiny silver star buttons, soft white plush house slippers, relaxed comfort loungewear"
            ),
            suitable_phases=["wind_down", "deep_sleep", "wake_inertia"],
            image_gen_preset="自拍",
            unlocked=True,
            provenance="睡前居家服",
            created_at=now,
        ),
        OutfitPreset(
            outfit_id="knit_cardigan_home",
            name="午后软针织开衫",
            description_zh="奶白色宽松长袖针织开衫内搭水蓝百褶半裙，柔软慵懒，适合泡茶看雨。",
            outfit_prompt=(
                "oversized soft cream-white knit cardigan loosely draped over a simple pale aqua camisole and pleated midi skirt, "
                "white crew socks, relaxed cozy afternoon indoor outfit"
            ),
            suitable_phases=["afternoon_dip", "dark_phase_rest"],
            image_gen_preset="自拍",
            unlocked=True,
            provenance="居家休闲装",
            created_at=now,
        ),
        OutfitPreset(
            outfit_id="summer_shell_dress",
            name="海风贝壳轻裙",
            description_zh="清爽水蓝色无袖海浪轻纱裙，点缀珍珠小贝壳饰品，适合出门散步或海边采风。",
            outfit_prompt=(
                "breezy translucent aqua-blue sundress with delicate white pearl and tiny seashell trim along the hem, "
                "light summer sandals, fresh seaside breeze style"
            ),
            suitable_phases=["evening_bright"],
            image_gen_preset="户外随手拍",
            unlocked=True,
            provenance="海边常备裙",
            created_at=now,
        ),
    ]


@dataclass(slots=True)
class WardrobeState:
    current_outfit_id: str = "default_star_sea"
    auto_switch_by_rhythm: bool = True
    manual_pin_until: float = 0.0
    last_changed_at: float = 0.0
    outfits: list[OutfitPreset] = field(default_factory=default_outfits)
    recent_photos: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, raw: str | dict[str, Any] | None) -> "WardrobeState":
        if not raw:
            return cls()
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            return cls()
        if not isinstance(data, dict):
            return cls()
        raw_outfits = data.get("outfits")
        outfits = (
            [OutfitPreset.from_dict(x) for x in raw_outfits if isinstance(x, dict)]
            if isinstance(raw_outfits, list) and raw_outfits
            else default_outfits()
        )
        return cls(
            current_outfit_id=str(data.get("current_outfit_id") or "default_star_sea"),
            auto_switch_by_rhythm=bool(data.get("auto_switch_by_rhythm", True)),
            manual_pin_until=float(data.get("manual_pin_until", 0.0) or 0.0),
            last_changed_at=float(data.get("last_changed_at", 0.0) or 0.0),
            outfits=outfits,
            recent_photos=[x for x in (data.get("recent_photos") or []) if isinstance(x, dict)][:12],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_outfit_id": self.current_outfit_id,
            "auto_switch_by_rhythm": self.auto_switch_by_rhythm,
            "manual_pin_until": self.manual_pin_until,
            "last_changed_at": self.last_changed_at,
            "outfits": [o.to_dict() for o in self.outfits],
            "recent_photos": list(self.recent_photos[:12]),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    def current_outfit(self) -> OutfitPreset:
        for o in self.outfits:
            if o.outfit_id == self.current_outfit_id:
                return o
        return self.outfits[0] if self.outfits else default_outfits()[0]


_REFERENCE_IMG_CUES = (
    "参考", "引用图", "原图", "这张图", "第一张", "第二张", "图一", "图1", "改图", "修图",
    "去掉", "去除", "保留构图", "画风一致", "reference image", "based on the image", "img2img",
)
_EXPLICIT_OUTFIT_CUES = (
    "wearing:", "穿着", "身穿", "身着", "换上", "裙装", "星空裙", "礼服", "睡衣", "校服", "制服",
    "汉服", "水手服", "泳装", "和服", "西装", "旗袍", "卫衣", "连衣裙", "风衣", "斗篷",
    "outfit", "dress", "costume", "uniform", "gown", "kimono", "suit", "pajama",
)
_EXPLICIT_SCENE_CUES = (
    "scene:", "背景", "置身", "画框", "画面主体", "画面中", "站在", "坐在", "躺", "海边", "沙滩",
    "街头", "咖啡", "森林", "雪地", "教室", "夜空", "户外", "舞台", "宫殿", "深海", "水中",
    "background", "backdrop", "studio", "beach", "forest", "street", "outdoor",
)
_DAILY_HOME_PHOTO_CUES = (
    "自拍", "近照", "居家", "现在在干嘛", "看看你", "在屋里", "房间里", "刚睡醒", "刚换好",
)


def analyze_generate_image_enrichment(tool_args: dict[str, Any]) -> tuple[bool, bool, bool]:
    """
    Decide whether InnerHabitat should enrich a native `generate_image` call:
    Returns `(enrich_outfit, enrich_scene, enrich_props)`.
    Strictly backs off when reference/context images, explicit costumes, or explicit scenes are specified.
    """
    persona_arg = str(tool_args.get("persona") or "").strip()
    preset_arg = str(tool_args.get("preset") or "").strip()
    prompt_arg = str(tool_args.get("prompt") or "").strip()
    low = prompt_arg.lower()

    # 1. Never inject wardrobe/home over reference-image / image-editing requests!
    if bool(tool_args.get("use_context_images")) or bool(tool_args.get("reference_images")):
        return False, False, False
    if any(k in low for k in _REFERENCE_IMG_CUES):
        return False, False, False

    # 2. Check whether this call actually depicts XingLan herself
    looks_like_self = (
        "星澜" in persona_arg
        or any(k in preset_arg for k in ("自拍", "立绘", "户外随手拍", "穿搭·"))
        or (not persona_arg and "星澜" in prompt_arg)
    )
    if not looks_like_self:
        return False, False, False

    # Non-daily specialty presets (头像 / 设定图 / Q版) shouldn't be hijacked into bedroom pajamas
    if any(k in preset_arg for k in ("设定图", "头像", "Q版", "表情包")) and "穿搭·" not in preset_arg:
        return False, False, False

    has_explicit_outfit = ("穿搭·" in preset_arg) or any(k in low for k in _EXPLICIT_OUTFIT_CUES)
    has_explicit_scene = any(k in low for k in _EXPLICIT_SCENE_CUES)
    is_daily_home = (
        ("自拍" in preset_arg)
        or ("穿搭·" in preset_arg)
        or any(k in low for k in _DAILY_HOME_PHOTO_CUES)
    )

    enrich_outfit = not has_explicit_outfit
    enrich_scene = is_daily_home and (not has_explicit_scene)
    enrich_props = enrich_scene
    return enrich_outfit, enrich_scene, enrich_props


class WardrobeEngine:
    """Manages rhythmic outfit shifts, scene-aware generation prompts, and image_generation plugin sync."""

    @staticmethod
    def advance(
        prev: WardrobeState,
        *,
        now: float,
        bio: BiorhythmState | None = None,
    ) -> WardrobeState:
        if not prev.auto_switch_by_rhythm or bio is None or now < prev.manual_pin_until:
            return prev

        # Avoid flapping too fast (< 30 min) unless transitioning into sleep/pajamas
        cur = prev.current_outfit()
        phase = bio.phase
        if phase in cur.suitable_phases:
            return prev
        if prev.last_changed_at > 0 and (now - prev.last_changed_at) < 1800.0 and phase not in {"deep_sleep", "wind_down"}:
            return prev

        chosen: OutfitPreset | None = None
        for o in prev.outfits:
            if o.unlocked and phase in o.suitable_phases:
                chosen = o
                break
        if chosen is None or chosen.outfit_id == prev.current_outfit_id:
            return prev

        nxt = WardrobeState.from_json(prev.to_dict())
        nxt.current_outfit_id = chosen.outfit_id
        nxt.last_changed_at = now
        return nxt

    @staticmethod
    def build_scene_prompt(
        *,
        wardrobe: WardrobeState,
        home: HomeState | None = None,
        extra_prompt: str = "",
        desk_items: list[ItemState] | None = None,
        override_outfit: OutfitPreset | None = None,
        include_outfit: bool = True,
        include_scene: bool = True,
        include_props: bool = True,
    ) -> str:
        outfit = override_outfit or wardrobe.current_outfit()
        parts: list[str] = []
        if include_outfit and outfit.outfit_prompt:
            parts.append(f"Wearing: {outfit.outfit_prompt}.")

        if include_scene and home is not None:
            scene_desc = _CORNER_SCENE_EN.get(home.current_corner, _CORNER_SCENE_EN["windowsill"])
            w_desc = _WEATHER_EN.get(home.weather, "")
            l_desc = _LIGHTING_EN.get(home.lighting, "")
            env = ", ".join(x for x in (scene_desc, l_desc, w_desc) if x)
            if env:
                parts.append(f"Scene: {env}.")

        if include_props and desk_items:
            names = ", ".join(it.display_name for it in desk_items[:2])
            parts.append(f"Props nearby: {names}.")

        if extra_prompt.strip():
            parts.append(extra_prompt.strip())
        return " ".join(parts).strip()

    @staticmethod
    def sync_to_image_generation(context: Any, wardrobe: WardrobeState) -> tuple[bool, str]:
        """
        Safely sync unlocked outfits and the dress-free base persona (`星澜_换装底模`)
        into astrbot_plugin_image_generation without breaking existing presets/personas.
        """
        if context is None or not callable(getattr(context, "get_registered_star", None)):
            return False, "宿主上下文不可用"
        try:
            meta = context.get_registered_star("astrbot_plugin_image_generation")
            if meta is None or not getattr(meta, "activated", False):
                return False, "astrbot_plugin_image_generation 未启用"
            img_plugin = getattr(meta, "star_cls", None)
            cfg_mgr = getattr(img_plugin, "config_manager", None)
            if img_plugin is None or cfg_mgr is None:
                return False, "生图插件配置管理器未就绪"

            full_cfg = cfg_mgr.export_full_config()
            pt = copy.deepcopy(full_cfg.get("prompt_templates") or {})
            personas = list(pt.get("personas") or [])
            presets = list(pt.get("preset_templates") or [])

            # Inherit reference images from existing '星澜' persona if configured
            ref_imgs: list[str] = []
            for p in personas:
                if isinstance(p, dict) and str(p.get("persona_name") or "").strip() == "星澜":
                    ref_imgs = [str(x) for x in (p.get("persona_image") or []) if str(x)]
                    break

            base_entry = {
                "__template_key": "persona",
                "persona_name": WARDROBE_BASE_PERSONA_NAME,
                "persona_prompt": XINGLAN_BASE_IDENTITY_PROMPT,
                "persona_image": ref_imgs,
            }
            replaced_base = False
            for idx, p in enumerate(personas):
                if isinstance(p, dict) and str(p.get("persona_name") or "").strip() == WARDROBE_BASE_PERSONA_NAME:
                    personas[idx] = base_entry
                    replaced_base = True
                    break
            if not replaced_base:
                personas.append(base_entry)

            # Sync each unlocked outfit as `穿搭·<name>` preset
            synced_names: set[str] = set()
            for o in wardrobe.outfits:
                if not o.unlocked:
                    continue
                pname = f"{WARDROBE_PRESET_PREFIX}{o.name}"
                synced_names.add(pname)
                entry = {
                    "__template_key": "preset",
                    "preset_name": pname,
                    "preset_prompt": f"Outfit: {o.outfit_prompt}.",
                    "preset_aspect_ratio": "不指定",
                    "preset_resolution": "不指定",
                    "preset_image": list(o.reference_images),
                }
                found = False
                for idx, pr in enumerate(presets):
                    if isinstance(pr, dict) and str(pr.get("preset_name") or "").strip() == pname:
                        presets[idx] = entry
                        found = True
                        break
                if not found:
                    presets.append(entry)

            pt["personas"] = personas
            pt["preset_templates"] = presets
            full_cfg["prompt_templates"] = pt
            cfg_mgr.save_full_config(full_cfg)
            return True, f"已同步底模「{WARDROBE_BASE_PERSONA_NAME}」与 {len(synced_names)} 套衣柜穿搭至生图插件。"
        except Exception as exc:
            logger.warning(f"[InnerHabitat] 同步衣柜到生图插件失败: {exc}")
            return False, f"同步失败：{exc}"
