from app.agent.tools.common import format_spectral_provenance

def validated_water_stats(stats: dict, requested_threshold: float) -> dict:
    """Validate the MCP result before exposing numbers or an artifact to the Agent."""
    if not isinstance(stats, dict):
        raise ValueError("水体计算缺少统计对象")
    for name in ("water_pct", "non_water_pct", "nodata_pct"):
        value = stats.get(name)
        if type(value) not in (int, float) or not 0 <= value <= 100:
            raise ValueError(f"缺少或无效的水体统计字段 {name}")
    if abs(sum(stats[name] for name in ("water_pct", "non_water_pct", "nodata_pct")) - 100) > 0.021:
        raise ValueError("水体、非水体和无效像元占比与整幅网格不一致")
    if stats.get("percentage_denominator", "total_pixels") != "total_pixels":
        raise ValueError("水体占比的分母与整幅网格不一致")
    if "total_pixels" in stats or "valid_pixels" in stats or "nodata_pixels" in stats:
        total, valid, nodata = (stats.get(k) for k in ("total_pixels", "valid_pixels", "nodata_pixels"))
        if not all(type(n) is int for n in (total, valid, nodata)) or total <= 0 or not 0 < valid <= total or total-valid != nodata:
            raise ValueError("水体统计缺少有效像元或像元数量不一致")
        if abs(100*nodata/total - stats["nodata_pct"]) > 0.005001:
            raise ValueError("无效像元计数与占比不一致")
    elif stats["nodata_pct"] == 100:
        raise ValueError("缺少可核验的有效像元，无法报告水体占比")
    threshold = stats.get("threshold_value", stats.get("ndwi_threshold"))
    reported = stats.get("ndwi_threshold", threshold)
    for value in (threshold, reported):
        if type(value) not in (int, float) or not -1 <= value <= 1 or abs(value-requested_threshold) > 0.00005001:
            raise ValueError("NDWI 阈值缺失或与本次调用不一致")
    return {**stats, "ndwi_threshold": reported}


def checked_mask_counts(source_path, result_path, stats):
    """Check the delivered class raster on its native grid before publishing percentages."""
    import numpy as np
    import rasterio

    counts = np.zeros(3, dtype=np.int64)
    with rasterio.open(source_path) as source, rasterio.open(result_path) as mask:
        if (source.shape != mask.shape or source.crs != mask.crs or source.transform != mask.transform
                or mask.count != 1 or mask.dtypes[0] != "uint8"):
            raise ValueError("水体掩膜的网格或分类类型与输入影像不一致")
        for _, window in mask.block_windows(1):
            block = mask.read(1, window=window)
            tally = np.bincount(block.ravel(), minlength=3)
            if len(tally) != 3:
                raise ValueError("水体掩膜含未知分类编码")
            counts += tally
    land, water, nodata = map(int, counts)
    total = land + water + nodata
    valid = water + land
    if valid == 0:
        raise ValueError("水体掩膜没有有效像元")
    computed = {"total_pixels": total, "valid_pixels": valid, "nodata_pixels": nodata,
                "water_pixels": water, "non_water_pixels": land}
    for name, count in computed.items():
        if name in stats and (type(stats[name]) is not int or stats[name] != count):
            raise ValueError(f"掩膜像元计数与统计字段 {name} 不一致")
    for name, count in (("water_pct", water), ("non_water_pct", land), ("nodata_pct", nodata)):
        if abs(stats[name] - 100 * count / total) > 0.005001:
            raise ValueError(f"掩膜像元计数与占比字段 {name} 不一致")
    if "water_valid_pct" in stats:
        value = stats["water_valid_pct"]
        if type(value) not in (int, float) or not 0 <= value <= 100 or abs(value - 100 * water / valid) > 0.005001:
            raise ValueError("有效像元内水体占比与掩膜不一致")
    return {
        **stats, **computed, "percentage_denominator": "total_pixels",
        "water_pct": 100 * water / total,
        "non_water_pct": 100 * land / total,
        "nodata_pct": 100 * nodata / total,
        "water_valid_pct": 100 * water / valid,
    }


def format_pixel_fraction(count: int, total: int) -> str:
    if count == 0:
        percent = "0.00%"
    elif 0 < 100 * count / total < 0.01:
        percent = "<0.01%"
    elif count < total and 100 * count / total > 99.99:
        percent = ">99.99%"
    else:
        percent = f"{100 * count / total:.2f}%"
    return f"{percent}（{count}/{total} 像元）"


def format_water_mask_context(imagery_id: str, stats: dict, result_filename: str) -> str:
    """Format water mask results as LLM-readable context."""
    lines = [
        "## 水体掩膜结果",
        "职责：只解释本次水体掩膜的真实占比统计，不编造未返回的地物或精确水域面积。",
        "边界：本工具为 NDWI 阈值法粗筛（非精确水体提取模型），结果用于水域范围的快速参考，"
        "可能漏检细小水体/混合像元，或在阴影、暗色地表、湿地处误判；如需精确水域面积需专业产品或人工核对。",
        "",
        "- 占比以整幅影像像元总数为分母。",
        f"- 影像ID: {imagery_id}",
        f"- 水体占比: {format_pixel_fraction(stats['water_pixels'], stats['total_pixels'])}",
        f"- 非水体占比: {format_pixel_fraction(stats['non_water_pixels'], stats['total_pixels'])}",
        f"- 无效像素占比: {format_pixel_fraction(stats['nodata_pixels'], stats['total_pixels'])}",
        f"- NDWI 阈值: {stats['ndwi_threshold']}",
        f"- 结果文件: {result_filename}",
        "",
        "掩膜分类编码: 0=非水体, 1=水体, 2=无效。",
        "",
    ]
    lines.extend(format_spectral_provenance(stats))
    return "\n".join(lines)
