import { useEffect, useState, type ReactNode } from "react";
import { motion, useReducedMotion } from "motion/react";
import { Settings2, Cpu, ChevronDown, Loader2, RefreshCw, HardDrive, FolderOpen, Database, Check } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogTrigger,
  DialogFooter,
  DialogClose,
} from "./ui/dialog";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Textarea } from "./ui/textarea";
import { Switch } from "./ui/switch";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "./ui/dropdown-menu";
import { Logo } from "./Logo";
import { AuthDialog } from "./AuthDialog";
import { slideDown } from "../lib/motion";
import type { useSettings } from "../hooks/useSettings";
import type { useAuth } from "../hooks/useAuth";
import type { ThinkingStrength } from "../types";
import {
  browseStoragePath,
  fetchStorageInfo,
  formatBytes,
  pickNativeStorageFolder,
  updateStoragePath,
  type BrowseStorageResponse,
  type StorageInfo,
} from "../lib/storage-api";

type Settings = ReturnType<typeof useSettings>;
type Auth = ReturnType<typeof useAuth>;

export function TopBar({ settings, auth, navigation }: { settings: Settings; auth: Auth; navigation: ReactNode }) {
  const reduce = useReducedMotion();
  const [open, setOpen] = useState(false);
  // 草稿态：仅在保存时写回 settings，取消则丢弃。
  const [model, setModel] = useState(settings.model);
  const [system, setSystem] = useState(settings.systemPrompt);
  const [stream, setStream] = useState(settings.streamEnabled);
  const [useRag, setUseRag] = useState(settings.useRag);
  const [baseUrl, setBaseUrl] = useState(settings.providerConfig?.base_url ?? "");
  const [apiKey, setApiKey] = useState(settings.providerConfig?.api_key ?? "");
  const [thinking, setThinking] = useState<ThinkingStrength>(settings.thinkingStrength ?? "medium");
  const [tavilyApiKey, setTavilyApiKey] = useState(settings.tavilyApiKey ?? "");

  // 本地存储路径（SQLite + 影像/文档/报告统一目录）
  const [storageInfo, setStorageInfo] = useState<StorageInfo | null>(null);
  const [storagePathDraft, setStoragePathDraft] = useState("");
  const [migrateData, setMigrateData] = useState(true);
  const [storageLoading, setStorageLoading] = useState(false);
  const [storageSaving, setStorageSaving] = useState(false);
  const [storageNotice, setStorageNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [browseOpen, setBrowseOpen] = useState(false);
  const [browseData, setBrowseData] = useState<BrowseStorageResponse | null>(null);

  const loadStorage = async () => {
    setStorageLoading(true);
    setStorageNotice(null);
    try {
      const info = await fetchStorageInfo();
      setStorageInfo(info);
      setStoragePathDraft(info.storage_root);
    } catch {
      // Keep UI quiet if backend hasn't started yet
    } finally {
      setStorageLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      void loadStorage();
    } else {
      setBrowseOpen(false);
      setStorageNotice(null);
    }
  }, [open]);

  const openFolderPicker = async () => {
    setStorageNotice(null);
    try {
      const picked = await pickNativeStorageFolder();
      if (picked.supported) {
        if (picked.path) setStoragePathDraft(picked.path);
        return;
      }
    } catch {
      // Fall back to in-app directory browser
    }
    try {
      const data = await browseStoragePath(storagePathDraft || undefined);
      setBrowseData(data);
      setBrowseOpen(true);
    } catch (err) {
      setStorageNotice({ kind: "err", text: err instanceof Error ? err.message : "无法浏览本地目录" });
    }
  };

  const navigateBrowse = async (nextPath: string) => {
    try {
      const data = await browseStoragePath(nextPath);
      setBrowseData(data);
      setStoragePathDraft(data.current_path);
    } catch (err) {
      setStorageNotice({ kind: "err", text: err instanceof Error ? err.message : "目录不可访问" });
    }
  };

  const applyStoragePath = async () => {
    const target = storagePathDraft.trim();
    if (!target) {
      setStorageNotice({ kind: "err", text: "请输入有效的本地存储路径" });
      return;
    }
    setStorageSaving(true);
    setStorageNotice(null);
    try {
      const res = await updateStoragePath(target, migrateData);
      setStorageInfo(res);
      setStoragePathDraft(res.storage_root);
      setBrowseOpen(false);
      setStorageNotice({
        kind: "ok",
        text: res.migrated
          ? `已迁移 ${res.copied_files} 个文件并切换至新目录（SQLite 已热重载）`
          : "存储路径已更新并立即生效",
      });
    } catch (err) {
      setStorageNotice({
        kind: "err",
        text: err instanceof Error ? err.message : "更新存储路径失败",
      });
    } finally {
      setStorageSaving(false);
    }
  };

  const displayModel = settings.model || settings.serverConfig?.default_model || "默认模型";

  const sync = () => {
    setModel(settings.model);
    setSystem(settings.systemPrompt);
    setStream(settings.streamEnabled);
    setUseRag(settings.useRag);
    setBaseUrl(settings.providerConfig?.base_url ?? "");
    setApiKey(settings.providerConfig?.api_key ?? "");
    setThinking(settings.thinkingStrength ?? "medium");
    setTavilyApiKey(settings.tavilyApiKey ?? "");
  };

  const save = () => {
    settings.setModel(model);
    settings.setSystemPrompt(system);
    settings.setStreamEnabled(stream);
    settings.setUseRag(useRag);
    // 输入框默认空：填了就透传，留空则后端按 client_xxx or env 链回落到 .env 配置。
    settings.setProviderConfig(
      baseUrl.trim() || apiKey.trim() ? { base_url: baseUrl, api_key: apiKey } : null,
    );
    settings.setThinkingStrength(thinking);
    settings.setTavilyApiKey(tavilyApiKey.trim());
    setOpen(false);
  };

  return (
    <motion.header
      variants={reduce ? undefined : slideDown}
      initial={reduce ? false : "hidden"}
      animate="show"
      className="absolute inset-y-0 left-0 z-40 flex w-[var(--nav-width)] flex-col items-center border-r border-border bg-background/95 px-2 py-5 backdrop-blur-xl min-[1100px]:px-4"
    >
      <div data-testid="platform-brand" className="flex min-w-0 items-center gap-2.5">
        <Logo size={38} rounded="rounded-lg" />
        <div className="hidden min-w-0 leading-tight min-[1100px]:block">
          <div
            className="flex items-center gap-2 whitespace-nowrap text-[18px] font-semibold tracking-tight text-foreground"
            style={{ fontFamily: "var(--font-display)" }}
          >
            Agent-RS
          </div>
          <div className="mt-0.5 whitespace-nowrap text-[10px] tracking-wide text-muted-foreground">
            遥感分析工作平台
          </div>
        </div>
      </div>

      {navigation}

      <div className="flex w-full min-w-0 flex-col items-center gap-3 border-t border-border pt-4">
      <div className="hidden w-full min-w-0 items-center min-[1100px]:flex">
        <DropdownMenu onOpenChange={(nextOpen) => nextOpen && void settings.refreshModels()}>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="flex w-full min-w-0 items-center gap-1.5 rounded-lg border border-border bg-card/60 px-2 py-2 text-[11px] text-muted-foreground transition-colors hover:border-primary/45 hover:text-foreground"
              aria-label="选择模型"
            >
              <Cpu className="size-3.5 shrink-0 text-primary" />
              <span className="truncate text-foreground/85">{displayModel}</span>
              {settings.modelsLoading ? (
                <Loader2 className="size-3 shrink-0 animate-spin" />
              ) : (
                <ChevronDown className="size-3 shrink-0" />
              )}
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="max-h-[min(420px,70vh)] w-72">
            <DropdownMenuLabel className="flex items-center justify-between font-mono text-[11px] text-muted-foreground">
              已拉取模型
              <span>{settings.availableModels.length}</span>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            <DropdownMenuRadioGroup
              value={settings.model || "__server_default__"}
              onValueChange={(value) => settings.setModel(value === "__server_default__" ? "" : value)}
            >
              <DropdownMenuRadioItem value="__server_default__" className="font-mono text-[11px]">
                服务端默认 · {settings.serverConfig?.default_model ?? "默认模型"}
              </DropdownMenuRadioItem>
              {settings.availableModels.map((item, index) => (
                <DropdownMenuRadioItem key={item.id} value={item.id} className="font-mono text-[11px]">
                  <span className="min-w-0 flex-1 truncate" title={item.id}>{item.id}</span>
                  {index === 0 && item.created != null && (
                    <span className="rounded bg-primary/10 px-1 py-px text-[9px] text-primary">最新</span>
                  )}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
            {settings.modelsLoading && (
              <DropdownMenuItem disabled className="font-mono text-[11px]">
                <Loader2 className="animate-spin" />正在读取供应商模型…
              </DropdownMenuItem>
            )}
            {!settings.modelsLoading && settings.availableModels.length === 0 && !settings.modelsError && (
              <DropdownMenuItem disabled className="font-mono text-[11px]">暂无模型列表</DropdownMenuItem>
            )}
            {settings.modelsError && (
              <div className="px-2 py-1.5 text-[11px] leading-relaxed text-destructive">
                {settings.modelsError}
              </div>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              className="font-mono text-[11px]"
              onSelect={(event) => {
                event.preventDefault();
                void settings.refreshModels();
              }}
            >
              <RefreshCw className={settings.modelsLoading ? "animate-spin" : ""} />
              刷新模型列表
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>

      <div className="flex shrink-0 flex-col items-center gap-2 min-[1100px]:flex-row">
        <AuthDialog auth={auth} compact />
        <Dialog
          open={open}
          onOpenChange={(o) => {
            if (o) sync();
            setOpen(o);
          }}
        >
          <DialogTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              className="h-9 gap-1.5 border-border bg-card/60 text-[13px]"
              aria-label="配置"
            >
              <Settings2 className="size-3.5" />
              <span className="hidden min-[1100px]:inline">配置</span>
            </Button>
          </DialogTrigger>
        <DialogContent className="max-h-[88vh] overflow-y-auto bg-card sm:max-w-lg">
          <DialogHeader>
            <DialogTitle style={{ fontFamily: "var(--font-display)" }}>平台与智能体配置</DialogTitle>
            <DialogDescription className="font-mono text-[11px]">
              模型、本地 SQLite 存储路径与运行选项
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3 py-1">
            <Field label="Model（留空用服务端默认）">
              <Input
                value={model}
                list="agent-rs-models"
                placeholder={settings.serverConfig?.default_model ?? "默认模型"}
                onChange={(e) => setModel(e.target.value)}
                className="bg-input-background font-mono text-[12px]"
              />
              <datalist id="agent-rs-models">
                {settings.availableModels.map((item) => <option key={item.id} value={item.id} />)}
              </datalist>
            </Field>
            {settings.serverConfig?.allow_client_provider_config ? (
              <div className="grid grid-cols-2 gap-3">
                <Field label="API Key（当前用户·仅本页会话）">
                  <Input
                    type="password"
                    value={apiKey}
                    placeholder="sk-..."
                    onChange={(e) => setApiKey(e.target.value)}
                    autoComplete="off"
                    className="bg-input-background font-mono text-[12px]"
                  />
                </Field>
                <Field label="Provider Base URL（当前用户·仅本页会话）">
                  <Input
                    value={baseUrl}
                    placeholder="https://.../v1"
                    onChange={(e) => setBaseUrl(e.target.value)}
                    autoComplete="off"
                    className="bg-input-background font-mono text-[12px]"
                  />
                </Field>
              </div>
            ) : (
              <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] leading-relaxed text-muted-foreground">
                {settings.serverConfig?.api_key_configured
                  ? "模型供应商与 API Key 已由服务端统一托管（当前实例关闭了浏览器覆盖）。"
                  : "当前实例未配置服务端 API Key 且关闭了浏览器自定义覆盖；请在服务端 .env 设置 ALLOW_CLIENT_PROVIDER_CONFIG=true 或配置 AI_API_KEY。"}
              </div>
            )}
            <Field label="Tavily API Key（联网搜索）">
              <Input
                type="password"
                value={tavilyApiKey}
                placeholder={settings.serverConfig?.web_search_configured ? "服务端已配置，可留空" : "tvly-..."}
                onChange={(e) => setTavilyApiKey(e.target.value)}
                autoComplete="off"
                className="bg-input-background font-mono text-[12px]"
              />
              <p className="text-[10px] leading-relaxed text-muted-foreground">
                仅保存在当前页面内存，刷新或关闭页面后清除；不写入对话记录。
              </p>
            </Field>
            <Field label="思考强度（思考预算：影响速度与精度）">
              <div className="grid grid-cols-3 gap-2">
                {(["low", "medium", "max"] as ThinkingStrength[]).map((s) => (
                  <Button
                    key={s}
                    type="button"
                    size="sm"
                    variant={thinking === s ? "default" : "outline"}
                    className="text-[12px]"
                    onClick={() => setThinking(s)}
                  >
                    {s === "low" ? "低 · 快" : s === "medium" ? "中 · 均衡" : "高 · 深度"}
                  </Button>
                ))}
              </div>
            </Field>
            <Field label="System Prompt">
              <Textarea
                rows={3}
                value={system}
                onChange={(e) => setSystem(e.target.value)}
                className="resize-none bg-input-background text-[12px]"
              />
            </Field>
            <div className="flex items-center justify-between rounded-lg border border-border bg-input-background px-3 py-2">
              <span className="text-[12px] text-foreground">流式输出</span>
              <Switch checked={stream} onCheckedChange={setStream} />
            </div>
            <div className="flex items-center justify-between rounded-lg border border-border bg-input-background px-3 py-2">
              <span className="text-[12px] text-foreground">知识库检索 (RAG)</span>
              <Switch checked={useRag} onCheckedChange={setUseRag} />
            </div>

            {/* 本地 SQLite 数据库 & 自定义存储路径（默认自动启用，无数据库开关） */}
            <div className="flex flex-col gap-2.5 rounded-xl border border-border bg-input-background p-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[12px] font-medium text-foreground">
                  <HardDrive className="size-3.5 text-primary" />
                  <span>本地数据与存储路径</span>
                </div>
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-400">
                  <Database className="size-2.5" />
                  SQLite 本地库已启用
                </span>
              </div>
              <p className="text-[11px] leading-relaxed text-muted-foreground">
                所有对话历史、影像产物、知识库与报告均默认保存在您的本地电脑中；可自由更改至 D/E 盘等目录，避免占用 C 盘。
              </p>

              <div className="flex items-center gap-1.5">
                <Input
                  value={storagePathDraft}
                  onChange={(e) => setStoragePathDraft(e.target.value)}
                  placeholder="例如 D:\Agent-RS-Data"
                  disabled={storageLoading || storageSaving}
                  className="h-8 flex-1 bg-card font-mono text-[11.5px]"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void openFolderPicker()}
                  disabled={storageLoading || storageSaving}
                  className="h-8 shrink-0 gap-1 border-border bg-card px-2.5 text-[11.5px]"
                >
                  <FolderOpen className="size-3.5" />
                  选择目录
                </Button>
                <Button
                  type="button"
                  size="sm"
                  onClick={() => void applyStoragePath()}
                  disabled={storageLoading || storageSaving || !storagePathDraft.trim()}
                  className="h-8 shrink-0 bg-primary px-2.5 text-[11.5px] text-primary-foreground hover:bg-primary/90"
                >
                  {storageSaving ? <Loader2 className="size-3 animate-spin" /> : "应用"}
                </Button>
              </div>

              <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
                <input
                  type="checkbox"
                  checked={migrateData}
                  onChange={(e) => setMigrateData(e.target.checked)}
                  className="size-3.5 rounded border-border accent-primary"
                />
                <span>切换时自动迁移现有历史对话、遥感影像与知识库数据</span>
              </label>

              {storageInfo && (
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg bg-card/70 px-2.5 py-1.5 font-mono text-[10.5px] text-muted-foreground">
                  <span>已用 {formatBytes(storageInfo.total_bytes)}</span>
                  <span>盘可用 {formatBytes(storageInfo.disk_free_bytes)}</span>
                  <span>
                    {storageInfo.counts.conversations} 对话 · {storageInfo.counts.imagery} 影像 · {storageInfo.counts.documents} 文档
                  </span>
                  {storageInfo.is_c_drive && (
                    <span className="text-amber-400">当前位于 C 盘，建议切换至其他磁盘</span>
                  )}
                </div>
              )}

              {browseOpen && browseData && (
                <div className="flex flex-col gap-1.5 rounded-lg border border-border bg-card p-2 text-[11px]">
                  <div className="flex flex-wrap gap-1">
                    {browseData.drives.map((d) => (
                      <button
                        key={d.path}
                        type="button"
                        onClick={() => void navigateBrowse(d.path)}
                        className={`rounded border px-1.5 py-0.5 font-mono text-[10px] transition-colors ${
                          d.is_system_drive
                            ? "border-amber-500/30 text-amber-300/80 hover:border-amber-400"
                            : "border-border text-foreground hover:border-primary/50"
                        }`}
                      >
                        {d.label}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center justify-between gap-2 font-mono text-[10px] text-muted-foreground">
                    <span className="truncate">{browseData.current_path}</span>
                    {browseData.parent_path && (
                      <button
                        type="button"
                        className="shrink-0 text-primary hover:underline"
                        onClick={() => void navigateBrowse(browseData.parent_path!)}
                      >
                        上一级
                      </button>
                    )}
                  </div>
                  <div className="max-h-28 overflow-y-auto rounded bg-background/50 p-1">
                    {browseData.directories.length === 0 ? (
                      <div className="px-2 py-1 text-[10px] text-muted-foreground">暂无子目录</div>
                    ) : (
                      browseData.directories.map((dir) => (
                        <button
                          key={dir.path}
                          type="button"
                          onClick={() => void navigateBrowse(dir.path)}
                          className="flex w-full items-center gap-1.5 rounded px-2 py-1 text-left text-[11px] text-foreground hover:bg-primary/10"
                        >
                          <FolderOpen className="size-3 shrink-0 text-primary" />
                          <span className="truncate">{dir.name}</span>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              )}

              {storageNotice && (
                <div
                  className={`flex items-center gap-1.5 text-[11px] ${
                    storageNotice.kind === "ok" ? "text-emerald-400" : "text-destructive"
                  }`}
                >
                  {storageNotice.kind === "ok" && <Check className="size-3.5 shrink-0" />}
                  <span>{storageNotice.text}</span>
                </div>
              )}
            </div>

            {settings.configError && (
              <p className="font-mono text-[11px] text-destructive">{settings.configError}</p>
            )}
          </div>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button
              size="sm"
              className="bg-primary text-primary-foreground hover:bg-primary/90"
              onClick={save}
            >
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      </div>
      </div>
    </motion.header>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
        {label}
      </Label>
      {children}
    </div>
  );
}
