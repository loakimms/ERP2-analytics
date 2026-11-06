"""image_motion_v1 renderer.

Storyboard duration is the timeline. This module does not shorten narration,
change speech speed, cut speech, or reallocate scene time. A revision renders
only after render_eligibility() passes on that revision's own measured audio.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import uuid
from typing import Any, Callable

from content_shorts import (
    STAGES,
    VISUAL_TEMPLATES,
    is_asset_reference,
    music_status_for,
    narration_timeline,
    scene_narration_state,
    scene_narration_timing,
    scene_visual_asset_state,
    voice_provider,
)

_TEMPLATE_BY_ID = {item["id"]: item for item in VISUAL_TEMPLATES}

RENDERER_ID = "image_motion_v1"
RENDER_CONTRACT = "shorts_render_eligibility_v1"
WIDTH = 1080
HEIGHT = 1920
FPS = 30
MEDIA_RESOLVER = Callable[[str, str], str | None]

_MOTION = {
    "zoom_in": "z='min(1.0+0.18*on/{den}\\,1.18)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'",
    "zoom_out": "z='max(1.18-0.18*on/{den}\\,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'",
    "zoom_in_slow": "z='min(1.0+0.08*on/{den}\\,1.08)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'",
    "pan_left": "z='1.15':x='(iw-iw/zoom)*on/{den}':y='(ih-ih/zoom)/2'",
    "pan_right": "z='1.15':x='(iw-iw/zoom)*(1-on/{den})':y='(ih-ih/zoom)/2'",
    "pan_up": "z='1.15':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*(1-on/{den})'",
    "slide_up": "z='1.12':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*(1-on/{den})'",
}
_FORBIDDEN_FILTERS = ("atempo", "rubberband", "asetrate", "atempo")


class RenderBlocked(RuntimeError):
    def __init__(self, eligibility: dict[str, Any]):
        self.eligibility = eligibility
        failed = [item["code"] for item in eligibility.get("blockers") or []]
        super().__init__("render_blocked:" + ",".join(failed))


def _check(code: str, passed: bool, detail: str = "") -> dict[str, Any]:
    return {"code": code, "status": "PASS" if passed else "FAIL", "detail": detail}


def _scene_sec(scene: dict[str, Any], fallback: float) -> float:
    try:
        return float(scene.get("duration_sec") or scene.get("durationSec") or fallback)
    except (TypeError, ValueError):
        return fallback


def _fidelity_accepted(fidelity: dict[str, Any]) -> bool:
    if fidelity.get("humanAccepted") is True:
        return True
    return str(fidelity.get("humanDecision") or "").upper() == "APPROVED"


def render_eligibility(
    config: dict[str, Any] | None,
    scenes: list[Any] | None,
    *,
    music_track: dict[str, Any] | None = None,
    product_reference: dict[str, Any] | None = None,
    resolve_media: MEDIA_RESOLVER | None = None,
) -> dict[str, Any]:
    """Judge one revision by its own assets. A previous PASS is not inherited."""
    source = [scene for scene in (scenes or []) if isinstance(scene, dict)]
    resolved = (config or {}).get("resolved") if isinstance((config or {}).get("resolved"), dict) else {}
    voice = resolved.get("voice") if isinstance(resolved.get("voice"), dict) else {}
    voice_id = str(voice.get("voiceId") or "")
    provider = voice_provider(voice_id) if voice_id else ""
    product_url = str((product_reference or {}).get("product_image_url") or "")
    product_path = str((product_reference or {}).get("product_image_path") or "")
    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    image_bad: list[str] = []
    audio_bad: list[str] = []
    unmeasured: list[str] = []
    overflow: list[str] = []
    mismatch: list[str] = []
    missing_files: list[str] = []
    product_scenes: list[str] = []

    for idx, scene in enumerate(source):
        order = str(scene.get("order") or idx + 1)
        sec = _scene_sec(scene, 0)
        visual = scene_visual_asset_state(scene)
        if visual["status"] != "VALID":
            image_bad.append(f"{order}:{visual['status']}")
        elif resolve_media is not None:
            url = str((visual.get("asset") or {}).get("url") or "")
            if not resolve_media("image", url):
                missing_files.append(f"image:{order}")
        narration = scene_narration_state(scene, config)
        timing = scene_narration_timing(scene, config, sec, state=narration)
        entries.append(timing)
        if narration["status"] != "READY":
            audio_bad.append(f"{order}:{narration['status']}")
        elif timing.get("timingAuthority") != "ACTUAL":
            unmeasured.append(order)
        elif timing.get("timingStatus") == "OVERFLOW":
            overflow.append(f"{order}:{timing.get('gapMs')}")
        elif resolve_media is not None:
            url = str((narration.get("asset") or {}).get("url") or "")
            if not resolve_media("audio", url):
                missing_files.append(f"audio:{order}")
        fidelity = (narration.get("asset") or {}).get("fidelity") if narration["status"] == "READY" else None
        if isinstance(fidelity, dict) and fidelity.get("reviewRequired") and not _fidelity_accepted(fidelity):
            mismatch.append(f"{order}:{fidelity.get('status')}")
        elif not isinstance(fidelity, dict):
            warnings.append({"code": "FIDELITY_NOT_ASSESSED", "scene": order})
        stage = str(scene.get("stage") or "").upper()
        if STAGES.get(stage, {}).get("product"):
            product_scenes.append(order)

    music_state = music_status_for(config, music_track)
    total = narration_timeline(entries, resolved.get("duration") or sum(_scene_sec(scene, 0) for scene in source))
    total_ok = total.get("totalTimingAuthority") == "ACTUAL" and total.get("totalTimingStatus") in ("FIT", "SHORT")
    product_ok = True
    product_detail = "NO_PRODUCT_STAGE"
    if product_scenes:
        product_ok = is_asset_reference(product_url)
        product_detail = product_url if product_ok else "PRODUCT_LOCKED_ASSET_MISSING"
        if product_ok and resolve_media is not None and not resolve_media("product", product_path or product_url):
            product_ok = False
            missing_files.append("product")
    checks.extend([
        _check("SCENE_IMAGE_VALID", not image_bad and bool(source), ",".join(image_bad)),
        _check("NARRATION_READY", not audio_bad and bool(source), ",".join(audio_bad)),
        _check("NARRATION_MEASURED", not unmeasured and bool(source), ",".join(unmeasured)),
        _check("SCENE_AUDIO_FITS", not overflow and bool(source), ",".join(overflow)),
        _check("TOTAL_AUDIO_FITS", total_ok, f"{total.get('totalTimingAuthority')}:{total.get('totalTimingStatus')}"),
        _check("SCRIPT_MISMATCH_APPROVED", not mismatch, ",".join(mismatch)),
        _check("BGM_NONE_OR_ELIGIBLE", music_state in ("DISABLED", "READY"), music_state),
        _check("PRODUCT_LOCKED_ASSET", product_ok, product_detail),
        _check("MEDIA_FILES_PRESENT", not missing_files, ",".join(missing_files)),
    ])
    blockers = [item for item in checks if item["status"] != "PASS"]
    return {
        "contract": RENDER_CONTRACT,
        "renderer": RENDERER_ID,
        "eligible": not blockers,
        "timingInheritance": "NOT_INHERITED",
        "voice": {"voiceId": voice_id, "provider": provider},
        "musicStatus": music_state,
        "timeline": total,
        "checks": checks,
        "blockers": blockers,
        "warnings": warnings,
        "publishApproval": "SEPARATE_FROM_RENDER_ELIGIBILITY",
    }


def _ff_escape(path: str) -> str:
    return path.replace("\\", "/").replace(":", "\\:").replace("'", r"\'")


_FONTINDEX_SUPPORTED: bool | None = None


def _drawtext_supports_fontindex(ffmpeg_bin: str = "ffmpeg") -> bool:
    """ffmpeg 4.4 drawtext has no fontindex option. TTC files still open at face 0."""
    global _FONTINDEX_SUPPORTED
    if _FONTINDEX_SUPPORTED is not None:
        return _FONTINDEX_SUPPORTED
    try:
        completed = subprocess.run([ffmpeg_bin, "-hide_banner", "-h", "filter=drawtext"], capture_output=True, text=True, timeout=15)
        text = (completed.stdout or "") + (completed.stderr or "")
        _FONTINDEX_SUPPORTED = "fontindex" in text
    except (OSError, subprocess.SubprocessError):
        _FONTINDEX_SUPPORTED = False
    return _FONTINDEX_SUPPORTED


def _font_file() -> str:
    configured = os.getenv("CONTENT_SHORTS_SUBTITLE_FONT") or ""
    candidates = [
        configured,
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/unifont/unifont.ttf",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    raise RenderBlocked({"eligible": False, "blockers": [{"code": "SUBTITLE_FONT_MISSING", "status": "FAIL", "detail": "CONTENT_SHORTS_SUBTITLE_FONT"}]})


def _motion_expr(motion: str, frames: int) -> str:
    template = _MOTION.get(motion) or _MOTION["zoom_in"]
    return template.format(den=max(frames - 1, 1))


def _subtitle_y(position: str) -> str:
    if position == "top":
        return "160"
    if position == "center":
        return "(h-text_h)/2"
    if position == "card":
        return "h*0.62"
    return "h-220"


def build_ffmpeg_args(
    config: dict[str, Any],
    scenes: list[dict[str, Any]],
    *,
    output_path: str,
    media_paths: dict[str, str],
    work_dir: str,
    product_path: str = "",
) -> list[str]:
    """Build the exact ffmpeg invocation. Speech speed and speech cutting are absent."""
    resolved = config.get("resolved") if isinstance(config.get("resolved"), dict) else {}
    template = _TEMPLATE_BY_ID.get(str(resolved.get("templateId") or ""), VISUAL_TEMPLATES[0])
    subtitle_cfg = resolved.get("subtitle") if isinstance(resolved.get("subtitle"), dict) else {}
    motions = list(template.get("motion") or ["zoom_in"])
    font = _font_file() if subtitle_cfg.get("enabled") is not False else ""
    font_index = ":fontindex=0" if font.lower().endswith(".ttc") and _drawtext_supports_fontindex() else ""
    product_scenes = [scene for scene in scenes if STAGES.get(str(scene.get("stage") or "").upper(), {}).get("product")]
    use_product = bool(product_path and product_scenes)
    args = ["ffmpeg", "-y"]
    filter_parts: list[str] = []
    video_labels: list[str] = []
    audio_labels: list[str] = []
    product_slot = 0
    for idx, scene in enumerate(scenes):
        order = str(scene.get("order") or idx + 1)
        sec = _scene_sec(scene, 0)
        frames = max(1, int(round(sec * FPS)))
        image = media_paths[f"image:{order}"]
        audio = media_paths[f"audio:{order}"]
        args.extend(["-loop", "1", "-framerate", str(FPS), "-t", f"{sec:.3f}", "-i", image])
        args.extend(["-i", audio])
        image_index = idx * 2
        audio_index = image_index + 1
        motion = _motion_expr(str(motions[idx % len(motions)]), frames)
        chain = (
            f"[{image_index}:v]scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,"
            f"zoompan={motion}:d=1:s={WIDTH}x{HEIGHT}:fps={FPS}"
        )
        if font:
            text = str(scene.get("caption") or scene.get("subtitle") or "")
            text_path = os.path.join(work_dir, f"subtitle_{order}.txt")
            with open(text_path, "w", encoding="utf-8") as handle:
                handle.write(text)
            chain += (
                f",drawtext=fontfile='{_ff_escape(font)}'{font_index}:textfile='{_ff_escape(text_path)}':"
                f"fontsize=54:fontcolor=white:borderw=3:bordercolor=black@0.8:"
                f"x=(w-text_w)/2:y={_subtitle_y(str(template.get('subtitlePosition') or 'bottom'))}"
            )
        stage = str(scene.get("stage") or "").upper()
        label = f"v{idx}"
        if use_product and STAGES.get(stage, {}).get("product"):
            chain += f"[{label}src]"
            filter_parts.append(chain)
            filter_parts.append(
                f"[{label}src][product{product_slot}]overlay=x=(W-w)/2:y=H-h-120:format=auto:shortest=1[{label}]"
            )
            product_slot += 1
        else:
            chain += f"[{label}]"
            filter_parts.append(chain)
        video_labels.append(f"[{label}]")
        audio_labels.append(f"[a{idx}]")
        filter_parts.append(f"[{audio_index}:a]apad,atrim=0:{sec:.3f},asetpts=PTS-STARTPTS[a{idx}]")
    if use_product:
        total_sec = sum(_scene_sec(scene, 0) for scene in scenes)
        args.extend(["-loop", "1", "-framerate", str(FPS), "-t", f"{total_sec:.3f}", "-i", product_path])
        product_index = len(scenes) * 2
        split = "".join(f"[product{slot}]" for slot in range(product_slot))
        filter_parts.insert(0, f"[{product_index}:v]scale=480:-1,split={product_slot}{split}")
    count = len(scenes)
    filter_parts.append(f"{''.join(video_labels)}concat=n={count}:v=1:a=0[vout]")
    filter_parts.append(f"{''.join(audio_labels)}concat=n={count}:v=0:a=1[aout]")
    graph = ";".join(filter_parts)
    lowered = graph.lower()
    if any(token in lowered for token in ("atempo", "rubberband", "asetrate")):
        raise RuntimeError("speech_speed_filter_forbidden")
    args.extend([
        "-filter_complex", graph,
        "-map", "[vout]", "-map", "[aout]",
        "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "48000",
        "-movflags", "+faststart",
        "-metadata", "comment=AI_GENERATED_VOICE_DISCLOSURE_REQUIRED",
        "-metadata", f"description={RENDERER_ID}",
        output_path,
    ])
    return args


def render_image_motion(
    config: dict[str, Any] | None,
    scenes: list[Any] | None,
    *,
    output_path: str,
    music_track: dict[str, Any] | None = None,
    product_reference: dict[str, Any] | None = None,
    resolve_media: MEDIA_RESOLVER,
    ffmpeg_bin: str = "ffmpeg",
    mix_bgm: bool = False,
) -> dict[str, Any]:
    eligibility = render_eligibility(
        config, scenes, music_track=music_track, product_reference=product_reference, resolve_media=resolve_media,
    )
    if not eligibility["eligible"]:
        raise RenderBlocked(eligibility)
    if mix_bgm or eligibility["musicStatus"] != "DISABLED":
        blocked = dict(eligibility)
        blocked["eligible"] = False
        blocked["blockers"] = list(eligibility["blockers"]) + [_check("BGM_EXCLUDED_FROM_V1", False, eligibility["musicStatus"])]
        raise RenderBlocked(blocked)
    source = [scene for scene in (scenes or []) if isinstance(scene, dict)]
    media_paths: dict[str, str] = {}
    product_path = ""
    for idx, scene in enumerate(source):
        order = str(scene.get("order") or idx + 1)
        sec = _scene_sec(scene, 0)
        visual = scene_visual_asset_state(scene)
        narration = scene_narration_state(scene, config)
        timing = scene_narration_timing(scene, config, sec, state=narration)
        actual = int(timing.get("actualNarrationDurationMs") or 0)
        target = int(round(sec * 1000))
        if actual > target:
            raise RenderBlocked(eligibility)
        image_url = str((visual.get("asset") or {}).get("url") or "")
        audio_url = str((narration.get("asset") or {}).get("url") or "")
        image_path = resolve_media("image", image_url)
        audio_path = resolve_media("audio", audio_url)
        if not image_path or not audio_path:
            raise RenderBlocked(eligibility)
        media_paths[f"image:{order}"] = image_path
        media_paths[f"audio:{order}"] = audio_path
        if STAGES.get(str(scene.get("stage") or "").upper(), {}).get("product"):
            product_path = resolve_media("product", str((product_reference or {}).get("product_image_path") or (product_reference or {}).get("product_image_url") or "")) or ""
    if shutil.which(ffmpeg_bin) is None and not os.path.isfile(ffmpeg_bin):
        raise RuntimeError("ffmpeg_not_installed")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)) or ".", exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="shorts_render_") as work_dir:
        args = build_ffmpeg_args(config or {}, source, output_path=output_path, media_paths=media_paths, work_dir=work_dir, product_path=product_path)
        args[0] = ffmpeg_bin
        completed = subprocess.run(args, capture_output=True, text=True, timeout=300, check=False)
        if completed.returncode != 0 or not os.path.isfile(output_path):
            detail = (completed.stderr or completed.stdout or "")[-1200:]
            raise RuntimeError("ffmpeg_failed:" + detail)
    return {
        "renderer": RENDERER_ID,
        "outputPath": output_path,
        "eligibility": eligibility,
        "speechMutation": "NONE",
        "bgm": "NOT_MIXED",
        "aiVoiceDisclosure": {"aiGenerated": True, "disclosureRequired": True, "location": "mp4_metadata_comment"},
        "publishApproval": "NOT_GRANTED",
    }


def new_render_id() -> str:
    return f"SR-{uuid.uuid4().hex[:12]}"


def register_shorts_render_routes(app, *, get_db_dep) -> None:
    from fastapi import Depends, HTTPException
    from sqlalchemy.orm import Session

    from content_center_assets import content_asset_dir, content_asset_path
    from content_image_generation import content_image_path
    from content_product_image_reference import sku_product_image_reference
    from content_shorts_audio import get_music_track, _register
    from db import ContentArtifact

    def _artifact(db: Session, artifact_id: str) -> ContentArtifact:
        row = db.get(ContentArtifact, str(artifact_id or "").strip())
        if row is None or str(row.channel or "").lower() != "shorts":
            raise HTTPException(status_code=404, detail="shorts_artifact_not_found")
        return row

    def _body(row: ContentArtifact) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        import json
        body = json.loads(row.body_json or "{}")
        config = body.get("shorts_generation_config") if isinstance(body.get("shorts_generation_config"), dict) else {}
        container = body.get("shorts") if isinstance(body.get("shorts"), dict) else body
        scenes = container.get("scenes") if isinstance(container, dict) and isinstance(container.get("scenes"), list) else []
        return config, [scene for scene in scenes if isinstance(scene, dict)]

    def _resolve(kind: str, url: str) -> str | None:
        name = os.path.basename(str(url or ""))
        if kind == "image":
            path = content_image_path(name)
        elif kind == "product" and os.path.isabs(str(url or "")):
            path = str(url)
        else:
            path = content_asset_path(name)
        return path if os.path.isfile(path) and os.path.getsize(path) > 0 else None

    def _judge(db: Session, row: ContentArtifact) -> dict[str, Any]:
        config, scenes = _body(row)
        music = ((config.get("resolved") or {}).get("music") or {}) if isinstance(config.get("resolved"), dict) else {}
        track = get_music_track(db, str(music.get("trackId") or "")) if music.get("trackId") else None
        product = sku_product_image_reference(db, row.sku_id)
        return render_eligibility(config, scenes, music_track=track, product_reference=product, resolve_media=_resolve)

    @app.get("/content/shorts/artifacts/{artifact_id}/render-eligibility")
    def get_shorts_render_eligibility(artifact_id: str, db: Session = Depends(get_db_dep)):
        row = _artifact(db, artifact_id)
        return {"ok": True, "artifactId": row.artifact_id, **_judge(db, row)}

    @app.post("/content/shorts/artifacts/{artifact_id}/render")
    def post_shorts_render(artifact_id: str, db: Session = Depends(get_db_dep)):
        row = _artifact(db, artifact_id)
        eligibility = _judge(db, row)
        if not eligibility["eligible"]:
            raise HTTPException(status_code=409, detail={"message": "render_blocked", "eligibility": eligibility})
        config, scenes = _body(row)
        product = sku_product_image_reference(db, row.sku_id)
        output = os.path.join(content_asset_dir(), f"shorts_render_{row.artifact_id}_{uuid.uuid4().hex}.mp4")
        try:
            result = render_image_motion(
                config, scenes, output_path=output, product_reference=product, resolve_media=_resolve, mix_bgm=False,
            )
        except RenderBlocked as exc:
            raise HTTPException(status_code=409, detail={"message": str(exc), "eligibility": exc.eligibility}) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc
        filename = os.path.basename(output)
        url = f"/content/assets/files/{filename}"
        asset = _register(
            db,
            asset_id=new_render_id(),
            sku=row.sku_id,
            asset_type="shorts_render_mp4",
            group_key=row.artifact_id,
            category=RENDERER_ID,
            keywords="image_motion_v1",
            filename=filename,
            path=output,
            url=url,
            mime="video/mp4",
            status="RENDERED_NOT_PUBLISH_APPROVED",
            meta={**result, "artifactId": row.artifact_id, "publishApproval": "NOT_GRANTED"},
        )
        return {"ok": True, "artifactId": row.artifact_id, "url": url, "assetId": asset.asset_id, "render": result}
