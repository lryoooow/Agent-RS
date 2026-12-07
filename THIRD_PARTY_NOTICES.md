# Third-party notices

## SAM3

Agent-RS 提供连接私有 SAM3 推理服务的网关。公开网关镜像的构建输入仅有网关程序及其 Python 依赖，模型权重、模型实现和厂商运行时由部署者独立取得。各组件的使用、发布与再分发遵循相应权利人的授权。部署方法见 [SAM3 网关指南](docs/segmentation-deployment.md)。

## satvis

The satellite orbit workspace includes a pinned build of [Flowm/satvis](https://github.com/Flowm/satvis), copyright Florian Mauracher and contributors, used under the MIT License. The deployed build includes its `LICENSE.txt` file.

Agent-RS keeps satvis in an isolated iframe and uses its documented URL parameters for satellite selection, task location, time and scene configuration. Satellite orbital elements are refreshed from CelesTrak when the vendor build is produced and are bundled as a static fallback.

## Earth Textures & 3D Satellite Models (`ops/satvis-assets/globe-upgrade/`)

- **NASA Visible Earth / Earth Observatory** (Public Domain / NASA Media Usage Guidelines): Blue Marble Next Generation daytime imagery and Black Marble nighttime city lights tiles used for the real-time day/night sunset globe shader.
- **NASA 3D Resources & Flowm/satvis** (Public Domain / MIT License): Lightweight `.glb` 3D satellite models bundled for orbit visualization.
