import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  Bot,
  User,
  Send,
  Upload,
  Sparkles,
  Check,
  Loader2,
  Terminal,
  AlertTriangle,
  Plus,
  PanelRightClose,
  RefreshCw,
  ArrowRight,
  Clock,
} from "lucide-react";
import type { ImageryMeta } from "../hooks/useImageryUpload";
import { Button } from "./ui/button";
import { Textarea } from "./ui/textarea";
import { Logo } from "./Logo";
import { SUGGESTIONS } from "../data/rs";
import type { ChatTurn, SceneCardInfo, ThinkingStrength } from "../types";
import type { ConversationItem } from "../lib/conversations-api";
import { toolBubbleForTurn, type ToolBubble } from "../lib/agent-status";
import { GeospatialSummary } from "./GeospatialSummary";
import { Markdown } from "./Markdown";
import { fadeInUp } from "../lib/motion";
import { THINKING_SUMMARY_LABELS } from "../lib/thinking-summary";
import {
  formatRelativeTime,
  nextCreativeBatch,
  type CreativeBatch,
} from "../lib/creative-prompts";
import { useChatPanelSize } from "../hooks/useChatPanelSize";

const ANALYSIS_FALLBACK: Record<string, string> = {
  analyzing: "正在思考",
  preparing: "正在核对结果",
  answering: "正在回复",
  complete: "",
};

function tagTone(tag: string): string {
  if (/NDVI|植被|分类/i.test(tag)) return "bg-emerald-500/15 text-emerald-300";
  if (/水体|云/i.test(tag)) return "bg-sky-500/15 text-sky-300";
  if (/火点|受灾|检测/i.test(tag)) return "bg-amber-500/15 text-amber-300";
  return "bg-primary/15 text-primary";
}

function ToolBubbleCard({ bubble }: { bubble: ToolBubble }) {
  const isError = bubble.status === "error";
  return (
    <div
      data-testid="tool-bubble"
      className={`mt-2 w-fit max-w-full rounded-lg border p-2.5 ${
        isError ? "border-destructive/40 bg-destructive/5" : "border-border bg-background/50"
      }`}
    >
      <div className="flex items-start gap-2">
        <span className="inline-flex shrink-0 items-center gap-2">
          {isError ? (
            <AlertTriangle className="size-3.5 shrink-0 text-destructive" />
          ) : (
            <Terminal className="size-3.5 shrink-0 text-primary" />
          )}
          <span className="font-mono text-[12px] text-foreground">agent</span>
        </span>
        <span className="flex min-w-0 items-start gap-1.5 text-[12px] text-muted-foreground">
          {bubble.status === "running" ? (
            <Loader2 className="mt-0.5 size-3.5 shrink-0 animate-spin text-primary" />
          ) : isError ? (
            <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-destructive" />
          ) : (
            <Check className="mt-0.5 size-3.5 shrink-0 text-primary" />
          )}
          <span className={`min-w-0 break-words [overflow-wrap:anywhere] ${isError ? "text-destructive" : ""}`}>
            {bubble.label}
          </span>
        </span>
      </div>
      {bubble.status === "running" && bubble.progress && (
        <progress
          className="mt-1 w-full accent-primary"
          max={100}
          value={bubble.progress.percent}
          aria-label={bubble.label}
        />
      )}
    </div>
  );
}

function AssistantTurn({
  turn,
  streaming,
  onGenerateReport,
  reportPending,
  onScenePreview,
  onSceneImport,
}: {
  turn: ChatTurn;
  streaming: boolean;
  onGenerateReport?: (imageryId: string) => void;
  reportPending?: boolean;
  onScenePreview?: (scene: SceneCardInfo) => void;
  onSceneImport?: (sceneKey: string) => Promise<string | null>;
}) {
  const bubble = toolBubbleForTurn(turn);
  const runs = turn.toolRuns ?? [];
  const showAnalysis = turn.analysisStatus != null && !turn.content && turn.analysisStatus !== "complete";
  const analysisText = turn.analysisLabel ?? ANALYSIS_FALLBACK[turn.analysisStatus ?? ""] ?? "";
  const summaries = turn.thinkingSummary ?? [];
  const currentSummary =
    [...summaries].reverse().find((item) => item.status === "active") ??
    summaries[summaries.length - 1];
  const rollingText = currentSummary
    ? THINKING_SUMMARY_LABELS[currentSummary.stage]
    : analysisText;
  const showRollingSummary = Boolean(rollingText) && (streaming || showAnalysis);

  return (
    <div className="flex gap-2.5">
      <div
        className={`mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg ${
          turn.error ? "bg-destructive/12 text-destructive" : "bg-primary/12 text-primary"
        }`}
      >
        <Bot className="size-4" />
      </div>
      <div className="min-w-0 flex-1 max-w-full">
        {showRollingSummary && (
          <div className="mb-1.5 h-5 overflow-hidden font-mono text-[12px] leading-5" aria-live="polite">
            <AnimatePresence mode="wait" initial={false}>
              <motion.span
                key={rollingText}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.22, ease: "easeOut" }}
                className="thinking-summary-glow inline-block"
              >
                {rollingText}
              </motion.span>
            </AnimatePresence>
          </div>
        )}
        {turn.content && (
          <div
            data-testid="assistant-message-bubble"
            className={`w-fit max-w-full rounded-xl px-3 py-2 text-[13px] leading-relaxed break-words [overflow-wrap:anywhere] has-[table]:w-full has-[pre]:w-full ${
              turn.error
                ? "border border-destructive/30 bg-destructive/5 text-foreground whitespace-pre-wrap"
                : "border border-border bg-card text-card-foreground"
            }`}
          >
            {turn.error ? turn.content : <Markdown>{turn.content}</Markdown>}
            {streaming && (
              <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse bg-primary align-middle" />
            )}
          </div>
        )}
        {runs.length > 0 && streaming
          ? runs.map((run) => <ToolBubbleCard key={run.runId} bubble={run} />)
          : bubble && <ToolBubbleCard bubble={bubble} />}
        {turn.geospatialResult && (
          <GeospatialSummary
            result={turn.geospatialResult}
            onGenerateReport={onGenerateReport}
            reportPending={reportPending}
            onScenePreview={onScenePreview}
            onSceneImport={onSceneImport}
          />
        )}
        {turn.usage && !streaming && (turn.usage.total_tokens || turn.usage.input_tokens || turn.usage.output_tokens) && (
          <div className="mt-1 font-mono text-[10px] text-muted-foreground/70">
            🧮 {turn.usage.total_tokens ?? (turn.usage.input_tokens ?? 0) + (turn.usage.output_tokens ?? 0)} tokens
            {turn.usage.input_tokens != null && turn.usage.output_tokens != null
              ? `（入 ${turn.usage.input_tokens} / 出 ${turn.usage.output_tokens}）`
              : ""}
          </div>
        )}
      </div>
    </div>
  );
}

export function AgentChat({
  turns,
  loading,
  activeStream,
  hasImagery,
  imageryOptions = [],
  activeImageryId,
  onSelectImagery,
  imageryNotice,
  onLocateImagery,
  uploading,
  onSend,
  onUpload,
  onBack,
  onGenerateReport,
  reportPending,
  thinkingStrength,
  onThinkingChange,
  onScenePreview,
  onSceneImport,
  onMinimize,
  onWidthChange,
  recentConversations = [],
  recentLoading = false,
  openingConversationId = null,
  onOpenRecentConversation,
  onViewAllHistory,
}: {
  turns: ChatTurn[];
  loading: boolean;
  activeStream: boolean;
  hasImagery: boolean;
  imageryOptions?: ImageryMeta[];
  activeImageryId?: string | null;
  onSelectImagery?: (id: string) => void;
  imageryNotice?: string | null;
  onLocateImagery?: () => void;
  uploading: boolean;
  onSend: (text: string) => void;
  onUpload: () => void;
  onBack: () => void;
  onGenerateReport?: (imageryId: string) => void;
  reportPending?: boolean;
  thinkingStrength: ThinkingStrength;
  onThinkingChange: (s: ThinkingStrength) => void;
  onScenePreview?: (scene: SceneCardInfo) => void;
  onSceneImport?: (sceneKey: string) => Promise<string | null>;
  onMinimize?: () => void;
  onWidthChange?: (width: number) => void;
  recentConversations?: ConversationItem[];
  recentLoading?: boolean;
  openingConversationId?: string | null;
  onOpenRecentConversation?: (id: string) => void;
  onViewAllHistory?: () => void;
}) {
  const panel = useChatPanelSize();
  useEffect(() => {
    onWidthChange?.(panel.size.width);
  }, [panel.size.width, onWidthChange]);

  const [text, setText] = useState("");
  const [creative, setCreative] = useState<CreativeBatch>(() => nextCreativeBatch(3));
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const followBottom = useRef(true);
  const prevTurnCountRef = useRef(turns.length);
  const reduce = useReducedMotion();
  const lastId = turns.length > 0 ? turns[turns.length - 1].id : null;
  const isLanding = turns.length === 0;

  // 每次从对话回到新对话首页时自动轮换一组全新的创意标题与任务，确保不重样
  useEffect(() => {
    if (prevTurnCountRef.current > 0 && turns.length === 0) {
      setCreative(nextCreativeBatch(3));
    }
    prevTurnCountRef.current = turns.length;
  }, [turns.length]);

  useEffect(() => {
    const viewport = scrollRef.current;
    const content = contentRef.current;
    if (!viewport || !content) return;
    const follow = () => {
      if (followBottom.current) viewport.scrollTop = viewport.scrollHeight;
    };
    const observer = new ResizeObserver(follow);
    observer.observe(content);
    observer.observe(viewport);
    follow();
    return () => observer.disconnect();
  }, [isLanding]);

  useEffect(() => {
    if (!isLanding && followBottom.current && scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [turns, isLanding]);

  useEffect(() => {
    const input = inputRef.current;
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(
      Math.max(48, input.scrollHeight),
      Math.max(56, Math.min(120, panel.size.height * 0.2)),
    )}px`;
  }, [text, panel.size.width, panel.size.height]);

  const submit = () => {
    const v = text.trim();
    if (!v || loading) return;
    followBottom.current = true;
    setText("");
    onSend(v);
  };

  const handleNewChat = () => {
    setCreative(nextCreativeBatch(3));
    onBack();
  };

  const selectedImageryMeta = imageryOptions.find((m) => m.imagery_id === activeImageryId);
  const visibleHistory = recentConversations.slice(0, 4);

  return (
    <motion.div
      data-testid="chat-panel"
      style={{ width: panel.size.width, height: panel.size.height }}
      initial={{ opacity: 0, x: 28, scale: 0.985 }}
      animate={{ opacity: 1, x: 0, scale: 1 }}
      exit={{ opacity: 0, x: 28, scale: 0.985 }}
      transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
      className="absolute right-4 top-4 z-[40] flex max-w-[calc(100%-2rem)] flex-col overflow-hidden rounded-2xl border border-border bg-sidebar/95 shadow-xl shadow-black/20 backdrop-blur-xl"
    >
      <button
        type="button"
        aria-label="调整对话框宽度"
        title="拖动调整宽度，方向键微调"
        {...panel.handle("width")}
        className="absolute left-0 top-12 bottom-5 z-30 w-2 touch-none cursor-ew-resize hover:bg-primary/20 focus-visible:bg-primary/30"
      />
      <button
        type="button"
        aria-label="调整对话框高度"
        title="拖动调整高度，方向键微调"
        {...panel.handle("height")}
        className="absolute bottom-0 left-5 right-5 z-30 h-2 touch-none cursor-ns-resize hover:bg-primary/20 focus-visible:bg-primary/30"
      />
      <button
        type="button"
        aria-label="调整对话框宽高"
        title="拖动调整宽高；双击恢复默认大小"
        {...panel.handle("both")}
        onDoubleClick={panel.reset}
        className="absolute bottom-0 left-0 z-40 flex size-5 touch-none cursor-nesw-resize items-center justify-center rounded-tr bg-card text-primary hover:bg-primary/20 focus-visible:outline-primary"
      >
        ◣
      </button>

      {/* 顶部栏（方案 A：RS-Agent 居左，收起按钮居右；对话中额外保留「新对话」一键返首页） */}
      <div className="flex shrink-0 items-center gap-2.5 border-b border-border px-3.5 py-3">
        <Logo size={28} rounded="rounded-lg" />
        <div className="min-w-0 flex-1 leading-tight">
          <div
            className="truncate text-[14px] font-semibold tracking-tight text-foreground"
            style={{ fontFamily: "var(--font-display)" }}
          >
            RS-Agent
          </div>
          <div className="truncate text-[10.5px] text-muted-foreground">遥感分析助手</div>
        </div>
        {!isLanding && (
          <button
            type="button"
            onClick={handleNewChat}
            disabled={loading}
            aria-label="新对话"
            title="返回最近历史 / 新建对话"
            className="flex h-7 shrink-0 items-center gap-1 rounded-lg border border-border bg-card px-2 text-[11px] text-muted-foreground transition-colors hover:border-primary/50 hover:text-primary disabled:opacity-40"
          >
            <Plus className="size-3.5" />
            <span>新对话</span>
          </button>
        )}
        {onMinimize && (
          <button
            type="button"
            aria-label="收起对话"
            title="收起对话"
            className="grid size-7 shrink-0 place-items-center rounded-lg border border-border/80 bg-card/70 text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
            onClick={onMinimize}
          >
            <PanelRightClose className="size-4" />
          </button>
        )}
      </div>

      {/* 仅在对话进行中或已选影像时展示影像选择条，保持首页（方案 A）极简舒展 */}
      {onSelectImagery && (!isLanding || hasImagery || imageryNotice) && (
        <div className="shrink-0 min-w-0 border-b border-border px-3.5 py-1.5 text-[11px]">
          <div className="flex min-w-0 items-center gap-2">
            <label htmlFor="active-imagery" className="shrink-0 text-muted-foreground">
              当前分析影像
            </label>
            <select
              id="active-imagery"
              aria-label="当前分析影像"
              className="min-w-0 flex-1 rounded border border-border bg-card p-1 text-foreground"
              value={activeImageryId ?? ""}
              disabled={loading || uploading}
              onChange={(e) => onSelectImagery(e.target.value)}
            >
              <option value="">未选择影像</option>
              {activeImageryId && !imageryOptions.some((m) => m.imagery_id === activeImageryId) && (
                <option value={activeImageryId}>{activeImageryId}（加载中）</option>
              )}
              {imageryOptions.map((m) => (
                <option key={m.imagery_id} value={m.imagery_id}>
                  {m.filename} · {m.imagery_id}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="shrink-0 text-primary disabled:opacity-40"
              disabled={!hasImagery}
              onClick={onLocateImagery}
            >
              定位
            </button>
          </div>
          {imageryNotice && (
            <div role="status" className="mt-1 max-h-12 overflow-y-auto break-words text-amber-400">
              {imageryNotice}
            </div>
          )}
        </div>
      )}

      {/* 主体区：首页（方案 A：最近对话历史 + 动态创意区） ↔ 对话消息流 */}
      {isLanding ? (
        <div
          data-testid="chat-landing"
          className="flex min-h-0 flex-1 flex-col justify-between overflow-y-auto overflow-x-hidden px-4 py-3.5"
        >
          {/* 上半区：最近对话历史 */}
          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[12px] font-medium tracking-wide text-muted-foreground">
                最近对话历史
              </span>
              {onViewAllHistory && (
                <button
                  type="button"
                  onClick={onViewAllHistory}
                  className="text-[11px] text-primary transition-colors hover:underline"
                >
                  查看全部 →
                </button>
              )}
            </div>

            {recentLoading && visibleHistory.length === 0 ? (
              <div className="flex items-center gap-2 py-4 text-[12px] text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin text-primary" />
                <span>正在读取本地对话历史…</span>
              </div>
            ) : visibleHistory.length === 0 ? (
              <div className="rounded-xl border border-dashed border-border/80 bg-card/40 px-3 py-4 text-center text-[12px] text-muted-foreground">
                暂无历史任务，在下方开启你的第一次遥感分析
              </div>
            ) : (
              <div className="flex flex-col divide-y divide-border/70">
                {visibleHistory.map((item) => {
                  const isOpening = openingConversationId === item.id;
                  const mainTag = item.layer_tags?.[0];
                  return (
                    <button
                      key={item.id}
                      type="button"
                      disabled={Boolean(openingConversationId)}
                      onClick={() => onOpenRecentConversation?.(item.id)}
                      className="group flex w-full items-center justify-between gap-2 rounded-lg px-2 py-2.5 text-left transition-colors hover:bg-card/80 disabled:opacity-60"
                      title={
                        item.layer_count && item.layer_count > 0
                          ? `点击恢复对话与 ${item.layer_count} 个地图图层`
                          : "点击进入此历史对话"
                      }
                    >
                      <span className="min-w-0 flex-1 truncate text-[13px] font-medium text-foreground/90 group-hover:text-foreground">
                        {item.title || "未命名对话"}
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        {isOpening ? (
                          <Loader2 className="size-3.5 animate-spin text-primary" />
                        ) : (
                          <>
                            {mainTag && (
                              <span
                                className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${tagTone(mainTag)}`}
                              >
                                {mainTag}
                              </span>
                            )}
                            <span className="flex items-center gap-0.5 font-mono text-[10.5px] text-muted-foreground">
                              <Clock className="size-2.5 opacity-60" />
                              {formatRelativeTime(item.updated_at)}
                            </span>
                          </>
                        )}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {/* 中部：动态轮换创意区（每次打开平台与新对话内容不重样） */}
          <div className="my-auto flex flex-col items-center py-5 text-center">
            <div className="mb-3 grid size-9 place-items-center rounded-xl border border-primary/25 bg-primary/10 text-primary">
              <Sparkles className="size-4" />
            </div>
            <h2
              data-testid="creative-headline"
              className="text-[17px] font-semibold tracking-tight text-foreground"
              style={{ fontFamily: "var(--font-display)" }}
            >
              {creative.headline}
            </h2>
            <div className="mt-1.5 flex items-center gap-2 text-[11px] text-muted-foreground">
              <span>每次打开与新对话自动刷新灵感</span>
              <button
                type="button"
                onClick={() => setCreative(nextCreativeBatch(3))}
                className="inline-flex items-center gap-1 rounded-full border border-border bg-card px-2 py-0.5 text-[10.5px] text-foreground/80 transition-colors hover:border-primary/45 hover:text-primary"
              >
                <RefreshCw className="size-2.5" />
                换一批
              </button>
            </div>

            <div className="mt-4 flex w-full flex-col gap-2">
              {creative.ideas.map((idea) => (
                <motion.button
                  key={idea.id}
                  type="button"
                  whileHover={reduce ? undefined : { x: 2 }}
                  whileTap={reduce ? undefined : { scale: 0.99 }}
                  disabled={loading}
                  onClick={() => {
                    followBottom.current = true;
                    onSend(idea.prompt);
                  }}
                  className="group flex w-full items-center justify-between gap-2 rounded-xl border border-border bg-card/85 px-3 py-2.5 text-left text-[12.5px] text-foreground/90 transition-colors hover:border-primary/45 hover:bg-card disabled:opacity-40"
                >
                  <span className="min-w-0 flex-1 truncate">{idea.label}</span>
                  <ArrowRight className="size-3.5 shrink-0 text-primary/75 transition-transform group-hover:translate-x-0.5 group-hover:text-primary" />
                </motion.button>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <div
          ref={scrollRef}
          data-testid="chat-messages"
          className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden [overflow-anchor:none]"
          onScroll={() => {
            const v = scrollRef.current;
            if (v) followBottom.current = v.scrollHeight - v.scrollTop - v.clientHeight < 64;
          }}
        >
          <div ref={contentRef} className="flex min-w-0 flex-col gap-4 p-3.5">
            {turns.map((turn) => {
              let body: React.ReactNode;
              if (turn.role === "system") {
                body = (
                  <div className="mx-auto max-w-full break-words [overflow-wrap:anywhere] rounded-lg border border-border bg-card/60 px-3 py-1 text-center font-mono text-[10px] text-muted-foreground">
                    {turn.content}
                  </div>
                );
              } else if (turn.role === "user") {
                body = (
                  <div className="flex flex-row-reverse gap-2.5">
                    <div className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-lg bg-secondary text-secondary-foreground">
                      <User className="size-4" />
                    </div>
                    <div className="min-w-0 max-w-full">
                      <div
                        data-testid="user-message-bubble"
                        className="w-fit max-w-full rounded-xl bg-secondary px-3 py-2 text-[13px] leading-relaxed whitespace-pre-wrap break-words [overflow-wrap:anywhere] text-secondary-foreground"
                      >
                        {turn.content}
                      </div>
                    </div>
                  </div>
                );
              } else {
                body = (
                  <AssistantTurn
                    turn={turn}
                    streaming={activeStream && turn.id === lastId}
                    onGenerateReport={onGenerateReport}
                    reportPending={reportPending}
                    onScenePreview={onScenePreview}
                    onSceneImport={onSceneImport}
                  />
                );
              }
              return (
                <motion.div
                  key={turn.id}
                  variants={reduce ? undefined : fadeInUp}
                  initial={reduce ? false : "hidden"}
                  animate="show"
                >
                  {body}
                </motion.div>
              );
            })}
          </div>
        </div>
      )}

      {/* 对话中的快捷提示词 */}
      {!isLanding && hasImagery && panel.size.height >= 560 && (
        <div className="flex shrink-0 flex-wrap gap-1.5 border-t border-border px-3.5 pt-3">
          {SUGGESTIONS.map((s) => (
            <motion.button
              key={s.label}
              whileHover={reduce ? undefined : { scale: 1.04 }}
              whileTap={reduce ? undefined : { scale: 0.96 }}
              disabled={loading}
              onClick={() => {
                followBottom.current = true;
                onSend(s.label);
              }}
              className="flex items-center gap-1 rounded-full border border-border bg-card px-2.5 py-1 text-[11px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground disabled:opacity-40"
            >
              <Sparkles className="size-3" />
              {s.label}
            </motion.button>
          ))}
        </div>
      )}

      {/* 底部输入区（方案 A：突出“新对话”圆角输入框） */}
      <div className="shrink-0 border-t border-border bg-background/35 p-3 pb-4">
        {isLanding && (
          <div className="mb-1.5 flex items-center justify-between px-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => {
                handleNewChat();
                inputRef.current?.focus();
              }}
              disabled={loading}
              aria-label="新对话"
              className="font-medium text-primary transition-colors hover:text-primary/80 disabled:opacity-40"
            >
              新对话
            </button>
            <span className="truncate font-mono text-[10px] text-muted-foreground">
              {selectedImageryMeta
                ? `已载入：${selectedImageryMeta.filename}`
                : "本地 SQLite 自动保存"}
            </span>
          </div>
        )}
        <div
          className={`rounded-xl border bg-input-background transition-colors focus-within:border-primary/60 ${
            isLanding ? "border-primary/30" : "border-border"
          }`}
        >
          <Textarea
            ref={inputRef}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={2}
            placeholder={
              isLanding
                ? "输入遥感分析任务开启新对话，或上传 GeoTIFF 影像…"
                : hasImagery
                  ? "用自然语言描述分析任务…"
                  : "可直接提问，或上传影像后做遥感分析"
            }
            className="resize-none border-0 bg-transparent px-3 py-2.5 text-[13px] shadow-none focus-visible:ring-0"
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <div className="flex flex-wrap items-center gap-2 px-2 pb-2">
            <Button
              variant="outline"
              size="sm"
              onClick={onUpload}
              disabled={uploading || loading}
              className="h-7 gap-1.5 border-border bg-card px-2.5 text-[12px]"
            >
              {uploading ? <Loader2 className="size-3.5 animate-spin" /> : <Upload className="size-3.5" />}
              上传影像
            </Button>
            <span className="font-mono text-[10px] text-muted-foreground">GeoTIFF</span>
            <div
              className="flex items-center gap-0.5 rounded-md border border-border bg-card p-0.5"
              title="思考强度（影响速度与精度）"
            >
              {(["low", "medium", "max"] as ThinkingStrength[]).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => onThinkingChange(s)}
                  className={`rounded px-1.5 py-0.5 font-mono text-[10px] transition-colors ${
                    thinkingStrength === s
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {s === "low" ? "低" : s === "medium" ? "中" : "高"}
                </button>
              ))}
            </div>
            <Button
              size="sm"
              onClick={submit}
              disabled={loading}
              className="ml-auto h-7 gap-1.5 bg-primary px-3 text-[12px] text-primary-foreground hover:bg-primary/90"
            >
              {loading ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
              发送
            </Button>
          </div>
        </div>
      </div>
    </motion.div>
  );
}
