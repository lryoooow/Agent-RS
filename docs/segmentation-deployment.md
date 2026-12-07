# SAM3 开放词汇实例分割部署

## 能力定位

平台使用 SAM3 作为统一的开放词汇目标提取能力。用户可以输入一个或多个概念，例如“建筑”“船舶”“车辆”，服务返回每个实例的边界框、掩膜、置信度和编号。后端把推理网格恢复为原影像坐标，生成预览 PNG、合并掩膜 GeoTIFF、实例标签 GeoTIFF、GeoJSON、实例 JSON 与指标 JSON。

旧地物分类运行时及其固定四分类接口已移除。现行工具名为 `segment_instances`，地图框选可以通过 ROI 参数直接限制推理范围。

## 公开仓库与私有推理服务

本项目发布 SAM3 的 Docker MCP 网关。镜像构建上下文为 `docker/sam3_gateway/`，只打包网关代码。SAM3 模型、权重、厂商运行时和推理镜像由部署者在有权使用的私有环境中提供。本项目许可仅覆盖本项目有权发布的内容，获取或再分发 SAM3 请以其权利人的授权为准。

```bash
docker build -t rs-sam3-gateway:local docker/sam3_gateway
```

同一台 Linux 主机上，将后端 `SAM3_TRANSPORT` 设为 `stdio_docker`，`SAM3_SERVICE_URL` 指向私有服务，`SAM3_UPSTREAM_ROOT` 填推理服务实际看到的影像根目录。网关默认使用宿主机网络连接回环服务，按次接收 `segment_instances` 的 MCP 调用。请求只携带服务端产生的相对任务编号和分割概念，网关本身无需模型、GPU 或影像卷。后端和私有服务必须能看到同一批任务文件。

也可在推理主机运行常驻网关。下列命令从环境读取私有令牌和推理根目录。后端另行配置 `SAM3_TRANSPORT=streamable_http`、`SAM3_GATEWAY_URL` 和相同的 `SAM3_GATEWAY_TOKEN`。示例绑定本机回环，跨主机时使用受控网络与经过认证的 TLS 入口。

```bash
docker run --rm --read-only --tmpfs /tmp --cap-drop ALL --network host \
  -e MCP_TRANSPORT=streamable_http -e MCP_OPERATOR_TOKEN \
  -e SAM3_UPSTREAM_URL=http://127.0.0.1:18082 -e SAM3_UPSTREAM_ROOT \
  rs-sam3-gateway:local
```

默认 MCP 端点为 `http://127.0.0.1:18133/mcp`。网关报告提交与收到完整结果两个里程碑。私有服务的现行 `/infer` 接口只返回最终结果，界面等待期间显示未定进度。超时且上游状态未知时，后端会保留本次私有任务目录，以便推理进程安全结束。已有部署可设 `SAM3_TRANSPORT=local_service` 继续直接调用私有服务。

## 服务结构

SAM3 在海光 DCU 的隔离 Python 环境中运行，由 systemd 管理，只监听服务器回环地址：

```text
Agent-RS 后端 → Docker MCP 网关 → 私有 /infer → SAM3 GPU 推理
                         └── /health 健康检查
```

服务文件为 `ops/agent-rs-sam3.service`，HTTP 入口为 `ops/sam3_service.py`。默认部署目录与影像访问根目录由服务文件中的环境变量配置；服务拒绝读取允许目录之外的路径。

后端的 `IMAGERY_UPLOAD_DIR` 与服务的 `SAM3_ALLOWED_ROOT` 应指向同一共享目录，两个进程都需要读写权限。使用 MinIO 时，工具会把本次推理文件暂存于该目录下的 `.staging`，完成成果上传后清理；不依赖系统临时目录，因此也适用于启用 `PrivateTmp` 的服务。若分别运行在容器中，需要把共享目录挂载到相同的绝对路径。

后端配置：

```dotenv
SAM3_ENABLED=true
SAM3_SERVICE_URL=http://127.0.0.1:18082
SAM3_INFERENCE_TIMEOUT_SECONDS=900
SAM3_MAX_RESOLUTION_M=5
```

`SAM3_MAX_RESOLUTION_M` 是平台用于精细目标分割的保守像元分辨率上限，并不代表精度承诺。超过上限时后端在推理前拒绝任务，避免粗分辨率影像生成看似精细但不可靠的轮廓。

## 推理与空间恢复

服务按影像原始 RGB 语义读取通道，保留 Alpha/NoData 掩膜：后端导出推理输入 PNG 时以 Alpha 通道标记有效区，服务端把透明像元排除在分割与面积统计之外，全无效切片直接跳过不再占用 GPU。短于分块尺寸的边缘切片先补齐到方形再推理（补齐区与透明区共用同一有效区掩膜，均视为无效），避免非方形输入被模型内部 resize 拉伸变形。跨切片合并完成后，低于最小面积阈值的微小碎片按噪声丢弃，不再计入实例数；阈值由服务侧环境变量 `SAM3_MIN_INSTANCE_AREA` 配置（推理网格像元，默认 32，设 0 关闭）。大影像使用带重叠的分块推理，实例结果在后处理阶段合并。平台侧校验输出网格尺寸，并依据源影像仿射变换生成空间栅格和矢量成果；地理坐标系下不会把平方度误报为平方米。

ROI 与影像必须相交。框选范围不相交、概念无效、服务不可用或推理超时时，工具返回明确错误且不伪造结果。实例数量、轮廓、置信度和面积均属于模型识别结果，使用时应结合原始影像核查。

## 影像语义与位置

波段描述优先，其次使用 GeoTIFF 颜色解释。RGB/Alpha 文件的透明度不是近红外。若前三通道颜色标签不完整、第四通道明确为 Alpha，使用 RGB+Alpha 位置约定，并用 `positional_rgba` 标记该推断。未知多波段文件不会自动猜测传感器。

影像清单包含 WGS84 经纬度四至。`raster_inspect` 同时返回原坐标系四至、WGS84 四至和由仿射变换计算的中心。地图视角中心与影像中心属于不同状态；客户端通过 `metadata.active_imagery_id` 传递当前分析影像，服务端核验资源归属。

## 对话与交互

每次调用模型前移除本轮配额耗尽或前置条件不满足的工具，执行器保留原子配额检查。服务故障会说明原因，不诱导用户不断换轮重试。对话框支持拖动右边缘调整宽度、底边调整高度、右下角同时调整宽高；尺寸保存在浏览器并在窗口缩小时自动限制到可见范围。
