"""离线测试的隔离，必须在任何 app 模块导入前 import（每个测试文件第一行）。

- TestClient 会触发 lifespan 开始写日志文件和聊天存档，这里先把目录指到临时文件夹，不写进项目 data/。
- Settings 会读 backend/.env，而环境变量优先于 .env：这里强制把数据库换成临时 SQLite，关掉启动连库和连 Milvus 检查，
  嵌入和向量库用假实现，记忆召回、写入、维护全关（开发文档第 13.5 节）。这样本机 .env 里写了真实库和
  DOGHUNT_MEMORY_MODE=on，离线测试也不会连真实库或加载模型。召回相关测试在用例里单独打开。
"""

import atexit
import os
import sys
import tempfile
from pathlib import Path

import httpx


# 整个离线测试进程禁止使用 httpx 的真实传输层。保留 MockTransport 及 ASGI 本地调用。
def _offline_only(self, request):
    raise AssertionError('离线测试必须提供模拟 HTTP 响应')


async def _async_offline_only(self, request):
    _offline_only(self, request)


httpx.HTTPTransport.handle_request = _offline_only
httpx.AsyncHTTPTransport.handle_async_request = _async_offline_only

_temp_root = tempfile.TemporaryDirectory(prefix="doghunt-test-logs-")
atexit.register(_temp_root.cleanup)
TEMP_ROOT = _temp_root.name
TEST_DATABASE_PATH = Path(TEMP_ROOT) / "test.db"
TEST_DATABASE_URL = f"sqlite:///{TEST_DATABASE_PATH}"

FORCED_ENV = {
    "DOGHUNT_LOG_DIR": os.path.join(TEMP_ROOT, "logs"),
    "DOGHUNT_TRACE_DIR": os.path.join(TEMP_ROOT, "traces"),
    "DOGHUNT_DATABASE_URL": TEST_DATABASE_URL,
    "DOGHUNT_MODEL_PROFILES_PATH": os.path.join(TEMP_ROOT, "model-settings.json"),
    "DOGHUNT_DB_STARTUP_CHECK": "false",
    "DOGHUNT_EMBEDDING_PROVIDER": "fake",
    "DOGHUNT_EMBEDDING_HTTP_URL": "",
    "DOGHUNT_EMBEDDING_HTTP_API_KEY": "",
    "DOGHUNT_VECTORSTORE_PROVIDER": "fake",
    "DOGHUNT_MILVUS_STARTUP_CHECK": "false",
    "DOGHUNT_MEMORY_MODE": "off",
    "DOGHUNT_MEMORY_WRITE": "false",
    "DOGHUNT_MEMORY_EXPLICIT_PREFERENCES": "false",
    "DOGHUNT_FORECAST_LEARNING": "false",
    "DOGHUNT_FORECAST_LEARNING_AI": "false",
    "DOGHUNT_FORECAST_LEARNING_FETCH": "false",
    "DOGHUNT_FORECAST_LEARNING_STATS": "false",
    "DOGHUNT_FORECAST_DAILY_AUTO": "false",
    "DOGHUNT_PLAYER_DAILY_AUTO": "false",
    "DOGHUNT_FORECAST_ARCHIVE": "false",
    "DOGHUNT_WEB_SEARCH_PROVIDER": "",
    "DOGHUNT_WEB_SEARCH_API_KEY": "",
    "DOGHUNT_RESEARCH_JOURNAL": "",
    "DOGHUNT_RESEARCH_PUBLICATIONS": "",
    "DOGHUNT_RESEARCH_INPUTS": "",
    "DOGHUNT_RESEARCH_RELEASES": "",
    "DOGHUNT_MEMORY_MAINTENANCE_ENABLED": "false",
}
os.environ.update(FORCED_ENV)

# 万一有别的测试先导入了 app 并缓存了配置或 engine，清掉，让后面读到上面的测试值。
if "app.core.config" in sys.modules:
    sys.modules["app.core.config"].get_settings.cache_clear()
if "app.db.session" in sys.modules:
    sys.modules["app.db.session"].dispose_engine()
