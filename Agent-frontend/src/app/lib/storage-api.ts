import { apiJson } from "./http";

export interface StorageInfo {
  storage_root: string;
  db_path: string;
  db_engine: string;
  total_bytes: number;
  disk_total_bytes: number;
  disk_free_bytes: number;
  breakdown: Record<string, number>;
  is_c_drive: boolean;
  counts: {
    conversations: number;
    messages: number;
    imagery: number;
    documents: number;
    memories: number;
  };
}

export interface StorageUpdateResult extends StorageInfo {
  migrated: boolean;
  copied_files: number;
}

export interface LocalDriveInfo {
  path: string;
  label: string;
  is_system_drive: boolean;
  free_gb: number | null;
}

export interface BrowseStorageResponse {
  current_path: string;
  parent_path: string | null;
  drives: LocalDriveInfo[];
  directories: Array<{ name: string; path: string }>;
}

export async function fetchStorageInfo(): Promise<StorageInfo> {
  return apiJson<StorageInfo>("/storage");
}

export async function browseStoragePath(path?: string): Promise<BrowseStorageResponse> {
  const qs = path ? `?path=${encodeURIComponent(path)}` : "";
  return apiJson<BrowseStorageResponse>(`/storage/browse${qs}`);
}

export async function pickNativeStorageFolder(): Promise<{
  supported: boolean;
  path: string | null;
  cancelled: boolean;
}> {
  return apiJson("/storage/pick-folder", { method: "POST", timeoutMs: 125_000 });
}

export async function updateStoragePath(
  storageRoot: string,
  migrateData: boolean,
): Promise<StorageUpdateResult> {
  return apiJson<StorageUpdateResult>("/storage", {
    method: "PUT",
    json: { storage_root: storageRoot, migrate_data: migrateData },
    timeoutMs: 120_000,
  });
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 10 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}
