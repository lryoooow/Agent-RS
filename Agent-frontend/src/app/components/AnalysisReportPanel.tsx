import { useMemo, useState } from "react";
import {
  FileBarChart,
  Copy,
  Check,
  ImageIcon,
  Download,
  ShieldCheck,
  Layers,
  Sparkles,
  CheckCircle2,
} from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "./ui/sheet";
import { ScrollArea } from "./ui/scroll-area";
import { reportsToMarkdown, type ReportEntry } from "../lib/reports";

// 专题分析报告抽屉：结构化呈现封面摘要、KPI 指标条、分影像专题结果与复核建议，
// 支持一键复制与导出 Markdown 专题文档。所有数值均来自真实分析结果，零 mock。

function ExecBadge({ entry }: { entry: ReportEntry }) {
  if (!entry.execution) return null;
  const { mode, fallback_used } = entry.execution;
  return (
    <span className="rounded-md border border-primary/25 bg-primary/10 px-2 py-0.5 font-mono text-[10px] text-primary">
      {mode}
      {fallback_used ? " · 回退" : ""}
    </span>
  );
}

function accentForTitle(title: string): string {
  if (title.includes("变化") || title.includes("火")) return "border-l-rose-500";
  if (title.includes("水体") || title.includes("洪涝")) return "border-l-sky-400";
  if (title.includes("检测")) return "border-l-amber-400";
  if (title.includes("分割") || title.includes("分类") || title.includes("基础模型")) return "border-l-purple-400";
  if (title.includes("叠置") || title.includes("3D")) return "border-l-teal-400";
  return "border-l-emerald-400";
}

export function AnalysisReportPanel({
  open,
  onOpenChange,
  entries,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  entries: ReportEntry[];
}) {
  const [copied, setCopied] = useState(false);

  const groups = useMemo(() => {
    const map = new Map<string, ReportEntry[]>();
    for (const e of entries) {
      const arr = map.get(e.imageryId) ?? [];
      arr.push(e);
      map.set(e.imageryId, arr);
    }
    return map;
  }, [entries]);

  const totalStatsCount = useMemo(
    () => entries.reduce((sum, item) => sum + item.stats.length, 0),
    [entries],
  );

  const copyAll = async () => {
    try {
      await navigator.clipboard.writeText(reportsToMarkdown(entries));
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // 剪贴板不可用时静默失败，不阻断面板。
    }
  };

  const downloadMarkdown = () => {
    const md = reportsToMarkdown(entries);
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `agent-rs-report-${new Date().toISOString().slice(0, 10)}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-[500px] flex-col gap-0 bg-sidebar p-0 sm:max-w-[500px]">
        <SheetHeader className="border-b border-border bg-gradient-to-br from-[#0f2b46] via-[#10243a] to-sidebar px-5 py-4">
          <div className="flex items-center gap-2 text-[10px] font-semibold uppercase tracking-[0.14em] text-teal-300">
            <Sparkles className="size-3.5" />
            AGENT-RS GEOSPATIAL REPORT
          </div>
          <SheetTitle className="mt-1 flex items-center gap-2 text-[18px] text-white" style={{ fontFamily: "var(--font-display)" }}>
            <FileBarChart className="size-5 text-teal-400" />
            遥感影像综合分析报告
          </SheetTitle>
          <SheetDescription className="mt-1.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-300">
            <span>覆盖 {groups.size} 景影像 · {entries.length} 项分析</span>
            {entries.length > 0 && (
              <div className="ml-auto flex items-center gap-1.5">
                <button
                  onClick={copyAll}
                  className="flex items-center gap-1 rounded-md border border-slate-500/50 bg-slate-900/60 px-2.5 py-1 text-[11px] text-slate-100 transition-colors hover:border-teal-400 hover:text-teal-300"
                >
                  {copied ? <Check className="size-3.5 text-teal-400" /> : <Copy className="size-3.5" />}
                  {copied ? "已复制" : "复制文本"}
                </button>
                <button
                  onClick={downloadMarkdown}
                  className="flex items-center gap-1 rounded-md border border-teal-400/50 bg-teal-500/15 px-2.5 py-1 text-[11px] text-teal-200 transition-colors hover:bg-teal-500/25"
                >
                  <Download className="size-3.5" />
                  导出 MD
                </button>
              </div>
            )}
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="min-h-0 flex-1">
          <div className="flex flex-col gap-5 p-5">
            {entries.length === 0 ? (
              <div className="flex flex-col items-center gap-3 rounded-2xl border border-dashed border-border/80 bg-card/40 px-6 py-14 text-center text-muted-foreground">
                <ImageIcon className="size-8 text-primary/40" />
                <p className="text-[13px] font-medium text-foreground">暂无结构化分析结果</p>
                <p className="max-w-xs text-[11px] leading-relaxed">
                  运行影像质检、光谱指数、双期变化检测、目标检测、SAM3 / Prithvi 分割或空间叠置工具后，系统将自动在此汇总生成结构化报告与指标看板。
                </p>
              </div>
            ) : (
              <>
                {/* 一、核心 KPI 概览条 */}
                <div className="grid grid-cols-3 gap-2.5">
                  <div className="rounded-xl border border-border bg-card/80 p-3">
                    <div className="text-[10px] text-muted-foreground">涉及影像</div>
                    <div className="mt-1 font-mono text-[18px] font-semibold text-foreground">{groups.size}</div>
                    <div className="text-[10px] text-primary">景归档数据</div>
                  </div>
                  <div className="rounded-xl border border-border bg-card/80 p-3">
                    <div className="text-[10px] text-muted-foreground">完成专题分析</div>
                    <div className="mt-1 font-mono text-[18px] font-semibold text-foreground">{entries.length}</div>
                    <div className="text-[10px] text-teal-400">项真实工具产出</div>
                  </div>
                  <div className="rounded-xl border border-border bg-card/80 p-3">
                    <div className="text-[10px] text-muted-foreground">量化指标条目</div>
                    <div className="mt-1 font-mono text-[18px] font-semibold text-foreground">{totalStatsCount}</div>
                    <div className="text-[10px] text-sky-400">项可溯源数值</div>
                  </div>
                </div>

                {/* 二、执行摘要卡片 */}
                <section className="rounded-xl border border-teal-500/25 bg-teal-500/5 p-3.5">
                  <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-teal-300">
                    <CheckCircle2 className="size-4" />
                    一、执行摘要
                  </div>
                  <p className="text-[11.5px] leading-relaxed text-muted-foreground">
                    本次对话围绕 <span className="font-mono text-foreground">{groups.size}</span> 景影像共完成{" "}
                    <span className="font-mono text-foreground">{entries.length}</span> 项专题分析（涵盖{" "}
                    {Array.from(new Set(entries.map((e) => e.title))).slice(0, 4).join("、")}
                    ）。所有指标与导出产物均来自服务端真实计算，可在对话卡片中一键生成带封面、KPI 看板与专题图的 Word（.docx）正式报告。
                  </p>
                </section>

                {/* 三、分影像专题分析明细 */}
                <section className="flex flex-col gap-4">
                  <div className="flex items-center gap-1.5 text-[12px] font-semibold text-foreground">
                    <Layers className="size-4 text-primary" />
                    二、分影像专题分析明细
                  </div>
                  {[...groups.entries()].map(([imageryId, items]) => (
                    <div key={imageryId} className="flex flex-col gap-2.5">
                      <div className="flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-wider text-muted-foreground">
                        <span className="size-2 rounded-full bg-primary" />
                        影像档案 {imageryId.slice(0, 12)}
                        <span className="rounded bg-muted px-1.5 py-0.5 text-[9.5px] text-foreground">{items.length} 项</span>
                        <span className="h-px flex-1 bg-border" />
                      </div>
                      {items.map((e, idx) => (
                        <div
                          key={e.id}
                          className={`rounded-xl border border-border border-l-4 ${accentForTitle(e.title)} bg-card/90 p-3.5 shadow-sm`}
                        >
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-[10px] text-muted-foreground">0{idx + 1}</span>
                            <span className="text-[13px] font-medium text-foreground">{e.title}</span>
                            <span className="ml-auto">
                              <ExecBadge entry={e} />
                            </span>
                          </div>
                          <div className="mt-2.5 grid grid-cols-2 gap-2">
                            {e.stats.map((s, i) => (
                              <div
                                key={`${e.id}-${i}`}
                                className="flex flex-col rounded-lg border border-border/50 bg-background/50 px-2.5 py-1.5"
                              >
                                <span className="text-[10px] text-muted-foreground">{s.label}</span>
                                <span className="mt-0.5 truncate font-mono text-[11.5px] font-medium tabular-nums text-foreground">
                                  {s.value}
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  ))}
                </section>

                {/* 四、质量与复核声明 */}
                <section className="rounded-xl border border-border bg-card/60 p-3.5">
                  <div className="mb-2 flex items-center gap-1.5 text-[12px] font-semibold text-foreground">
                    <ShieldCheck className="size-4 text-amber-400" />
                    三、质量声明与业务复核建议
                  </div>
                  <ul className="list-disc space-y-1.5 pl-4 text-[11px] leading-relaxed text-muted-foreground">
                    <li>模型解译与目标检测结果受分辨率、云层遮挡与阈值影响，重点区域建议结合原始影像目视抽检。</li>
                    <li>面积统计基于影像像元或掩膜投影估算，不直接作为法定测绘或产权统计面积。</li>
                    <li>如需正式汇报材料，请在对话结果卡片点击「生成 Word 报告」导出含封面、专题图与附录的 .docx 文档。</li>
                  </ul>
                </section>
              </>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  );
}
