import { useState } from "react";
import { motion, AnimatePresence } from "motion/react";
import {
  Eye,
  EyeOff,
  Trash2,
  Image as ImageIcon,
  ChevronDown,
  Layers,
  PanelRightClose,
  LocateFixed,
} from "lucide-react";
import { Slider } from "./ui/slider";
import { type RSLayer } from "../lib/layers";
import { useLayerPanelSize } from "../hooks/useLayerPanelSize";

function LegendRow({ color, label }: { color: string; label: string }) {
  return (
    <div className="flex min-w-0 items-start gap-2 py-0.5">
      <span
        className="size-3 shrink-0 rounded-[3px] ring-1 ring-white/10"
        style={{ background: color }}
      />
      <span className="min-w-0 break-words font-mono text-[11px] text-muted-foreground [overflow-wrap:anywhere]">{label}</span>
    </div>
  );
}

function LayerCard({
  layer,
  onToggle,
  onOpacity,
  onRemove,
  onLocate,
}: {
  layer: RSLayer;
  onToggle: () => void;
  onOpacity: (v: number) => void;
  onRemove: () => void;
  onLocate?: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className={`min-w-0 rounded-xl border bg-card transition-opacity ${
        layer.visible ? "border-border opacity-100" : "border-border/60 opacity-65"
      }`}
    >
      <div className="flex min-w-0 items-start gap-2 px-2.5 py-2">
        <span
          className="mt-1 size-2.5 shrink-0 rounded-[3px]"
          style={{ background: layer.visible ? layer.color : "rgba(138,141,147,0.45)" }}
        />
        <div className="min-w-0 flex-1 leading-tight">
          <div className="break-words text-[12.5px] text-foreground [overflow-wrap:anywhere]">{layer.name}</div>
          <div className="break-words font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]">
            {layer.sublabel}
          </div>
        </div>
        {onLocate && layer.bounds && layer.bounds.length === 4 && (
          <button
            type="button"
            onClick={onLocate}
            aria-label={`定位${layer.name} ${layer.id}`}
            title="缩放到此图层范围"
            className="grid size-6 place-items-center rounded text-muted-foreground transition-colors hover:text-primary"
          >
            <LocateFixed className="size-3.5" />
          </button>
        )}
        <button
          type="button"
          onClick={onToggle}
          aria-label={`${layer.visible ? "隐藏" : "显示"}${layer.name} ${layer.id}`}
          title={layer.visible ? "关闭图层显示" : "展开图层显示"}
          className={`grid size-6 place-items-center rounded transition-colors ${
            layer.visible
              ? "text-primary hover:bg-primary/10"
              : "text-muted-foreground hover:bg-muted hover:text-foreground"
          }`}
        >
          {layer.visible ? <Eye className="size-3.5" /> : <EyeOff className="size-3.5" />}
        </button>
        {layer.kind !== "imagery" && (
          <button
            type="button"
            onClick={onRemove}
            aria-label={`移除${layer.name} ${layer.id}`}
            title="移除此图层"
            className="grid size-6 place-items-center rounded text-muted-foreground transition-colors hover:text-destructive"
          >
            <Trash2 className="size-3.5" />
          </button>
        )}
      </div>

      <div className="px-2.5 pb-2">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[10px] text-muted-foreground">不透明</span>
          <Slider
            aria-label={`${layer.name}不透明度`}
            value={[Math.round(layer.opacity * 100)]}
            max={100}
            step={1}
            onValueChange={(v) => onOpacity(v[0] / 100)}
            className="flex-1"
          />
          <span className="w-8 text-right font-mono text-[10px] tabular-nums text-foreground">
            {Math.round(layer.opacity * 100)}%
          </span>
        </div>

        {layer.legend && (
          <>
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="mt-2 flex w-full items-center gap-1 font-mono text-[10px] uppercase tracking-wider text-muted-foreground transition-colors hover:text-foreground"
            >
              <ChevronDown className={`size-3 transition-transform ${open ? "" : "-rotate-90"}`} />
              图例
            </button>
            {open && (
              <div className="mt-1 rounded-md bg-background/50 p-2">
                {layer.legend.map((l) => (
                  <LegendRow key={l.label} {...l} />
                ))}
              </div>
            )}
          </>
        )}

        {layer.meta && (
          <div className="mt-2 grid min-w-0 grid-cols-[minmax(0,0.85fr)_minmax(0,1.5fr)] gap-x-3 gap-y-1 rounded-md bg-background/50 p-2">
            {Object.entries(layer.meta).map(([k, v]) => (
              <div key={k} className="contents">
                <span className="min-w-0 break-words font-mono text-[10px] text-muted-foreground [overflow-wrap:anywhere]">{k}</span>
                <span className="min-w-0 break-words text-right font-mono text-[10px] text-foreground [overflow-wrap:anywhere]">{v}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

export function RightPanel({
  layers,
  onToggle,
  onOpacity,
  onRemove,
  onLocateLayer,
  onToggleAll,
  open: controlledOpen,
  onOpenChange,
  hidden = false,
}: {
  layers: RSLayer[];
  onToggle: (id: string) => void;
  onOpacity: (id: string, v: number) => void;
  onRemove: (id: string) => void;
  onLocateLayer?: (layer: RSLayer) => void;
  onToggleAll?: (visible: boolean) => void;
  open?: boolean;
  onOpenChange?: (next: boolean) => void;
  hidden?: boolean;
}) {
  const [uncontrolledOpen, setUncontrolledOpen] = useState(false);
  const open = controlledOpen ?? uncontrolledOpen;
  const setOpen = (next: boolean) => {
    if (onOpenChange) onOpenChange(next);
    else setUncontrolledOpen(next);
  };
  const panel = useLayerPanelSize();
  const visibleCount = layers.filter((l) => l.visible).length;
  const allVisible = layers.length > 0 && visibleCount === layers.length;

  return (
    <motion.div
      initial={{ opacity: 0, x: 24 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 24 }}
      transition={{ duration: 0.38, ease: [0.22, 1, 0.36, 1], delay: 0.12 }}
      style={{ display: hidden ? "none" : undefined }}
      className="absolute left-4 top-[76px] z-[25] flex flex-col items-start"
    >
      <AnimatePresence mode="wait">
        {open ? (
          <motion.div
            key="panel"
            initial={{ opacity: 0, x: 20, scale: 0.985 }}
            animate={{ opacity: 1, x: 0, scale: 1 }}
            exit={{ opacity: 0, x: 20, scale: 0.985 }}
            transition={{ duration: 0.26, ease: [0.22, 1, 0.36, 1] }}
            data-testid="layer-panel"
            style={{ width: panel.size.width, height: panel.size.height }}
            className="relative flex max-h-[calc(100vh-92px)] max-w-[calc(100vw-var(--nav-width)-2rem)] flex-col overflow-hidden rounded-2xl border border-border bg-sidebar/95 shadow-xl backdrop-blur-xl"
          >
            <button type="button" aria-label="调整图层面板宽度" title="拖动右边缘调整宽度，方向键微调" {...panel.handle("width")}
              className="absolute bottom-5 right-0 top-12 z-30 w-2 touch-none cursor-ew-resize hover:bg-primary/20 focus-visible:bg-primary/30" />
            <button type="button" aria-label="调整图层面板高度" title="拖动底边调整高度，方向键微调" {...panel.handle("height")}
              className="absolute bottom-0 left-5 right-5 z-30 h-2 touch-none cursor-ns-resize hover:bg-primary/20 focus-visible:bg-primary/30" />
            <button type="button" aria-label="调整图层面板宽高" title="拖动调整宽高；双击恢复默认大小" {...panel.handle("both")} onDoubleClick={panel.reset}
              className="absolute bottom-0 right-0 z-40 flex size-5 touch-none cursor-nwse-resize items-center justify-center rounded-tl bg-card text-primary hover:bg-primary/20 focus-visible:outline-primary">◢</button>
            <div className="flex items-center gap-2 border-b border-border px-3 py-2.5">
              <Layers className="size-4 text-primary" />
              <span className="text-[13px] text-foreground">图层控制</span>
              <span className="font-mono text-[10px] text-muted-foreground">
                {layers.length > 0 ? `${visibleCount}/${layers.length}` : "0"}
              </span>
              {onToggleAll && layers.length > 0 && (
                <button
                  type="button"
                  onClick={() => onToggleAll(!allVisible)}
                  className="ml-auto rounded-md border border-border bg-card px-2 py-0.5 text-[10.5px] text-muted-foreground transition-colors hover:border-primary/40 hover:text-foreground"
                  title={allVisible ? "隐藏全部图层" : "显示全部图层"}
                >
                  {allVisible ? "全部隐藏" : "全部显示"}
                </button>
              )}
              <button
                type="button"
                onClick={() => setOpen(false)}
                className={`${onToggleAll && layers.length > 0 ? "" : "ml-auto"} grid size-7 shrink-0 place-items-center rounded-lg text-muted-foreground transition-colors hover:bg-card hover:text-foreground`}
                title="收起面板"
              >
                <PanelRightClose className="size-4" />
              </button>
            </div>

            <div data-testid="layer-panel-scroll" className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden [scrollbar-gutter:stable]">
              <div className="flex min-w-0 flex-col gap-2 p-3 pr-4">
                {layers.length === 0 ? (
                  <div className="flex flex-col items-center gap-2 py-8 text-center text-muted-foreground">
                    <ImageIcon className="size-7 opacity-40" />
                    <p className="text-[12px]">尚无图层</p>
                    <p className="font-mono text-[10px]">上传影像或运行模型后生成</p>
                  </div>
                ) : (
                  [...layers].reverse().map((l) => (
                    <LayerCard
                      key={l.id}
                      layer={l}
                      onToggle={() => onToggle(l.id)}
                      onOpacity={(v) => onOpacity(l.id, v)}
                      onRemove={() => onRemove(l.id)}
                      onLocate={onLocateLayer ? () => onLocateLayer(l) : undefined}
                    />
                  ))
                )}
              </div>
            </div>
          </motion.div>
        ) : (
          <motion.button
            key="launcher"
            initial={{ opacity: 0, x: 20, scale: 0.9 }}
            animate={{ opacity: 1, x: 0, scale: 1 }}
            exit={{ opacity: 0, x: 20, scale: 0.9 }}
            transition={{ duration: 0.26, ease: [0.22, 1, 0.36, 1] }}
            onClick={() => setOpen(true)}
            className={`flex items-center gap-2 rounded-xl border bg-sidebar/90 px-3 py-2.5 shadow-2xl shadow-black/40 backdrop-blur-xl transition-colors hover:border-primary/50 ${
              layers.length > 0 ? "border-primary/40" : "border-border"
            }`}
            title="展开图层面板"
          >
            <span className="grid size-7 place-items-center rounded-lg bg-primary/15 text-primary">
              <Layers className="size-4" />
            </span>
            <span className="leading-tight text-left">
              <span className="block text-[12px] text-foreground">图层</span>
              <span className="font-mono text-[10px] text-muted-foreground">
                {layers.length > 0 ? `${visibleCount}/${layers.length} 个` : "0 个"}
              </span>
            </span>
          </motion.button>
        )}
      </AnimatePresence>
    </motion.div>
  );
}
