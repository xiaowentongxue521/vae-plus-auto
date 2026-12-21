"""vaeplus —— Vae+ 自动化服务层（给网站/后台调用）。

    from vaeplus import VaeService
    svc = VaeService()                       # 默认 data/
    acc = svc.account("18789641009")
    acc.status(); acc.daily(); acc.comment_sofa(); ...

HTTP 示例（Flask）: from vaeplus.web import create_app; create_app().run(...)
CLI: python3 -m vaeplus --help
"""
from .service import (
    AccountStore,
    VaeAccountService,
    VaeService,
    ApiError,
    VaeClient,
    error_kind,
    script,
    DEFAULT_CITY,
    DEFAULT_TOPIC,
)

__all__ = [
    "AccountStore", "VaeAccountService", "VaeService", "ApiError", "VaeClient",
    "error_kind", "script", "DEFAULT_CITY", "DEFAULT_TOPIC",
]
