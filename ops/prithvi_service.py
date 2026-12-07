"""Local GPU inference microservice for IBM/NASA Prithvi-EO-2.0 (via TerraTorch).

Designed for local NVIDIA CUDA workstations (e.g. RTX 3060 12GB) and future
dedicated inference boxes. Mirrors the security contract of ops/sam3_service.py:
- Strict path allowlist under PRITHVI_ALLOWED_ROOT (validated before writing)
- Single-GPU serialization lock + inference timeout + X-Prithvi-Settled header
- Bounded pixel budget (16M pixels) to prevent OOM
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

ALLOWED_ROOT = Path(os.environ.get("PRITHVI_ALLOWED_ROOT", ".")).resolve()
MAX_PIXELS = int(os.environ.get("PRITHVI_MAX_PIXELS", str(16_000_000)))
INFERENCE_TIMEOUT_SECONDS = float(os.environ.get("PRITHVI_INFERENCE_TIMEOUT_SECONDS", "300"))

TASK_CHECKPOINTS: dict[str, str] = {
    "flood": os.environ.get(
        "PRITHVI_FLOOD_CHECKPOINT",
        "ibm-nasa-geospatial/Prithvi-EO-2.0-300M-TL-Sen1Floods11",
    ),
    "burn_scars": os.environ.get(
        "PRITHVI_BURN_CHECKPOINT",
        "ibm-nasa-geospatial/Prithvi-EO-2.0-300M-BurnScars",
    ),
    "crop_landcover": os.environ.get(
        "PRITHVI_CROP_CHECKPOINT",
        "ibm-nasa-geospatial/Prithvi-EO-2.0-300M-TL",
    ),
}

app = FastAPI(title="Agent-RS Prithvi-EO-2.0 Inference Service", docs_url=None, redoc_url=None)
_inference_lock = asyncio.Lock()
_loaded_models: dict[str, Any] = {}


class PrithviInferRequest(BaseModel):
    input_path: str = Field(min_length=1)
    output_dir: str = Field(min_length=1)
    task: Literal["flood", "burn_scars", "crop_landcover"]
    bands: list[int] = Field(min_length=6, max_length=6)


def _allowed_path(raw: str, *, directory: bool = False) -> Path:
    path = Path(raw).resolve()
    try:
        path.relative_to(ALLOWED_ROOT)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="path is outside PRITHVI_ALLOWED_ROOT") from exc
    if not directory and not path.is_file():
        raise HTTPException(status_code=400, detail="input_path must be an existing file")
    return path


def _load_model(task: str) -> Any:
    if task in _loaded_models:
        return _loaded_models[task]
    try:
        import torch
        from terratorch.models import PrithviModelFactory  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError("terratorch/torch not installed in Prithvi runtime environment") from exc
    checkpoint = TASK_CHECKPOINTS[task]
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = PrithviModelFactory.from_pretrained(checkpoint).to(device).eval()
    _loaded_models[task] = (model, device)
    return _loaded_models[task]


def _run_inference_sync(req: PrithviInferRequest, input_path: Path, output_dir: Path) -> dict[str, Any]:
    import numpy as np
    from PIL import Image
    import rasterio
    import torch

    model, device = _load_model(req.task)
    with rasterio.open(input_path) as src:
        if src.width * src.height > MAX_PIXELS:
            raise ValueError(f"input raster exceeds pixel budget ({src.width}x{src.height})")
        stack = src.read(req.bands).astype(np.float32)
        profile = src.profile.copy()

    # Normalize 6-band HLS/Sentinel-2 reflectance stack
    vmax = float(np.nanpercentile(stack, 98)) if np.isfinite(stack).any() else 1.0
    norm = np.nan_to_num(stack / max(vmax, 1e-6), nan=0.0, posinf=1.0, neginf=0.0)
    tensor = torch.from_numpy(norm).unsqueeze(0).to(device)

    with torch.inference_mode():
        logits = model(tensor)
        if hasattr(logits, "output"):
            logits = logits.output
        if logits.ndim == 4 and logits.shape[1] > 1:
            pred = torch.argmax(logits, dim=1).squeeze(0).cpu().numpy().astype(np.uint8)
        else:
            pred = (torch.sigmoid(logits).squeeze().cpu().numpy() >= 0.5).astype(np.uint8)

    output_dir.mkdir(parents=True, exist_ok=True)
    tif_name = f"prithvi_{req.task}.tif"
    png_name = f"prithvi_{req.task}.png"
    profile.update(count=1, dtype="uint8", nodata=0, compress="deflate")
    with rasterio.open(output_dir / tif_name, "w", **profile) as dst:
        dst.write(pred, 1)

    color_map = {
        "flood": (37, 99, 235, 210),
        "burn_scars": (220, 38, 38, 215),
        "crop_landcover": (22, 163, 74, 195),
    }
    rgba = np.zeros((pred.shape[0], pred.shape[1], 4), dtype=np.uint8)
    rgba[pred > 0] = color_map[req.task]
    img = Image.fromarray(rgba, mode="RGBA")
    if max(pred.shape[0], pred.shape[1]) > 2048:
        img.thumbnail((2048, 2048), Image.Resampling.NEAREST)
    img.save(output_dir / png_name, format="PNG")

    pos_pixels = int(np.sum(pred > 0))
    total_pixels = int(pred.size)
    return {
        "task": req.task,
        "checkpoint": TASK_CHECKPOINTS[req.task],
        "device": device,
        "mask_tif": tif_name,
        "overlay_png": png_name,
        "positive_pixels": pos_pixels,
        "total_pixels": total_pixels,
        "positive_ratio": round(pos_pixels / max(1, total_pixels), 4),
    }


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "model": "Prithvi-EO-2.0",
        "tasks": list(TASK_CHECKPOINTS.keys()),
        "loaded_tasks": list(_loaded_models.keys()),
    }


@app.post("/infer")
async def infer(request: PrithviInferRequest, response: Response) -> dict[str, Any]:
    input_path = _allowed_path(request.input_path)
    output_dir = _allowed_path(request.output_dir, directory=True)
    if output_dir != input_path.parent and output_dir.parent != input_path.parent:
        raise HTTPException(status_code=400, detail="output_dir must be within the input imagery directory")
    async with _inference_lock:
        task = asyncio.create_task(asyncio.to_thread(_run_inference_sync, request, input_path, output_dir))
        try:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=INFERENCE_TIMEOUT_SECONDS)
            response.headers["X-Prithvi-Settled"] = "1"
            return result
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="Prithvi inference timed out") from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Prithvi inference failed: {type(exc).__name__}",
                headers={"X-Prithvi-Settled": "1"},
            ) from exc
