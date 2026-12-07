"""对话分析报告生成器（Word/.docx）。

对话工具 generate_report 与 HTTP 端点 /api/reports 共用此模块：
读取本对话**真实持久化**的分析结果（list_recent_analysis_results）+ 影像元信息，
用 python-docx 写成可下载的 .docx，落到该影像的 results 目录、复用既有下载路由。

硬约束：报告内容只来自真实结果，无结果即抛 ReportError 拒绝生成、绝不编造（延续
助手"不杜撰数据"的正确行为，并满足项目约束"影像分析结论必须标注数据来源与时间"）。
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from app.agent.imagery_access import IMAGERY_ID_PATTERN, imagery_owner_id, read_imagery_metadata
from app.agent.tools.water_mask.formatter import format_pixel_fraction
from app.core.paths import imagery_root
from app.db.errors import is_missing_schema_error
from app.db.pool import fetch_optional_pool
from app.db.repositories.conversation import get_conversation
from app.db.repositories.message import list_recent_analysis_results
from app.db.repositories.imagery import get_imagery as db_get_imagery
from app.storage.object_store import object_store_for

logger = logging.getLogger(__name__)

REPORT_ANALYSIS_LIMIT = 20

# 本地单机无数据库模式（DATABASE_ENABLED=false）的会话级分析结果缓存（按 user_id 隔离，有上限）。
# 仅在 pool is None 且显式关闭数据库时使用；数据库开启时始终走 DB 持久化与对话归属校验。
_LOCAL_USER_ANALYSES: dict[str, list[dict[str, Any]]] = {}


def record_local_analysis_results(user_id: str | None, entries: list[dict[str, Any]]) -> None:
    if not user_id or not entries:
        return
    bucket = _LOCAL_USER_ANALYSES.setdefault(user_id, [])
    for entry in entries:
        if isinstance(entry, dict) and (entry.get("geospatial_result") or entry.get("tool_result")):
            bucket.append(entry)
    if len(bucket) > REPORT_ANALYSIS_LIMIT:
        del bucket[:-REPORT_ANALYSIS_LIMIT]

REPORTABLE_GEOSPATIAL_TYPES = {
    "instance_segmentation",
    "segmentation",  # 只用于读取升级前已经持久化的历史结果
    "detection",
    "ndvi",
    "spectral_index",
    "water_mask",
    "cloud_mask",
    "composite",
    "ocr",
    "clip_reproject",
    "change_detection",
    "spatial_overlay",
    "eo_foundation_segment",
    "active_fires",
}


class ReportError(Exception):
    """报告无法生成（无持久化结果、非属主、存储不可用等）。文案对用户安全，不含内部细节。"""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ReportArtifact:
    imagery_id: str
    filename: str
    download_url: str


async def build_conversation_report(
    *,
    conversation_id: str | None,
    user_id: str | None,
    imagery_id: str | None = None,
    current_analyses: list[dict[str, Any]] | None = None,
) -> ReportArtifact:
    """读本对话真实分析结果，生成 .docx 报告，返回下载信息。

    流程：归属校验 → 取持久化分析结果 → 选定影像 → 读影像元信息 →
    （无结果即拒绝）→ to_thread 写 docx → 落 results 目录 → 返回 download_url。
    """
    if not user_id:
        raise ReportError("无法确认用户身份，无法生成报告。", code="no_user")

    pool = await fetch_optional_pool()
    if pool is None:
        from app.core.settings import get_settings
        if get_settings().database_enabled:
            raise ReportError("存储未启用，无法读取分析结果生成报告。", code="storage_inactive")
        import json as _json
        merged_local: list[dict[str, Any]] = []
        seen_local: set[str] = set()
        for item in [*(_LOCAL_USER_ANALYSES.get(user_id) or ()), *(current_analyses or ())]:
            sig = _json.dumps(item, sort_keys=True, default=str)
            if sig not in seen_local:
                seen_local.add(sig)
                merged_local.append(item)
        if not merged_local:
            raise ReportError(
                "本对话还没有可用于报告的真实分析结果，请先对影像执行分析（如 NDVI、水体掩膜、影像质检）。",
                code="no_analysis",
            )
        analyses = merged_local
        current_analyses = None
    else:
        if not conversation_id:
            raise ReportError("缺少对话上下文，无法定位要汇总的分析结果。", code="no_conversation")
        async with pool.acquire() as conn:
            if await get_conversation(conn, conversation_id, user_id) is None:
                # 非属主或对话不存在：拒绝，不泄漏他人结果。
                raise ReportError("未找到该对话或无权访问，无法生成报告。", code="conversation_forbidden")
            analyses = await list_recent_analysis_results(
                conn,
                conversation_id=conversation_id,
                user_id=user_id,
                limit=REPORT_ANALYSIS_LIMIT,
            )

    # Only the tool runner supplies current_analyses; HTTP callers cannot submit
    # analysis data. Validate conversation ownership before using either source.
    selected_id, selected_analyses = _select_imagery_analyses(
        [*analyses, *(current_analyses or [])], imagery_id
    )
    if not selected_analyses:
        # 没有任何真实分析结果可写——绝不编造空报告。
        raise ReportError(
            "本对话还没有可用于报告的真实分析结果，请先对影像执行分析（如地物分类、目标检测）。",
            code="no_analysis",
        )

    if not selected_id or not IMAGERY_ID_PATTERN.fullmatch(selected_id):
        raise ReportError("未找到该影像或无权访问，无法生成报告。", code="imagery_forbidden")
    backend, imagery_meta = await _report_imagery_storage(pool, selected_id, user_id)
    generated_at = datetime.now(timezone.utc)
    filename = f"report_{generated_at.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:16]}.docx"
    workspace = None
    active_operation = None
    phase = "read"

    async def owned(operation):
        # File rendering and SDK transfers may run in non-cancellable threads.
        # Keep their private workspace alive until actual completion even if
        # the user disconnects; they must never publish a partial local report.
        nonlocal active_operation
        task = asyncio.create_task(operation)
        active_operation = task
        try:
            return await asyncio.shield(task)
        finally:
            if task.done():
                active_operation = None

    try:
        results_dir = imagery_root() / selected_id / "results"
        if backend == "local":
            results_dir.mkdir(parents=True, exist_ok=True)
            workspace = tempfile.TemporaryDirectory(prefix=".report_", dir=results_dir)
            artifact_dir = results_dir
            store = None
        else:
            workspace = tempfile.TemporaryDirectory(prefix="agent_rs_report_")
            artifact_dir = Path(workspace.name) / "results"
            artifact_dir.mkdir()
            store = object_store_for(backend)
            for name in _report_image_names(selected_id, imagery_meta, selected_analyses):
                key = f"{selected_id}/results/{name}"
                try:
                    if await store.exists(key):
                        await owned(store.get_to(key, artifact_dir / name))
                except FileNotFoundError:
                    # A deleted/missing optional preview cannot supply a figure.
                    # Rendering already explains the unavailable screenshot.
                    continue
        output_path = Path(workspace.name) / filename
        phase = "render"
        await owned(asyncio.to_thread(
            _render_report_docx,
            output_path,
            imagery_id=selected_id,
            imagery_meta=imagery_meta,
            analyses=selected_analyses,
            generated_at=generated_at,
            artifact_dir=artifact_dir,
        ))
        phase = "publish"
        if store is not None:
            key = f"{selected_id}/results/{filename}"
            if await store.exists(key):
                raise FileExistsError("Report artifact already exists")
            await owned(store.put(key, output_path))
        else:
            # A hard link publishes the fully closed ZIP atomically and refuses
            # an existing destination. Same-filesystem staging avoids copy races;
            # workspace cleanup later releases its private link.
            await owned(asyncio.to_thread(os.link, output_path, results_dir / filename))
    except ReportError:
        raise
    except Exception as exc:
        logger.exception("Report %s failed: %s", phase, exc)
        code, message = {
            "read": ("storage_unavailable", "报告成果读取失败，请稍后重试。"),
            "render": ("render_failed", "报告生成失败，请稍后重试。"),
            "publish": ("report_publish_failed", "报告保存失败，尚未生成可用下载入口。"),
        }[phase]
        raise ReportError(message, code=code) from exc
    finally:
        if workspace is not None:
            _dispose_report_workspace(workspace, active_operation)

    return ReportArtifact(
        imagery_id=selected_id,
        filename=filename,
        download_url=f"/api/imagery/{selected_id}/results/{filename}",
    )


async def _report_imagery_storage(pool, imagery_id: str, user_id: str) -> tuple[str, dict[str, Any]]:
    row = None
    if pool is not None:
        try:
            async with pool.acquire() as conn:
                row = await db_get_imagery(conn, imagery_id=imagery_id)
        except Exception as exc:
            if not is_missing_schema_error(exc):
                raise ReportError("影像存储暂时不可用，无法生成报告。", code="storage_unavailable") from exc
            row = None
    if row is not None:
        if str(row["owner_user_id"]) != user_id:
            raise ReportError("未找到该影像或无权访问，无法生成报告。", code="imagery_forbidden")
        backend = str(row.get("storage_backend") or "local").strip().lower()
        if backend not in {"local", "minio"}:
            raise ReportError("影像存储配置不可用，无法生成报告。", code="storage_unavailable")
        meta = dict(row.get("metadata") or {})
        for key, value in (("filename", row.get("filename")), ("bounds", row.get("bounds")),
                           ("band_count", row.get("bands")), ("sha256", row.get("sha256"))):
            if value is not None:
                meta.setdefault(key, value)
        return backend, meta
    # Legacy images have no DB row and live locally. Missing ownership must
    # never select MinIO or another user's local cached images via a URL.
    meta = read_imagery_metadata(imagery_id)
    if meta is None or imagery_owner_id(meta) != user_id:
        raise ReportError("未找到该影像或无权访问，无法生成报告。", code="imagery_forbidden")
    return "local", meta


def _dispose_report_workspace(workspace, operation) -> None:
    def cleanup(task=None):
        if task is not None and not task.cancelled():
            # A disconnected caller no longer observes a transfer/render error.
            # Retrieve it to avoid an unhandled-task exception diagnostic.
            task.exception()
        try:
            workspace.cleanup()
        except OSError:
            logger.warning("Report workspace could not be cleaned: %s", workspace.name, exc_info=True)
    if operation is not None and not operation.done():
        operation.add_done_callback(cleanup)
    else:
        cleanup()


def _report_image_names(imagery_id: str, meta: dict[str, Any], analyses: list[dict[str, Any]]) -> list[str]:
    names = {"preview.png"}
    preview = _artifact_name(imagery_id, meta.get("preview_url"), image_only=True)
    if preview:
        names.add(preview)
    for entry in analyses:
        geo = entry.get("geospatial_result")
        if isinstance(geo, dict):
            name = _artifact_name(imagery_id, geo.get("result_url"), image_only=True)
            if name:
                names.add(name)
    return sorted(names)


def _select_imagery_analyses(
    analyses: list[dict[str, Any]],
    imagery_id: str | None,
) -> tuple[str | None, list[dict[str, Any]]]:
    """从对话分析结果里选定一张影像及其全部结果。

    指定 imagery_id → 只取该影像；否则取**最近一次被分析的影像**（analyses 已按时间正序，
    取最后一条出现的 imagery_id）。返回 (影像ID, 该影像的分析结果列表)。
    """
    # Preview/report/composite cards are not numeric analyses. Split payloads so
    # an entry containing results from two images cannot attribute one to another.
    reportable = []
    for entry in analyses:
        for key, supported in (
            ("geospatial_result", REPORTABLE_GEOSPATIAL_TYPES),
            ("tool_result", {"raster_inspect"}),
        ):
            payload = entry.get(key)
            if isinstance(payload, dict) and payload.get("type") in supported and payload.get("imagery_id"):
                reportable.append({key: payload})

    def _imagery_of(entry: dict[str, Any]) -> str | None:
        for key in ("geospatial_result", "tool_result"):
            payload = entry.get(key)
            if isinstance(payload, dict) and payload.get("imagery_id"):
                return str(payload["imagery_id"])
        return None

    if imagery_id:
        target = imagery_id
    else:
        target = None
        for entry in reportable:  # 正序遍历，最后命中的即最近一张
            found = _imagery_of(entry)
            if found:
                target = found
    if not target:
        return None, []
    selected = [entry for entry in reportable if _imagery_of(entry) == target]
    return target, selected


def _add_cover_banner(document, *, imagery_id: str, ts_text: str, analysis_count: int) -> None:
    """深海蓝全宽顶部专题报头横幅，替代纯文字居中标题。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    banner = document.add_table(rows=1, cols=1)
    banner.autofit = True
    cell = banner.cell(0, 0)
    tc_pr = cell._tc.get_or_add_tcPr()
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), "0F2B46")
    tc_pr.append(shade)
    borders = OxmlElement("w:tcBorders")
    for side, color, sz in (("top", "0F2B46", "4"), ("left", "0F2B46", "4"), ("right", "0F2B46", "4"), ("bottom", "0EA5A4", "24")):
        edge = OxmlElement(f"w:{side}")
        edge.set(qn("w:val"), "single")
        edge.set(qn("w:sz"), sz)
        edge.set(qn("w:color"), color)
        borders.append(edge)
    tc_pr.append(borders)
    margins = OxmlElement("w:tcMar")
    for edge, val in (("top", "220"), ("bottom", "200"), ("left", "260"), ("right", "260")):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:w"), val)
        node.set(qn("w:type"), "dxa")
        margins.append(node)
    tc_pr.append(margins)

    kicker = cell.paragraphs[0]
    kicker.alignment = WD_ALIGN_PARAGRAPH.LEFT
    kicker.paragraph_format.space_after = Pt(4)
    kr = kicker.add_run("AGENT-RS 遥感智能体平台  ·  专题分析报告")
    kr.font.size = Pt(9)
    kr.bold = True
    kr.font.color.rgb = RGBColor(94, 234, 212)

    title_p = cell.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    title_p.paragraph_format.space_after = Pt(6)
    tr = title_p.add_run("遥感影像综合分析报告")
    tr.font.size = Pt(20)
    tr.bold = True
    tr.font.color.rgb = RGBColor(255, 255, 255)

    meta_p = cell.add_paragraph()
    meta_p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    meta_p.paragraph_format.space_after = Pt(0)
    mr = meta_p.add_run(f"影像编号：{imagery_id}    |    有效分析：{analysis_count} 项    |    生成时间：{ts_text}")
    mr.font.size = Pt(9.5)
    mr.font.color.rgb = RGBColor(203, 213, 225)
    document.add_paragraph().paragraph_format.space_after = Pt(4)


def _add_kpi_cards(document, cards: list[tuple[str, str]]) -> None:
    """首页 4 列 KPI 核心指标卡片条。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    table = document.add_table(rows=1, cols=len(cards))
    table.autofit = True
    for idx, (label, value) in enumerate(cards):
        cell = table.cell(0, idx)
        tc_pr = cell._tc.get_or_add_tcPr()
        shade = OxmlElement("w:shd")
        shade.set(qn("w:fill"), "F0F7FA")
        tc_pr.append(shade)
        borders = OxmlElement("w:tcBorders")
        for side, color, sz in (("top", "0EA5A4", "12"), ("left", "CBD5E1", "4"), ("right", "CBD5E1", "4"), ("bottom", "CBD5E1", "4")):
            edge = OxmlElement(f"w:{side}")
            edge.set(qn("w:val"), "single")
            edge.set(qn("w:sz"), sz)
            edge.set(qn("w:color"), color)
            borders.append(edge)
        tc_pr.append(borders)
        margins = OxmlElement("w:tcMar")
        for edge, val in (("top", "120"), ("bottom", "120"), ("left", "120"), ("right", "120")):
            node = OxmlElement(f"w:{edge}")
            node.set(qn("w:w"), val)
            node.set(qn("w:type"), "dxa")
            margins.append(node)
        tc_pr.append(margins)

        p1 = cell.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p1.paragraph_format.space_after = Pt(3)
        r1 = p1.add_run(label)
        r1.font.size = Pt(8.5)
        r1.font.color.rgb = RGBColor(71, 85, 105)

        p2 = cell.add_paragraph()
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p2.paragraph_format.space_after = Pt(0)
        r2 = p2.add_run(value)
        r2.font.size = Pt(12)
        r2.bold = True
        r2.font.color.rgb = RGBColor(15, 43, 70)
    document.add_paragraph().paragraph_format.space_after = Pt(4)


def _add_callout_box(document, text: str, *, accent_hex: str = "0EA5A4", fill_hex: str = "F4FAFC") -> None:
    """带左侧强调竖线的摘要/提示卡片框。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    tbl = document.add_table(rows=1, cols=1)
    tbl.autofit = True
    cell = tbl.cell(0, 0)
    tc_pr = cell._tc.get_or_add_tcPr()
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), fill_hex)
    tc_pr.append(shade)
    borders = OxmlElement("w:tcBorders")
    for side, color, sz in (("left", accent_hex, "24"), ("top", fill_hex, "4"), ("right", fill_hex, "4"), ("bottom", fill_hex, "4")):
        edge = OxmlElement(f"w:{side}")
        edge.set(qn("w:val"), "single")
        edge.set(qn("w:sz"), sz)
        edge.set(qn("w:color"), color)
        borders.append(edge)
    tc_pr.append(borders)
    margins = OxmlElement("w:tcMar")
    for edge, val in (("top", "120"), ("bottom", "120"), ("left", "180"), ("right", "160")):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:w"), val)
        node.set(qn("w:type"), "dxa")
        margins.append(node)
    tc_pr.append(margins)

    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(text)
    r.font.size = Pt(10)
    r.font.color.rgb = RGBColor(30, 41, 59)
    document.add_paragraph().paragraph_format.space_after = Pt(3)


def _add_header_footer(document, imagery_id: str) -> None:
    """为报告添加专业页眉与带动态页码的页脚。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    section = document.sections[0]
    hp = section.header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hr = hp.add_run(f"Agent-RS 遥感影像专题分析报告  |  影像 {imagery_id}")
    hr.font.size = Pt(8.5)
    hr.font.color.rgb = RGBColor(100, 116, 139)

    fp = section.footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr1 = fp.add_run("第 ")
    fr1.font.size = Pt(8.5)
    fr1.font.color.rgb = RGBColor(100, 116, 139)
    for field_name in ("PAGE",):
        fld = OxmlElement("w:fldSimple")
        fld.set(qn("w:instr"), field_name)
        fp._p.append(fld)
    fr2 = fp.add_run(" 页 / 共 ")
    fr2.font.size = Pt(8.5)
    fr2.font.color.rgb = RGBColor(100, 116, 139)
    fld_total = OxmlElement("w:fldSimple")
    fld_total.set(qn("w:instr"), "NUMPAGES")
    fp._p.append(fld_total)
    fr3 = fp.add_run(" 页")
    fr3.font.size = Pt(8.5)
    fr3.font.color.rgb = RGBColor(100, 116, 139)


def _actionable_recommendations(analyses: list[dict[str, Any]]) -> list[str]:
    types = {_analysis_type(entry) for entry in analyses}
    recs: list[str] = []
    if types & {"change_detection", "active_fires"}:
        recs.append("【应急响应与复核】建议优先针对变化检测/火点高值区调取高分辨率光学或无人机影像做现场核验，并结合空间叠置清单排查周边关键建筑与道路。")
    if "spatial_overlay" in types:
        recs.append("【重点设施排查】已通过参考建筑矢量（Overture GERS / OSM）定位受影响建筑清单，建议按受影响面积由大到小逐栋核查结构安全与设施损毁情况。")
    if types & {"instance_segmentation", "eo_foundation_segment", "segmentation"}:
        recs.append("【解译精度抽检】建议对模型分割的高密度区域或边缘区域做小样本目视复核，必要时导出掩膜 GeoTIFF 至 GIS 桌面软件进行矢量修编。")
    if "detection" in types:
        recs.append("【目标动态监测】目标检测结果可作为单期态势基线；如需掌握目标进出变化，建议引入多时相影像进行周期性对比。")
    if types & {"ndvi", "spectral_index", "water_mask"}:
        recs.append("【生态环境跟踪】光谱指数与水体提取结果受季节与成像几何影响，建议结合同季节历史影像建立长期动态监测序列。")
    if not recs:
        recs.append("【后续建议】可结合业务需求进一步叠加多时相变化检测、目标检测或 Overture 建筑空间叠置分析，完善决策支撑。")
    return recs


def _render_report_docx(
    output_path: Path,
    *,
    imagery_id: str,
    imagery_meta: dict[str, Any] | None,
    analyses: list[dict[str, Any]],
    generated_at: datetime,
    artifact_dir: Path | None = None,
) -> None:
    """把真实结构化结果、产物预览和边界说明写成结构丰富的专业 Word 报告。"""
    from docx import Document

    document = Document()
    _configure_document(document)
    _add_header_footer(document, imagery_id)
    meta = imagery_meta or {}
    ts_text = generated_at.strftime("%Y-%m-%d %H:%M UTC")
    findings = _summary_findings(analyses)
    artifact_rows = _artifact_rows(analyses)

    _add_cover_banner(document, imagery_id=imagery_id, ts_text=ts_text, analysis_count=len(analyses))

    size_text = f"{meta.get('width', '—')}×{meta.get('height', '—')}" if meta.get("width") and meta.get("height") else "已归档"
    bands_text = f"{meta.get('band_count') or meta.get('bands') or '—'} 波段"
    _add_kpi_cards(document, [
        ("完成分析项", f"{len(analyses)} 项"),
        ("影像规格", f"{size_text} · {bands_text}"),
        ("核心量化发现", f"{len(findings)} 条"),
        ("派生成果文件", f"{len(artifact_rows)} 个"),
    ])

    document.add_heading("报告摘要", level=1)
    opening = f"本报告汇总影像 {imagery_id} 在当前对话中已经完成的 {len(analyses)} 项有效分析。"
    if findings:
        opening += "核心结果包括：" + "；".join(findings[:4]) + "。"
    opening += "报告中的数值、图表和成果文件均来自平台实际保存的分析结果。"
    _add_callout_box(document, opening)

    document.add_heading("一 影像与分析范围", level=1)
    info_rows = _imagery_info_rows(imagery_id, meta, analyses)
    _add_table(document, ("项目", "内容"), info_rows)

    figure_no = 0
    used_images: set[Path] = set()
    preview = _preview_image_path(imagery_id, meta, artifact_dir=artifact_dir)
    if preview:
        figure_no += 1
        _add_figure(document, preview, f"图 {figure_no} 原始影像预览")
        used_images.add(preview.resolve())

    document.add_heading("二 分析覆盖情况", level=1)
    document.add_paragraph("下表区分已经完成和尚未执行的分析。尚未执行的项目不在本报告中生成结论。")
    _add_table(document, ("分析方向", "状态", "结果数量"), _coverage_rows(analyses))

    document.add_heading("三 分析方法与结果", level=1)
    result_no = 0
    for entry in analyses:
        if not _render_analysis_entry(document, entry, result_no + 1):
            continue
        result_no += 1
        geo = entry.get("geospatial_result")
        if isinstance(geo, dict):
            image_path = _artifact_path(imagery_id, geo.get("result_url"), image_only=True, artifact_dir=artifact_dir)
            if image_path and image_path.resolve() not in used_images:
                figure_no += 1
                _add_figure(document, image_path, f"图 {figure_no} {_analysis_label(entry)}结果预览")
                used_images.add(image_path.resolve())
            elif geo.get("result_url"):
                document.add_paragraph("该项结果保留了成果文件，但当前未找到可嵌入 Word 的预览图片。")
    if result_no == 0:
        document.add_paragraph("无可呈现的结构化分析结果。")

    document.add_heading("四 综合分析", level=1)
    if findings:
        for finding in findings:
            document.add_paragraph(finding, style="List Bullet")
    else:
        document.add_paragraph("当前结果不足以形成进一步的综合判断。")
    _add_callout_box(
        document,
        "方法学交叉说明：不同分析项反映同一影像的不同属性。目标分割、基础模型与目标检测描述模型识别对象，"
        "光谱指数、变化检测及掩膜描述像素物理统计，空间叠置关联外部参考矢量；在缺少实地样本时不可直接等同于测绘真值。",
        accent_hex="1F4E78",
        fill_hex="F2F6FA",
    )

    document.add_heading("业务应用与复核建议", level=2)
    for rec in _actionable_recommendations(analyses):
        document.add_paragraph(rec, style="List Bullet")

    document.add_heading("五 成果文件", level=1)
    if artifact_rows:
        _add_table(document, ("分析项", "成果类型", "文件"), artifact_rows)
    else:
        document.add_paragraph("本次分析没有记录可下载的派生成果文件。")

    document.add_heading("六 质量与适用边界", level=1)
    for note in _quality_notes(analyses):
        document.add_paragraph(note, style="List Bullet")

    document.add_heading("七 数据来源", level=1)
    document.add_paragraph(
        "本报告所有数值均来自本对话中对上述影像实际执行并保存的工具计算结果，未做任何人工编造。"
        "结果图片来自对应分析任务生成的预览产物；影像档案来自平台保存的原始元数据。"
    )
    document.add_paragraph(f"影像 ID：{imagery_id}；报告生成时间：{ts_text}。")

    document.save(str(output_path))


def _render_analysis_entry(document, entry: dict[str, Any], no: int) -> bool:
    """渲染一条分析结果到文档；成功返回 True。"""
    geo = entry.get("geospatial_result")
    tool = entry.get("tool_result")
    if isinstance(geo, dict):
        geo_type = geo.get("type")
        if geo_type == "segmentation":
            _render_segmentation(document, geo, no)
            return True
        if geo_type == "instance_segmentation":
            _render_instance_segmentation(document, geo, no)
            return True
        if geo_type == "detection":
            _render_detection(document, geo, no)
            return True
        if geo_type in ("ndvi", "spectral_index"):
            _render_index(document, geo, no)
            return True
        if geo_type in ("water_mask", "cloud_mask"):
            _render_mask(document, geo, no)
            return True
        if geo_type == "composite":
            _render_composite(document, geo, no)
            return True
        if geo_type == "ocr":
            _render_ocr(document, geo, no)
            return True
        if geo_type == "clip_reproject":
            _render_clip_reproject(document, geo, no)
            return True
        if geo_type == "change_detection":
            _render_change_detection(document, geo, no)
            return True
        if geo_type == "spatial_overlay":
            _render_spatial_overlay(document, geo, no)
            return True
        if geo_type == "eo_foundation_segment":
            _render_eo_foundation(document, geo, no)
            return True
        if geo_type == "active_fires":
            _render_active_fires(document, geo, no)
            return True
    if isinstance(tool, dict) and tool.get("type") == "raster_inspect":
        _render_raster_inspect(document, tool, no)
        return True
    return False


def _render_change_detection(document, geo: dict[str, Any], no: int) -> None:
    mode = str(geo.get("mode") or "change").upper()
    document.add_heading(f"{no}. 多时相变化检测（{mode}）", level=2)
    document.add_paragraph(
        f"对比影像：{geo.get('imagery_id', '—')} → {geo.get('after_imagery_id', '—')}；"
        f"显著变化总面积：{geo.get('changed_area_ha', 0)} 公顷（占比 {float(geo.get('changed_ratio') or 0) * 100:.2f}%）。"
    )
    classes = [c for c in (geo.get("classes") or []) if isinstance(c, dict)]
    if classes:
        _add_table(
            document,
            ("变化分级", "像元数", "占比", "估算面积（公顷）"),
            [(str(c.get("label", "—")), str(c.get("pixels", "—")), f"{float(c.get('ratio') or 0) * 100:.2f}%", str(c.get("area_ha", "—"))) for c in classes],
        )


def _render_spatial_overlay(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 受影响建筑空间叠置评估（{geo.get('asset_source', 'overture')}）", level=2)
    document.add_paragraph(
        f"核查参考资产：{geo.get('total_assets_checked', 0)} 栋；受影响资产：{geo.get('affected_count', 0)} 栋；"
        f"掩膜与建筑重叠总面积：{geo.get('affected_area_m2', 0)} 平方米。"
    )
    top = [item for item in (geo.get("top_affected") or []) if isinstance(item, dict)]
    if top:
        _add_table(
            document,
            ("资产标识（GERS/OSM）", "名称", "类别", "重叠面积（㎡）"),
            [(str(t.get("id", "—")), str(t.get("name", "—")), str(t.get("class", "—")), str(t.get("affected_area_m2", "—"))) for t in top[:10]],
        )


def _render_eo_foundation(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 地理空间基础模型专向解译（{geo.get('model_name', 'Prithvi-EO-2.0')}）", level=2)
    document.add_paragraph(
        f"专向任务：{geo.get('task', '—')}；目标检出占比：{float(geo.get('positive_ratio') or 0) * 100:.2f}%（{geo.get('positive_pixels', 0)} 像元）。"
    )


def _render_active_fires(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. NASA FIRMS 近实时活跃火点监测（{geo.get('sensor', 'VIIRS')}）", level=2)
    document.add_paragraph(
        f"回溯周期：近 {geo.get('days', 3)} 天；火点总数：{geo.get('total_hotspots', 0)} 个"
        f"（高置信度 {geo.get('high_confidence_count', 0)} 个）；最高火辐射功率：{geo.get('max_frp_mw', 0)} MW。"
    )
    hotspots = [h for h in (geo.get("top_hotspots") or []) if isinstance(h, dict)]
    if hotspots:
        _add_table(
            document,
            ("经度", "纬度", "辐射功率（MW）", "置信度", "探测时间（UTC）"),
            [(str(h.get("lon", "—")), str(h.get("lat", "—")), str(h.get("frp_mw", "—")), str(h.get("confidence", "—")), str(h.get("acq_utc", "—"))) for h in hotspots[:8]],
        )


def _render_segmentation(document, geo: dict[str, Any], no: int) -> None:
    task = "建筑提取及四类统计" if geo.get("target_class") == "building" else "地物分类"
    document.add_heading(f"{no}. {task}（历史结果，旧格式）", level=2)
    classes = [c for c in (geo.get("classes") or []) if isinstance(c, dict)]
    if not classes:
        document.add_paragraph("未识别到地物类别。")
        return
    if geo.get("total_pixels") is not None:
        document.add_paragraph(f"分析有效像素数：{geo['total_pixels']}。统计基于分析网格，可能与原始影像尺寸不同。")
    has_area = any(isinstance(c.get("area_m2"), (int, float)) for c in classes)
    rows = []
    for item in classes:
        pct = item.get("percentage")
        row = [str(item.get("label") or item.get("name") or "未知"), str(item.get("pixel_count", "—")), f"{pct:.2f}%" if _number(pct) else "—"]
        if has_area:
            area = item.get("area_m2")
            row.append(_format_area(area) if _number(area) else "—")
        rows.append(tuple(row))
    headers = ("类别", "像素数", "占比", "面积") if has_area else ("类别", "像素数", "占比")
    _add_table(document, headers, rows)
    dominant = max(classes, key=lambda item: float(item.get("percentage") or -1))
    if _number(dominant.get("percentage")):
        document.add_paragraph(f"占比最高的类别为{dominant.get('label') or dominant.get('name')}，占 {dominant['percentage']:.2f}%。")


def _render_instance_segmentation(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. SAM3 开放词汇实例分割", level=2)
    grid = geo.get("inference_grid")
    if geo.get("resampled") and isinstance(grid, dict):
        document.add_paragraph(f"本次受资源预算约束，推理网格为{grid.get('width')}×{grid.get('height')}，已经重采样。细小目标的边界与数量可能受影响，应结合原始影像复核。")
    document.add_paragraph(f"模型：{geo.get('model_name') or 'SAM3'}；实例总数：{int(geo.get('instance_count') or 0)}。")
    if isinstance(geo.get("union_pixels"), int):
        document.add_paragraph(f"合并掩膜像素数：{geo['union_pixels']}。")
    if _number(geo.get("area_m2")):
        document.add_paragraph(f"模型掩膜估算面积：{_format_area(geo['area_m2'])}。")
    counts = geo.get("counts") or {}
    if isinstance(counts, dict) and counts:
        _add_table(document, ("目标概念", "实例数"), [(str(concept), str(count)) for concept, count in counts.items()])
        dominant = max(counts.items(), key=lambda item: int(item[1] or 0))
        document.add_paragraph(f"实例数量最多的目标概念为 {dominant[0]}，共 {dominant[1]} 个。")
    document.add_paragraph("上述数量、轮廓与面积均为 SAM3 模型识别结果，需结合原始影像复核。")


def _render_detection(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 目标检测（DOTA 15 类）", level=2)
    total = geo.get("detection_count")
    document.add_paragraph(f"检测目标总数：{total if total is not None else '未知'}")
    classes = [c for c in (geo.get("classes") or []) if isinstance(c, dict)]
    if not classes:
        return
    _add_table(document, ("类别", "数量"), [
        (str(item.get("label") or item.get("name") or "未知"), str(item.get("count", "—"))) for item in classes
    ])
    if _number(geo.get("score_threshold")):
        document.add_paragraph(f"结果采用置信度阈值 {geo['score_threshold']:.2f}。")


def _render_index(document, geo: dict[str, Any], no: int) -> None:
    stats = geo.get("stats") or {}
    index_type = geo.get("index_type") or stats.get("index_type") or ("NDVI" if geo.get("type") == "ndvi" else "光谱指数")
    document.add_heading(f"{no}. {index_type} 指数统计", level=2)
    rows = []
    for key, label in (("min", "最小值"), ("max", "最大值"), ("mean", "均值"), ("std", "标准差")):
        value = stats.get(key)
        if _number(value):
            rows.append((label, f"{value:.4g}"))
    if _number(stats.get("nodata_pct")):
        rows.append(("无效像素占比", f"{stats['nodata_pct']:.2f}%"))
    _add_table(document, ("统计量", "数值"), rows)
    if stats.get("calibrated") is False:
        document.add_paragraph("本结果是未标定的相对指数；不能据此给出绝对植被覆盖或跨期定量结论。")
    calibration = stats.get("calibration") or {}
    if calibration:
        document.add_paragraph(f"定标方法：{calibration.get('method', '未记录')}；版本：{calibration.get('method_version', '未记录')}。")
        rows = []
        for role, detail in (calibration.get("bands") or {}).items():
            if isinstance(detail, dict):
                rows.append((str(role), str(detail.get("band_index", "—")), str(detail.get("scale", "—")),
                             str(detail.get("offset", "—")), str(detail.get("source", "—"))))
        if rows:
            _add_table(document, ("角色", "波段", "Scale", "Offset", "定标来源"), rows)
    if stats.get("valid_pixels") is not None and stats.get("total_pixels") is not None:
        document.add_paragraph(f"统计口径：{stats['valid_pixels']} 个有效像素 / {stats['total_pixels']} 个全幅像素；均值只包含有效像素。")
    interpretation = None if stats.get("calibrated") is False else _index_interpretation(str(index_type), stats.get("mean"))
    if interpretation:
        document.add_paragraph(interpretation)


def _render_raster_inspect(document, tool: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 影像质检", level=2)
    bits = []
    if tool.get("width") and tool.get("height"):
        bits.append(f"分析网格尺寸 {tool['width']}×{tool['height']} px")
    if tool.get("band_count"):
        bits.append(f"{tool['band_count']} 波段")
    if tool.get("crs"):
        bits.append(f"CRS {tool['crs']}")
    document.add_paragraph("；".join(bits) if bits else "基本信息缺失。")
    rows = []
    for key, label in (("dtype", "数据类型"), ("pixel_size", "像元大小"), ("nodata", "NoData"), ("bounds", "原坐标系四至"), ("bounds_wgs84", "WGS84 四至"), ("center_wgs84", "WGS84 中心"), ("band_roles", "波段角色"), ("band_roles_source", "波段角色来源"), ("color_interpretations", "源颜色解释"), ("alpha_bands", "透明度波段"), ("source_grid", "原始网格"), ("analysis_grid", "分析网格"), ("resampled", "分析时已重采样"), ("alpha_statistics", "透明度波段统计")):
        value = tool.get(key)
        if value not in (None, "", [], {}):
            rows.append((label, _format_value(value)))
    capabilities = tool.get("capabilities") or {}
    if capabilities:
        rows.append(("波段能力", "、".join(
            f"{key.removeprefix('has_').upper()}={'可用' if value else '不可用'}"
            for key, value in capabilities.items()
        )))
    if rows:
        _add_table(document, ("质检项目", "结果"), rows)
    band_stats = [item for item in (tool.get("per_band_stats") or []) if isinstance(item, dict)]
    if band_stats:
        _add_table(document, ("波段", "最小值", "最大值", "均值", "标准差"), [
            (str(item.get("band", "—")), _fmt_number(item.get("min")), _fmt_number(item.get("max")), _fmt_number(item.get("mean")), _fmt_number(item.get("std")))
            for item in band_stats[:16]
        ])


def _water_fraction(stats: dict[str, Any], field: str) -> str | None:
    """New artifacts carry exact counts. Historical artifacts may only have a rounded percentage."""
    total = stats.get("total_pixels")
    count = stats.get(field.removesuffix("_pct") + "_pixels")
    if field != "nodata_pct" and (stats.get("valid_pixels") == 0
            or (stats.get("nodata_pct") == 100 and "valid_pixels" not in stats)):
        return None
    if type(total) is int and total > 0 and type(count) is int and 0 <= count <= total:
        return format_pixel_fraction(count, total)
    value = stats.get(field)
    if not _number(value) or not 0 <= value <= 100:
        return None
    if value == 0:
        return "约 0.00%（历史记录仅保存占比）"
    return "<0.01%" if value < 0.01 else f"{value:.2f}%"


def _render_mask(document, geo: dict[str, Any], no: int) -> None:
    water = geo.get("type") == "water_mask"
    document.add_heading(f"{no}. {'水体掩膜' if water else '云与阴影分析'}", level=2)
    stats = geo.get("stats") or {}
    labels = {
        "water_pct": "水体占比", "non_water_pct": "非水体占比", "ndwi_threshold": "NDWI 阈值",
        "cloud_pct": "QA云标记占比", "shadow_pct": "QA云影标记占比", "clear_pct": "QA未标记云/云影占比", "nodata_pct": "无效像素占比",
        "unknown_pct": "未知/未分类占比", "snow_pct": "雪冰占比", "terrain_shadow_pct": "地形阴影占比",
        "candidate_bright_pct": "疑似高亮占比", "candidate_dark_pct": "疑似暗区占比",
    }
    rows = []
    for key, label in labels.items():
        value = stats.get(key)
        if water and key in {"water_pct", "non_water_pct", "nodata_pct"}:
            fraction = _water_fraction(stats, key)
            if fraction is not None:
                rows.append((label, fraction))
        elif _number(value):
            rows.append((label, f"{value:.2f}%" if key.endswith("_pct") else f"{value:.4g}"))
    _add_table(document, ("统计项", "数值"), rows)
    if stats.get("total_pixels") is not None and stats.get("valid_pixels") is not None:
        document.add_paragraph(f"百分比以全幅 {stats['total_pixels']} 个像素为分母，有效像素 {stats['valid_pixels']} 个。")
    if not water:
        if stats.get("method") == "heuristic" or stats.get("method_validation") == "unvalidated":
            document.add_paragraph("这是未验证的疑似亮暗粗筛，不能当作云、云影或晴空比例，也不能据此自动判定影像质量。")
        elif stats.get("method") == "quality_mask":
            document.add_paragraph(f"依据传感器质量产品：{stats.get('quality_type', '未记录')}；解码版本：{stats.get('method_version', '未记录')}。QA标记存在自身误差，不代表实测晴空。")
        else:
            document.add_paragraph("历史结果缺少质量方法来源，不作为已验证的云/云影判断。")
    if water:
        fraction = _water_fraction(stats, "water_pct")
        if fraction is not None:
            document.add_paragraph(f"分析网格中判定为水体的像素占 {fraction}。")
    if not water and _number(stats.get("clear_pct")):
        document.add_paragraph(f"QA未标记云/云影的像素占 {stats['clear_pct']:.2f}%；质量标记不能单独保证所有像素适合定量分析。")


def _render_composite(document, geo: dict[str, Any], no: int) -> None:
    modes = {"true_color": "真彩色", "false_color": "假彩色", "custom": "自定义波段"}
    mode = modes.get(str(geo.get("mode")), str(geo.get("mode") or "波段组合"))
    document.add_heading(f"{no}. {mode}预览", level=2)
    bands = geo.get("bands_used") or []
    document.add_paragraph(f"本预览使用波段：{', '.join(str(v) for v in bands) if bands else '未记录'}。")
    document.add_paragraph("波段组合用于目视判读和结果核验，不单独作为定量地物结论。")


def _render_ocr(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 影像文字识别", level=2)
    stats = geo.get("stats") or {}
    rows = []
    for key, label in (("block_count", "文本块数量"), ("char_count", "字符数量"), ("avg_confidence", "平均置信度"), ("min_confidence_seen", "最低置信度"), ("grayscale", "灰度模式")):
        value = stats.get(key)
        if value is not None:
            rows.append((label, _format_value(value)))
    _add_table(document, ("识别项目", "结果"), rows)


def _render_clip_reproject(document, geo: dict[str, Any], no: int) -> None:
    document.add_heading(f"{no}. 裁剪与重投影", level=2)
    stats = geo.get("stats") or {}
    rows = []
    for key, label in (("src_crs", "源坐标系"), ("dst_crs", "目标坐标系"), ("width", "输出宽度"), ("height", "输出高度"), ("band_count", "波段数"), ("clipped", "已裁剪"), ("reprojected", "已重投影")):
        value = stats.get(key)
        if value is not None:
            rows.append((label, _format_value(value)))
    _add_table(document, ("处理项目", "结果"), rows)


def _configure_document(document) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    for section in document.sections:
        section.top_margin = Inches(0.72)
        section.bottom_margin = Inches(0.72)
        section.left_margin = Inches(0.78)
        section.right_margin = Inches(0.78)
    styles = document.styles
    for name, size in (("Normal", 10.5), ("Title", 22), ("Heading 1", 15), ("Heading 2", 12.5)):
        style = styles[name]
        style.font.name = "Arial"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        style._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    styles["Normal"].paragraph_format.space_after = Pt(6)
    styles["Normal"].paragraph_format.line_spacing = 1.15
    document.core_properties.title = "遥感影像综合分析报告"
    document.core_properties.subject = "Agent-RS 影像分析结果"
    document.core_properties.author = "Agent-RS"


def _add_table(document, headers: tuple[str, ...], rows: list[tuple[Any, ...]]) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    if not rows:
        document.add_paragraph("未记录可用数据。")
        return
    table = document.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.autofit = True
    header_cells = table.rows[0].cells
    for index, value in enumerate(headers):
        header_cells[index].text = value
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = str(value)
    for row_index, row in enumerate(table.rows):
        for cell in row.cells:
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            tc_pr = cell._tc.get_or_add_tcPr()
            margins = tc_pr.first_child_found_in("w:tcMar")
            if margins is None:
                margins = OxmlElement("w:tcMar")
                tc_pr.append(margins)
            for edge in ("top", "left", "bottom", "right"):
                node = margins.find(qn(f"w:{edge}"))
                if node is None:
                    node = OxmlElement(f"w:{edge}")
                    margins.append(node)
                node.set(qn("w:w"), "90")
                node.set(qn("w:type"), "dxa")
            shade = OxmlElement("w:shd")
            shade.set(qn("w:fill"), "1F4E78" if row_index == 0 else ("F2F6FA" if row_index % 2 == 0 else "FFFFFF"))
            tc_pr.append(shade)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(0)
                if row_index == 0:
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                for run in paragraph.runs:
                    run.font.size = Pt(9.5)
                    if row_index == 0:
                        run.bold = True
                        run.font.color.rgb = RGBColor(255, 255, 255)
    tr_pr = table.rows[0]._tr.get_or_add_trPr()
    repeat = OxmlElement("w:tblHeader")
    repeat.set(qn("w:val"), "true")
    tr_pr.append(repeat)
    document.add_paragraph().paragraph_format.space_after = Pt(1)


def _add_figure(document, path: Path, caption: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt
    from PIL import Image

    try:
        with Image.open(path) as image:
            width_px, height_px = image.size
        if not width_px or not height_px:
            return
        aspect = width_px / height_px
        width = min(6.55, 5.05 * aspect)
        height = width / aspect
        if height > 5.05:
            height = 5.05
            width = height * aspect
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.keep_with_next = True
        paragraph.add_run().add_picture(str(path), width=Inches(width), height=Inches(height))
        cap = document.add_paragraph(caption)
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        cap.paragraph_format.space_after = Pt(8)
        run = cap.runs[0]
        run.italic = True
        run.font.size = Pt(9)
    except Exception:
        logger.warning("Report image could not be embedded: %s", path, exc_info=True)


def _preview_image_path(imagery_id: str, meta: dict[str, Any], *, artifact_dir: Path | None = None) -> Path | None:
    path = _artifact_path(imagery_id, meta.get("preview_url"), image_only=True, artifact_dir=artifact_dir)
    if path:
        return path
    return _artifact_path(imagery_id, "preview.png", image_only=True, artifact_dir=artifact_dir)


def _artifact_name(imagery_id: str, value: Any, *, image_only: bool = False) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme not in {"", "http", "https"}:
        return None
    path = unquote(parsed.path)
    prefix = f"/api/imagery/{imagery_id}/results/"
    if path.startswith(prefix):
        name = path[len(prefix):]
    elif not parsed.scheme and not parsed.netloc and "/" not in path:
        name = path  # Safe legacy basename, resolved only in this owned results directory.
    else:
        return None
    if not name or name in {".", ".."} or any(c in name for c in ("/", "\\", "\x00")):
        return None
    if image_only and Path(name).suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return None
    return name


def _artifact_path(
    imagery_id: str, value: Any, *, image_only: bool = False, artifact_dir: Path | None = None,
) -> Path | None:
    name = _artifact_name(imagery_id, value, image_only=image_only)
    if name is None:
        return None
    root = (artifact_dir or (imagery_root() / imagery_id / "results")).resolve()
    candidate = (root / name).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _imagery_info_rows(imagery_id: str, meta: dict[str, Any], analyses: list[dict[str, Any]]) -> list[tuple[str, str]]:
    inspect = next((entry.get("tool_result") for entry in reversed(analyses) if isinstance(entry.get("tool_result"), dict)), {}) or {}
    width = meta.get("width") or inspect.get("width")
    height = meta.get("height") or inspect.get("height")
    bounds = inspect.get("bounds_wgs84") or meta.get("bounds")
    roles = meta.get("band_roles") or inspect.get("band_roles")
    rows = [
        ("影像 ID", imagery_id),
        ("文件名", str(meta.get("filename") or "未记录")),
        ("传感器或卫星", str(meta.get("sensor") or meta.get("satellite") or "未记录")),
        ("获取时间", str(meta.get("datetime") or meta.get("acquired_at") or meta.get("created_at") or "未记录")),
        ("坐标系", str(meta.get("crs") or inspect.get("crs") or "未识别")),
        ("影像尺寸", f"{width} × {height} px" if width and height else "未记录"),
        ("波段数", str(meta.get("band_count") or inspect.get("band_count") or "未记录")),
        ("数据类型", str(meta.get("dtype") or inspect.get("dtype") or "未记录")),
        ("像元大小", _format_value(inspect.get("pixel_size") or meta.get("pixel_size") or "未记录")),
        ("地图范围", _format_value(bounds) if bounds else "未记录"),
        ("波段角色", _format_value(roles) if roles else "未确认"),
    ]
    return rows


def _coverage_rows(analyses: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    types = [_analysis_type(entry) for entry in analyses]
    groups = [
        ("影像质检", {"raster_inspect"}),
        ("SAM3 实例分割", {"instance_segmentation", "segmentation"}),
        ("目标检测", {"detection"}),
        ("光谱指数", {"ndvi", "spectral_index"}),
        ("水体分析", {"water_mask"}),
        ("云与阴影分析", {"cloud_mask"}),
        ("波段可视化", {"composite"}),
        ("文字识别", {"ocr"}),
        ("裁剪与重投影", {"clip_reproject"}),
    ]
    rows = []
    for label, accepted in groups:
        count = sum(item in accepted for item in types)
        rows.append((label, "已完成" if count else "未执行", str(count)))
    return rows


def _summary_findings(analyses: list[dict[str, Any]]) -> list[str]:
    findings: list[str] = []
    for entry in analyses:
        payload = entry.get("geospatial_result") or entry.get("tool_result") or {}
        result_type = payload.get("type")
        if result_type == "raster_inspect":
            text = []
            if payload.get("width") and payload.get("height"):
                text.append(f"分析网格 {payload['width']} × {payload['height']} px")
            if payload.get("band_count"):
                text.append(f"{payload['band_count']} 个波段")
            if payload.get("crs"):
                text.append(f"坐标系 {payload['crs']}")
            if text:
                findings.append("影像质检确认" + "，".join(text))
        elif result_type == "instance_segmentation":
            concepts = "、".join(str(v) for v in payload.get("concepts") or []) or "指定目标"
            text = f"SAM3 对{concepts}识别出 {int(payload.get('instance_count') or 0)} 个实例"
            if _number(payload.get("area_m2")):
                text += f"，合并掩膜面积约 {_format_area(payload['area_m2'])}"
            findings.append(text)
        elif result_type == "segmentation":
            classes = [item for item in payload.get("classes") or [] if isinstance(item, dict) and _number(item.get("percentage"))]
            if classes:
                dominant = max(classes, key=lambda item: item["percentage"])
                findings.append(f"历史分类结果中{dominant.get('label') or dominant.get('name')}占比最高，为 {dominant['percentage']:.2f}%")
        elif result_type == "detection":
            findings.append(f"目标检测共识别 {int(payload.get('detection_count') or 0)} 个目标")
        elif result_type in {"ndvi", "spectral_index"}:
            stats = payload.get("stats") or {}
            name = str(payload.get("index_type") or ("NDVI" if result_type == "ndvi" else "光谱指数")).upper()
            if _number(stats.get("mean")):
                findings.append(f"{name} 均值为 {stats['mean']:.4g}，范围 {_fmt_number(stats.get('min'))} 至 {_fmt_number(stats.get('max'))}")
        elif result_type == "water_mask":
            fraction = _water_fraction(payload.get("stats") or {}, "water_pct")
            if fraction is not None:
                findings.append(f"水体掩膜判定水体像素占 {fraction}")
        elif result_type == "cloud_mask":
            stats = payload.get("stats") or {}
            if _number(stats.get("clear_pct")):
                findings.append(f"质量产品未标记云/云影的像素占 {stats['clear_pct']:.2f}%")
        elif result_type == "ocr":
            count = (payload.get("stats") or {}).get("block_count")
            if count is not None:
                findings.append(f"文字识别得到 {count} 个文本块")
        elif result_type == "change_detection":
            mode = str(payload.get("mode") or "change").upper()
            findings.append(
                f"多时相变化检测（{mode}）识别显著变化面积 {payload.get('changed_area_ha', 0)} 公顷（占比 {float(payload.get('changed_ratio') or 0) * 100:.2f}%）"
            )
        elif result_type == "spatial_overlay":
            findings.append(
                f"空间叠置评估识别受影响建筑 {payload.get('affected_count', 0)} 栋（重叠面积 {payload.get('affected_area_m2', 0)} ㎡）"
            )
        elif result_type == "eo_foundation_segment":
            findings.append(
                f"基础模型（{payload.get('model_name', 'Prithvi-EO-2.0')}）{payload.get('task', '')} 检出占比 {float(payload.get('positive_ratio') or 0) * 100:.2f}%"
            )
        elif result_type == "active_fires":
            findings.append(
                f"NASA FIRMS 近实时监测到 {payload.get('total_hotspots', 0)} 个火点（最高 FRP {payload.get('max_frp_mw', 0)} MW）"
            )
    return list(dict.fromkeys(findings))


def _quality_notes(analyses: list[dict[str, Any]]) -> list[str]:
    types = {_analysis_type(entry) for entry in analyses}
    notes = ["报告只汇总已经成功执行并保存的分析；覆盖表中标记为未执行的项目没有推断结论。"]
    if types & {"instance_segmentation", "segmentation"}:
        notes.append("SAM3 及历史分类结果属于模型识别，目标数量、边界和面积需结合原始影像或抽样标注复核。")
    if "detection" in types:
        notes.append("目标检测结果受模型类别范围、目标尺度、遮挡和置信度阈值影响，不能替代人工清查。")
    if types & {"ndvi", "spectral_index", "water_mask", "cloud_mask"}:
        notes.append("光谱指数和像素掩膜受传感器波段、辐射定标、季节、大气和阈值影响；跨期比较前应统一处理口径。")
    notes.append("面积为影像像元或模型掩膜换算结果，不作为产权、测绘或法定统计面积。")
    return notes


def _artifact_rows(analyses: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    keys = (
        ("result_url", "结果预览"), ("mask_url", "合并掩膜 GeoTIFF"),
        ("instance_raster_url", "实例标签 GeoTIFF"), ("vector_url", "矢量 GeoJSON"),
        ("instances_url", "实例明细 JSON"), ("metrics_url", "指标 JSON"),
        ("detections_url", "检测明细 JSON"), ("download_url", "派生栅格"),
    )
    rows = []
    seen = set()
    for entry in analyses:
        payload = entry.get("geospatial_result")
        if not isinstance(payload, dict):
            continue
        for key, label in keys:
            value = payload.get(key)
            if not isinstance(value, str) or not value:
                continue
            filename = Path(urlparse(value).path).name
            marker = (key, filename)
            if marker in seen:
                continue
            seen.add(marker)
            rows.append((_analysis_label(entry), label, filename or value))
    return rows


def _analysis_type(entry: dict[str, Any]) -> str:
    payload = entry.get("geospatial_result") or entry.get("tool_result") or {}
    return str(payload.get("type") or "") if isinstance(payload, dict) else ""


def _analysis_label(entry: dict[str, Any]) -> str:
    labels = {
        "raster_inspect": "影像质检", "instance_segmentation": "SAM3 实例分割", "segmentation": "历史地物分类",
        "detection": "目标检测", "ndvi": "NDVI", "spectral_index": "光谱指数", "water_mask": "水体掩膜",
        "cloud_mask": "云与阴影", "composite": "波段组合", "ocr": "文字识别", "clip_reproject": "裁剪与重投影",
        "change_detection": "多时相变化检测", "spatial_overlay": "受灾建筑空间叠置",
        "eo_foundation_segment": "基础模型专向解译", "active_fires": "近实时火点监测",
    }
    payload = entry.get("geospatial_result") or entry.get("tool_result") or {}
    if isinstance(payload, dict) and payload.get("type") == "spectral_index":
        return str(payload.get("index_type") or "光谱指数").upper()
    return labels.get(_analysis_type(entry), "分析结果")


def _index_interpretation(name: str, mean: Any) -> str | None:
    if not _number(mean) or name.upper() != "NDVI":
        return None
    value = float(mean)
    if value >= 0.6:
        level = "整体植被信号较强"
    elif value >= 0.3:
        level = "整体呈中等植被信号"
    elif value >= 0.1:
        level = "整体植被信号偏弱或地表类型混合"
    else:
        level = "整体以低植被信号或非植被像素为主"
    return f"按 NDVI 的通用相对判读，该影像均值为 {value:.3f}，{level}；具体地物仍需结合季节、传感器和现场信息确认。"


def _format_area(value: Any) -> str:
    area = float(value)
    if area >= 1_000_000:
        return f"{area:,.2f} 平方米（{area / 1_000_000:.3f} 平方公里）"
    if area >= 10_000:
        return f"{area:,.2f} 平方米（{area / 10_000:.3f} 公顷）"
    return f"{area:,.2f} 平方米"


def _fmt_number(value: Any) -> str:
    return f"{float(value):.4g}" if _number(value) else "—"


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, dict):
        return "、".join(f"{key}={item}" for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt_number(item) if _number(item) else str(item) for item in value)
    return str(value)
