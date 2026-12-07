/**
 * Non-repeating rotating creative prompt pool for the RS-Agent Scheme A landing dialog.
 * Guarantees a different headline and 3 fresh remote-sensing task inspirations on every
 * platform open, every "新对话", and every manual "换一批" click.
 */

const ROTATION_STORAGE_KEY = "agent-rs.creative-rotation.v1";

export type CreativeIdea = {
  id: string;
  label: string;
  prompt: string;
  category: "生态" | "水体" | "应急" | "检索" | "报告" | "三维";
};

export type CreativeBatch = {
  headline: string;
  ideas: CreativeIdea[];
};

const HEADLINES: string[] = [
  "想进行哪些有创意的工作？",
  "今天想探索地球的哪个角落？",
  "从哪片山河开始今天的遥感解译？",
  "想用卫星影像发现哪些隐秘变化？",
  "让多光谱数据讲出下一份专业洞察",
  "选一片目标区域，开启星地协同分析",
  "今天的地球观测任务想从哪里切入？",
  "把最新遥感影像变成可落地的专题报告",
  "从高空俯瞰，今天想体检哪片生态与城市？",
  "一次提问，打通影像检索、分析与成图报告",
];

const IDEA_POOL: CreativeIdea[] = [
  {
    id: "ndvi-city-green",
    label: "监测城市绿地与周边植被 NDVI 分布",
    prompt: "请对当前影像计算 NDVI 植被指数，统计高/中/低植被覆盖占比并生成可视化图层。",
    category: "生态",
  },
  {
    id: "fire-building-overlay",
    label: "排查目标林区活跃火点并叠加受灾建筑",
    prompt: "请查询北京周边近 7 天的活跃火点热异常，并评估受影响建筑与设施情况。",
    category: "应急",
  },
  {
    id: "s2-search-import",
    label: "检索最新低云量 Sentinel-2 影像并导入分析",
    prompt: "请检索北京密云水库最近一个月云量低于 15% 的 Sentinel-2 卫星影像，推荐最优景。",
    category: "检索",
  },
  {
    id: "water-ndwi",
    label: "精准提取水库与河网水体分布边界",
    prompt: "请使用当前影像提取水体掩膜（NDWI/MNDWI），统计水域面积与空间分布。",
    category: "水体",
  },
  {
    id: "word-report",
    label: "整合多维遥感指标一键生成 Word 分析简报",
    prompt: "请先检查当前影像波段并计算 NDVI 与水体分布，最后汇总生成一份专业 Word 分析报告。",
    category: "报告",
  },
  {
    id: "false-color-composite",
    label: "生成近红外假彩色合成图凸显健康植被",
    prompt: "请对当前多光谱影像生成标准近红外假彩色合成图，并解读植被与水体特征。",
    category: "生态",
  },
  {
    id: "cloud-quality-check",
    label: "执行影像波段质检与云/云影掩膜排查",
    prompt: "请先检视当前影像波段与空间参考信息，再执行云与云影掩膜分析评估可用像元占比。",
    category: "检索",
  },
  {
    id: "nearby-3d-survey",
    label: "定位目标城区并勘察周边三维建筑布局",
    prompt: "请定位到北京国贸 CBD 并打开周边三维建筑视图，辅助开展城市空间结构勘察。",
    category: "三维",
  },
  {
    id: "evi-agri",
    label: "开展农田与林地 EVI 增强植被长势体检",
    prompt: "请对当前影像计算 EVI 增强型植被指数，识别高密度冠层区域与潜在退化区。",
    category: "生态",
  },
  {
    id: "ndbi-urban",
    label: "提取建成区不透水面指数（NDBI）刻画城市扩张",
    prompt: "请对当前影像计算 NDBI 建筑指数，分析核心建成区与生态缓冲带的交界分布。",
    category: "三维",
  },
  {
    id: "xiongan-search",
    label: "检索雄安新区近期无云光学卫星影像",
    prompt: "请检索雄安新区近期云量最低的 Sentinel-2 多光谱影像，列出可导入景清单。",
    category: "检索",
  },
  {
    id: "flood-water-eval",
    label: "识别洪涝积水范围并统计受影响区域",
    prompt: "请基于当前影像提取水体分布并叠加周边参考建筑，评估低洼区潜在积水影响。",
    category: "应急",
  },
  {
    id: "savi-arid",
    label: "分析半干旱区域土壤调节植被指数（SAVI）",
    prompt: "请对当前影像计算 SAVI 土壤调节植被指数，减少裸土背景对植被评估的干扰。",
    category: "生态",
  },
  {
    id: "burn-nbr",
    label: "计算归一化燃烧指数（NBR）评估火烧迹地",
    prompt: "请计算当前影像的 NBR 燃烧指数，定位潜在过火或植被受损区域。",
    category: "应急",
  },
  {
    id: "true-color-inspect",
    label: "快速渲染真彩色增强预览并定位影像边界",
    prompt: "请检查当前影像元数据并生成真彩色增强波段合成图，方便直观核对地物纹理。",
    category: "检索",
  },
];

type RotationState = {
  headlineIdx: number;
  ideaCursor: number;
};

function readRotation(): RotationState {
  try {
    const raw = window.localStorage.getItem(ROTATION_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<RotationState>;
      if (
        typeof parsed.headlineIdx === "number" &&
        typeof parsed.ideaCursor === "number"
      ) {
        return {
          headlineIdx: parsed.headlineIdx,
          ideaCursor: parsed.ideaCursor,
        };
      }
    }
  } catch {
    // Ignore storage errors
  }
  return {
    headlineIdx: Math.floor(Math.random() * HEADLINES.length),
    ideaCursor: Math.floor(Math.random() * IDEA_POOL.length),
  };
}

function writeRotation(state: RotationState): void {
  try {
    window.localStorage.setItem(ROTATION_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage errors
  }
}

/**
 * Advances the persisted cursor so every platform launch, new chat, or shuffle click
 * presents a fresh non-repeating headline and 3 varied remote-sensing ideas.
 */
export function nextCreativeBatch(count = 3): CreativeBatch {
  const prev = readRotation();
  // Step headline by 1 (modulo length) so consecutive opens never repeat the same headline
  const nextHeadlineIdx = (prev.headlineIdx + 1) % HEADLINES.length;
  // Advance idea cursor by `count` (3) with coprime wraparound so each set differs completely
  const nextIdeaCursor = (prev.ideaCursor + count) % IDEA_POOL.length;
  writeRotation({ headlineIdx: nextHeadlineIdx, ideaCursor: nextIdeaCursor });

  const ideas: CreativeIdea[] = [];
  const usedCategories = new Set<string>();
  let offset = 0;
  // Prefer distinct categories in a single batch for richer inspiration
  while (ideas.length < count && offset < IDEA_POOL.length * 2) {
    const candidate = IDEA_POOL[(nextIdeaCursor + offset) % IDEA_POOL.length];
    offset += 1;
    if (ideas.some((item) => item.id === candidate.id)) continue;
    if (usedCategories.has(candidate.category) && offset < IDEA_POOL.length) continue;
    usedCategories.add(candidate.category);
    ideas.push(candidate);
  }
  return {
    headline: HEADLINES[nextHeadlineIdx],
    ideas,
  };
}

export function formatRelativeTime(iso: string): string {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return iso.slice(0, 10);
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}小时前`;
  const days = Math.floor(diffSec / 86400);
  if (days === 1) return "昨天";
  if (days < 7) return `${days}天前`;
  return iso.slice(5, 10);
}
