"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

诊断证据链路由注册在通用资源路由之前，保证 ``/api/diagnosis/*``
不会被 ``/api/{module}/{entry_id}`` 动态规则抢先匹配。
"""
from app.routers import diagnosis, resource

ROUTERS = [diagnosis, resource]
