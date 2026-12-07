// 卫星影像检索 API（免账号公共数据源：Sentinel-2 / Landsat）。
// 统一走 lib/http.ts 客户端：同源 cookie、错误归一、按调用点超时。
import { apiFetch } from "./http";
export { absoluteUrl } from "./urls";

export interface SceneCard {
  key: string;
  satellite: string;
  item_id: string;
  datetime: string;
  cloud_cover: number | null;
  bbox: number[];
  resolution_m: number | null;
  display_name: string;
  preview_url: string;
  download_url: string;
}

export interface SceneSearchResponse {
  scenes: SceneCard[];
  notes: string[];
  resolved_bbox?: number[];
}

export interface SceneSearchParams {
  bbox?: number[];
  place?: string;
  start_date?: string;
  end_date?: string;
  cloud_max?: number;
  source?: "auto" | "sentinel2" | "landsat";
  limit?: number;
}

export async function searchImagery(params: SceneSearchParams): Promise<SceneSearchResponse> {
  // STAC 双源检索可能要几十秒（远端超时上限 20s×2 源），放宽到 60s。
  const response = await apiFetch("/scenes/search", {
    method: "POST",
    json: params,
    timeoutMs: 60_000,
  });
  return (await response.json()) as SceneSearchResponse;
}

export interface SceneImportResponse {
  imagery_id: string;
  item_id: string;
  satellite: string;
  band_roles: Record<string, number>;
}

export async function importScene(sceneKey: string, bbox?: number[]): Promise<SceneImportResponse> {
  // 远程合成多波段 GeoTIFF 是重活，放宽到 5 分钟防止网络波动提前中断。
  // 传入检索范围 bbox 时按目标区域裁剪合成，既保留原生 10m 清晰度又可将耗时从分钟级降至十余秒。
  const response = await apiFetch(`/scenes/${sceneKey}/import`, {
    method: "POST",
    ...(bbox && bbox.length === 4 ? { json: { bbox } } : {}),
    timeoutMs: 300_000,
  });
  return (await response.json()) as SceneImportResponse;
}

/**
 * Load a protected scene preview through the shared API client.  Returning a
 * Blob lets the catalogue map surface authentication, timeout and rendering
 * failures before it claims the scene is visible.
 */
export async function fetchScenePreview(
  previewUrl: string,
  options?: { signal?: AbortSignal },
): Promise<Blob> {
  const path = previewUrl.startsWith("/api/") ? previewUrl.slice(4) : previewUrl;
  if (/^https?:\/\//i.test(path)) {
    throw new Error("影像预览地址必须来自当前平台。");
  }
  const response = await apiFetch(path, {
    // RGB can retry a failed band once (default HTTP timeout 20s), and a
    // thumbnail may already be generating the same preview. Leave room for
    // recovery instead of timing out a successful response after 60s.
    timeoutMs: 150_000,
    signal: options?.signal,
    retryOnNetworkError: true,
  });
  const blob = await response.blob();
  if (!blob.type.startsWith("image/")) {
    throw new Error("影像预览响应格式异常。");
  }
  return blob;
}

// 下载场景 TIF：fetch → blob → 保存。
// 不用 <a href> 直跳：首次下载需服务端远程合成（可达数十秒），anchor 导航
// 零反馈零错误呈现，用户只会觉得"点了没反应"；fetch 版本可给 loading、
// 错误与超时（180s，合成是重活），scene.tif 有磁盘缓存所以二次下载很快。
export async function downloadSceneTif(
  sceneKey: string,
  itemId: string,
  options?: { signal?: AbortSignal },
): Promise<{ filename: string; sizeBytes: number }> {
  const response = await apiFetch(`/scenes/${sceneKey}/download`, {
    timeoutMs: 300_000,
    signal: options?.signal,
    retryOnNetworkError: false,
  });
  const blob = await response.blob();
  const filename = `${itemId}.tif`;
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
  return { filename, sizeBytes: blob.size };
}
