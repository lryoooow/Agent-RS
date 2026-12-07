from fastapi import APIRouter, Depends

from app.api.deps import require_authenticated_user
from app.api.mcp_admin import router as mcp_admin_router
from app.api.routes.auth import router as auth_router
from app.api.routes.chat import router as chat_router
from app.api.routes.config import router as config_router
from app.api.routes.conversations import router as conversations_router
from app.api.routes.documents import router as documents_router
from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.health import router as health_router
from app.api.routes.imagery import router as imagery_router
from app.api.routes.memories import router as memories_router
from app.api.routes.nearby_buildings import router as nearby_buildings_router
from app.api.routes.report import router as report_router
from app.api.routes.scenes import router as scenes_router
from app.api.routes.satellites import router as satellites_router
from app.api.routes.ontology import router as ontology_router
from app.api.routes.storage import router as storage_router

router = APIRouter()

# 路由模块在这里注册；各模块对公开探活、启动配置和认证端点分别声明依赖。
# 完整 config 与 health/details 在生产模式下由 require_authenticated_user 保护。
router.include_router(health_router)
router.include_router(config_router)
router.include_router(auth_router)

# 数据类路由：统一挂强制登录依赖（auth_required 时未登录→401）。
# 把"必须登录"落到服务端，绕过前端 UI 直接打接口同样被拦。
_auth_dep = [Depends(require_authenticated_user)]
router.include_router(chat_router, dependencies=_auth_dep)
router.include_router(documents_router, dependencies=_auth_dep)
router.include_router(knowledge_router, dependencies=_auth_dep)
router.include_router(conversations_router, dependencies=_auth_dep)
router.include_router(memories_router, dependencies=_auth_dep)
router.include_router(imagery_router, dependencies=_auth_dep)
router.include_router(report_router, dependencies=_auth_dep)
router.include_router(scenes_router, dependencies=_auth_dep)
router.include_router(nearby_buildings_router, dependencies=_auth_dep)

router.include_router(satellites_router, dependencies=_auth_dep)
router.include_router(ontology_router, dependencies=_auth_dep)
router.include_router(storage_router, dependencies=_auth_dep)
router.include_router(mcp_admin_router)
