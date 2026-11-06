from __future__ import annotations

import os
import shutil
import struct
import tempfile
import unittest
import wave
import zlib
from typing import Any

from content_shorts import build_visual_asset, narration_expectation
import content_shorts_render as shorts_render
from content_shorts_render import RenderBlocked, build_ffmpeg_args, render_eligibility, render_image_motion


def _config(*, music_enabled: bool = False, template: str = "REVIEW_CARD_V1", voice: str = "VOICE_F_BRIGHT") -> dict[str, Any]:
    return {
        "resolved": {
            "duration": 10,
            "templateId": template,
            "storyType": "REAL_REVIEW",
            "pace": "NORMAL",
            "narrationTone": "REVIEW",
            "voice": {"voiceId": voice, "selectionSource": "USER_SELECTED"},
            "music": {"enabled": music_enabled, "mood": "CALM" if music_enabled else None, "trackId": "BGM-1" if music_enabled else None, "volume": 0.2, "ducking": True},
            "subtitle": {"enabled": False, "styleId": "BOLD", "highlightMode": "NONE"},
        }
    }


def _scene(config: dict[str, Any], order: int, *, stage: str, sec: float, actual_ms: int, text: str = "짧은 문장") -> dict[str, Any]:
    scene = {
        "order": order,
        "duration_sec": sec,
        "stage": stage,
        "caption": f"자막 {order}",
        "subtitle": f"자막 {order}",
        "voice_over": text,
        "spoken_script": text,
        "visual_prompt": f"장면 {order}",
        "visual_asset": build_visual_asset(f"/content/images/scene_{order}.png", source="AI_GENERATED", prompt=f"장면 {order}", asset_id=f"content_image:scene_{order}.png"),
    }
    expected = narration_expectation(config, scene)
    scene["narration_audio"] = {
        "status": "READY",
        "url": f"/content/assets/files/narration_{order}.wav",
        "audioAssetId": f"CA-{order}",
        "durationMs": actual_ms,
        **{key: expected[key] for key in ("generationKey", "textHash", "voiceId", "narrationTone", "model", "instructionProfileVersion", "provider")},
    }
    return scene


def _ready_pair(config: dict[str, Any] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = config or _config()
    return config, [
        _scene(config, 1, stage="HOOK", sec=4, actual_ms=2000),
        _scene(config, 2, stage="PRODUCT", sec=6, actual_ms=3000),
    ]


PRODUCT = {"product_image_url": "/content/assets/files/product.png", "product_image_path": "/data/content_assets/product.png", "source": "content_sku_asset"}


def _resolve(kind: str, url: str) -> str:
    return f"/data/{kind}/{os.path.basename(url or 'missing')}"


class EligibilityTests(unittest.TestCase):
    def test_measured_fit_with_music_disabled_is_eligible(self) -> None:
        config, scenes = _ready_pair()
        result = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertTrue(result["eligible"])
        self.assertEqual(result["timingInheritance"], "NOT_INHERITED")
        self.assertEqual(result["musicStatus"], "DISABLED")
        self.assertEqual(result["publishApproval"], "SEPARATE_FROM_RENDER_ELIGIBILITY")

    def test_scene_overflow_blocks_without_inheriting_another_pass(self) -> None:
        config, scenes = _ready_pair()
        scenes[1]["narration_audio"]["durationMs"] = 7000
        result = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertFalse(result["eligible"])
        self.assertIn("SCENE_AUDIO_FITS", [item["code"] for item in result["blockers"]])

    def test_music_pending_blocks(self) -> None:
        config, scenes = _ready_pair(_config(music_enabled=True))
        config["resolved"]["music"]["trackId"] = None
        result = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["musicStatus"], "PENDING_TRACK")

    def test_script_mismatch_blocks_until_human_accepts(self) -> None:
        config, scenes = _ready_pair()
        scenes[0]["narration_audio"]["fidelity"] = {"status": "HALLUCINATED_CONTENT", "reviewRequired": True}
        blocked = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertFalse(blocked["eligible"])
        scenes[0]["narration_audio"]["fidelity"]["humanAccepted"] = True
        accepted = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertTrue(accepted["eligible"])

    def test_missing_product_asset_blocks_product_scene(self) -> None:
        config, scenes = _ready_pair()
        result = render_eligibility(config, scenes, product_reference={}, resolve_media=_resolve)
        self.assertFalse(result["eligible"])
        self.assertIn("PRODUCT_LOCKED_ASSET", [item["code"] for item in result["blockers"]])

    def test_stale_image_blocks(self) -> None:
        config, scenes = _ready_pair()
        scenes[0]["visual_prompt"] = "바뀐 프롬프트"
        result = render_eligibility(config, scenes, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertFalse(result["eligible"])
        self.assertIn("SCENE_IMAGE_VALID", [item["code"] for item in result["blockers"]])


class CommandTests(unittest.TestCase):
    def test_command_keeps_storyboard_duration_and_does_not_change_speech_speed(self) -> None:
        config, scenes = _ready_pair()
        with tempfile.TemporaryDirectory() as work_dir:
            args = build_ffmpeg_args(
                config,
                scenes,
                output_path=os.path.join(work_dir, "out.mp4"),
                media_paths={"image:1": "/data/image/a.png", "audio:1": "/data/audio/a.wav", "image:2": "/data/image/b.png", "audio:2": "/data/audio/b.wav"},
                work_dir=work_dir,
                product_path="/data/product/product.png",
            )
        graph = args[args.index("-filter_complex") + 1]
        self.assertNotIn("atempo", graph)
        self.assertNotIn("rubberband", graph)
        self.assertIn("atrim=0:4.000", graph)
        self.assertIn("atrim=0:6.000", graph)
        self.assertIn("z='1.12'", graph)
        self.assertIn("0.08*on", graph)
        self.assertIn("comment=AI_GENERATED_VOICE_DISCLOSURE_REQUIRED", args)

    def test_drawtext_omits_fontindex_when_ffmpeg_lacks_the_option(self) -> None:
        config = _config()
        config["resolved"]["subtitle"] = {"enabled": True, "styleId": "BOLD", "highlightMode": "NONE"}
        scene = _scene(config, 1, stage="HOOK", sec=3, actual_ms=2500, text="염색 후 머릿결 고민?")
        media = {"image:1": "scene.png", "audio:1": "voice.wav"}
        previous = shorts_render._FONTINDEX_SUPPORTED
        try:
            shorts_render._FONTINDEX_SUPPORTED = False
            without = " ".join(build_ffmpeg_args(config, [scene], output_path="out.mp4", media_paths=media, work_dir=tempfile.gettempdir(), product_path=""))
            shorts_render._FONTINDEX_SUPPORTED = True
            with_index = " ".join(build_ffmpeg_args(config, [scene], output_path="out.mp4", media_paths=media, work_dir=tempfile.gettempdir(), product_path=""))
        finally:
            shorts_render._FONTINDEX_SUPPORTED = previous
        self.assertIn("drawtext=", without)
        self.assertNotIn("fontindex", without)
        self.assertIn("fontindex=0", with_index)

    def test_four_templates_select_different_motions(self) -> None:
        graphs = []
        for template in ("DYNAMIC_CUT_V1", "MAGAZINE_V1", "CLEAN_PRODUCT_V1", "REVIEW_CARD_V1"):
            config, scenes = _ready_pair(_config(template=template))
            with tempfile.TemporaryDirectory() as work_dir:
                args = build_ffmpeg_args(
                    config,
                    scenes,
                    output_path=os.path.join(work_dir, "out.mp4"),
                    media_paths={"image:1": "/data/image/a.png", "audio:1": "/data/audio/a.wav", "image:2": "/data/image/b.png", "audio:2": "/data/audio/b.wav"},
                    work_dir=work_dir,
                    product_path="/data/product/product.png",
                )
            graphs.append(args[args.index("-filter_complex") + 1])
        self.assertEqual(len(set(graphs)), 4)

    def test_render_refuses_ineligible_revision(self) -> None:
        config, scenes = _ready_pair()
        scenes[0]["narration_audio"]["durationMs"] = 9000
        with self.assertRaises(RenderBlocked):
            render_image_motion(config, scenes, output_path="unused.mp4", product_reference=PRODUCT, resolve_media=_resolve)

    def test_render_refuses_assigned_bgm_instead_of_dropping_it(self) -> None:
        config, scenes = _ready_pair(_config(music_enabled=True))
        track = {"musicId": "BGM-1", "approvalStatus": "APPROVED", "durationMs": 30000, "url": "/content/assets/files/bgm.mp3", "termsMetadata": {"commercialUseStatus": "VERIFIED_ALLOWED"}}
        with self.assertRaises(RenderBlocked) as raised:
            render_image_motion(config, scenes, output_path="unused.mp4", music_track=track, product_reference=PRODUCT, resolve_media=_resolve)
        self.assertIn("BGM_EXCLUDED_FROM_V1", [item["code"] for item in raised.exception.eligibility["blockers"]])


def _png(path: str, color: tuple[int, int, int]) -> None:
    raw = b"".join(b"\x00" + bytes(color) * 8 for _ in range(8))
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    with open(path, "wb") as handle:
        handle.write(data)


def _wav(path: str, seconds: float) -> None:
    frames = int(24000 * seconds)
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\x00\x00" * frames)


class FfmpegTests(unittest.TestCase):
    def test_synthetic_clip_matches_storyboard_duration(self) -> None:
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            self.skipTest("ffmpeg_not_installed")
        config, scenes = _ready_pair()
        with tempfile.TemporaryDirectory() as work_dir:
            for order, color in ((1, (20, 80, 160)), (2, (180, 90, 40))):
                _png(os.path.join(work_dir, f"scene_{order}.png"), color)
                _wav(os.path.join(work_dir, f"narration_{order}.wav"), 0.4 if order == 1 else 0.5)
            _png(os.path.join(work_dir, "product.png"), (240, 240, 240))
            scenes[0]["narration_audio"]["durationMs"] = 400
            scenes[1]["narration_audio"]["durationMs"] = 500
            scenes[0]["duration_sec"] = 1
            scenes[1]["duration_sec"] = 1
            config["resolved"]["duration"] = 2

            def resolve(kind: str, url: str) -> str:
                name = os.path.basename(url)
                return os.path.join(work_dir, "product.png" if kind == "product" else name)

            output = os.path.join(work_dir, "out.mp4")
            result = render_image_motion(config, scenes, output_path=output, product_reference=PRODUCT, resolve_media=resolve)
            self.assertEqual(result["speechMutation"], "NONE")
            self.assertEqual(result["bgm"], "NOT_MIXED")
            probe = shutil.which("ffprobe")
            completed = __import__("subprocess").run(
                [probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", output],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0)
            self.assertAlmostEqual(float(completed.stdout.strip()), 2.0, delta=0.15)


if __name__ == "__main__":
    unittest.main()
