"""可选嵌入适配器。构造与状态检查均不加载权重，也不访问外部服务。"""

from __future__ import annotations

import hashlib
import math
import threading
from concurrent.futures import Future, TimeoutError as FutureTimeout
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.core import applog
from app.core.config import Settings, get_settings


class EmbeddingUnavailable(Exception):
    """可展示给调用方的脱敏失败原因；不包含原始异常或请求内容。"""


class Embedder(Protocol):
    model_id: str
    dimension: int

    def embed_query(self, text: str, *, timeout: float | None = None) -> list[float]: ...
    def embed_texts(self, texts: list[str], *, timeout: float | None = None) -> list[list[float]]: ...


def _unit(values: object, dimension: int) -> list[float]:
    if not isinstance(values, (list, tuple)) or len(values) != dimension:
        raise EmbeddingUnavailable("嵌入向量维度不匹配")
    try:
        vector = [float(value) for value in values]
    except (TypeError, ValueError, OverflowError) as exc:
        raise EmbeddingUnavailable("嵌入向量格式无效") from exc
    if not all(math.isfinite(value) for value in vector):
        raise EmbeddingUnavailable("嵌入向量含非有限数值")
    norm = math.sqrt(sum(value * value for value in vector))
    if not math.isfinite(norm) or norm <= 0:
        raise EmbeddingUnavailable("嵌入向量长度无效")
    return [value / norm for value in vector]


def _texts(texts: list[str]) -> None:
    if not isinstance(texts, list) or not all(isinstance(text, str) and text.strip() for text in texts):
        raise ValueError("嵌入输入必须是非空文本列表")


class HashEmbedder:
    """测试专用：每个文本确定性地生成单位向量。"""

    def __init__(self, settings: Settings):
        self.model_id = "fake/sha256"
        self.dimension = settings.embedding_dim

    def embed_query(self, text: str, *, timeout: float | None = None) -> list[float]:
        return self.embed_texts([text], timeout=timeout)[0]

    def embed_texts(self, texts: list[str], *, timeout: float | None = None) -> list[list[float]]:
        _texts(texts)
        result = []
        for text in texts:
            vector = []
            for index in range(self.dimension):
                digest = hashlib.sha256(f"{text}\0{index}".encode()).digest()
                vector.append(int.from_bytes(digest[:8], "big") / 2**64 - 0.5)
            result.append(_unit(vector, self.dimension))
        return result


class LocalBGEEmbedder:
    """仅从本机缓存加载模型；缺包或缺权重时抛出 EmbeddingUnavailable。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model_id = settings.embedding_model
        self.dimension = settings.embedding_dim
        self._model = None
        self._lock = threading.Lock()
        self._load_failed = False
        self._pending = threading.BoundedSemaphore(1)

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def load_failed(self) -> bool:
        return self._load_failed

    def _load(self):
        with self._lock:
            if self._model is not None:
                return self._model
            if self._load_failed:
                raise EmbeddingUnavailable("本机嵌入模型不可用")
            try:
                from sentence_transformers import SentenceTransformer
                model = SentenceTransformer(
                    self.model_id, device=self.settings.embedding_device, local_files_only=True
                )
                model.max_seq_length = self.settings.embedding_max_tokens
                if model.get_sentence_embedding_dimension() != self.dimension:
                    raise EmbeddingUnavailable("本机嵌入模型维度与配置不符")
            except Exception as exc:
                self._load_failed = True
                raise EmbeddingUnavailable("本机嵌入模型或缓存权重不可用") from exc
            self._model = model
            return model

    def warmup(self) -> None:
        self._load()

    def embed_query(self, text: str, *, timeout: float | None = None) -> list[float]:
        return self.embed_texts([text], timeout=timeout)[0]

    def embed_texts(self, texts: list[str], *, timeout: float | None = None) -> list[list[float]]:
        _texts(texts)
        if not texts:
            return []
        if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
            raise ValueError("timeout 必须大于 0")
        if not self._pending.acquire(blocking=False):
            raise EmbeddingUnavailable("本机嵌入正在处理其他请求")

        def encode() -> list[list[float]]:
            model = self._load()
            vectors = []
            for start in range(0, len(texts), self.settings.embedding_batch_size):
                batch = texts[start:start + self.settings.embedding_batch_size]
                encoded = model.encode(batch, batch_size=self.settings.embedding_batch_size,
                                       normalize_embeddings=True, show_progress_bar=False)
                vectors.extend(_unit(row.tolist() if hasattr(row, "tolist") else row, self.dimension)
                               for row in encoded)
            return vectors

        future: Future[list[list[float]]] = Future()

        def run() -> None:
            try:
                future.set_result(encode())
            except BaseException as exc:
                future.set_exception(exc)
            finally:
                self._pending.release()

        threading.Thread(target=run, name="doghunt-embed", daemon=True).start()
        try:
            return future.result(timeout=timeout)
        except FutureTimeout as exc:
            raise EmbeddingUnavailable("本机嵌入超时") from exc
        except EmbeddingUnavailable:
            raise
        except Exception as exc:
            raise EmbeddingUnavailable("本机嵌入失败") from exc


class HttpEmbedder:
    """显式选用的 OpenAI 兼容 /embeddings；与聊天模型凭证完全分开。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model_id = settings.embedding_model
        self.dimension = settings.embedding_dim

    def _url(self) -> str:
        base = self.settings.embedding_http_url.strip().rstrip("/")
        try:
            parsed = urlsplit(base)
            valid_port = parsed.port is None or 1 <= parsed.port <= 65535
        except ValueError as exc:
            raise EmbeddingUnavailable("HTTP 嵌入地址未配置或格式无效") from exc
        if (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username
                or parsed.password or parsed.query or parsed.fragment or not parsed.hostname or not valid_port):
            raise EmbeddingUnavailable("HTTP 嵌入地址未配置或格式无效")
        return base if parsed.path.endswith("/embeddings") else f"{base}/embeddings"

    def embed_query(self, text: str, *, timeout: float | None = None) -> list[float]:
        return self.embed_texts([text], timeout=timeout)[0]

    def embed_texts(self, texts: list[str], *, timeout: float | None = None) -> list[list[float]]:
        _texts(texts)
        if not texts:
            return []
        seconds = self.settings.embedding_http_timeout_seconds if timeout is None else timeout
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("timeout 必须大于 0")
        key = self.settings.embedding_http_api_key.get_secret_value().strip()
        applog.register_secret(key)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            url = self._url()
            with httpx.Client(timeout=seconds, follow_redirects=False, trust_env=False) as client:
                response = client.post(url, json={"model": self.model_id, "input": texts}, headers=headers)
            if response.is_redirect:
                raise EmbeddingUnavailable("HTTP 嵌入服务返回重定向")
            if response.status_code != 200:
                raise EmbeddingUnavailable(f"HTTP 嵌入服务返回状态 {response.status_code}")
            data = response.json()["data"]
            if not isinstance(data, list) or len(data) != len(texts):
                raise EmbeddingUnavailable("HTTP 嵌入响应数量无效")
            ordered: list[list[float] | None] = [None] * len(texts)
            for item in data:
                index = item["index"]
                if type(index) is not int or not 0 <= index < len(texts) or ordered[index] is not None:
                    raise EmbeddingUnavailable("HTTP 嵌入响应索引无效")
                ordered[index] = _unit(item["embedding"], self.dimension)
            if any(row is None for row in ordered):
                raise EmbeddingUnavailable("HTTP 嵌入响应缺少向量")
            return ordered  # type: ignore[return-value]
        except EmbeddingUnavailable:
            raise
        except Exception as exc:
            raise EmbeddingUnavailable("HTTP 嵌入服务不可用或响应无效") from exc


_cached: Embedder | None = None
_cached_settings: Settings | None = None
_cache_lock = threading.Lock()


def _local_model_config(settings: Settings) -> tuple:
    return (settings.embedding_model, settings.embedding_device, settings.embedding_dim,
            settings.embedding_batch_size, settings.embedding_max_tokens)


def get_embedder(settings: Settings | None = None) -> Embedder:
    """本机模型只在嵌入配置变化时替换，不因召回策略改变而重载。"""
    global _cached, _cached_settings
    settings = settings or get_settings()
    with _cache_lock:
        if (isinstance(_cached, LocalBGEEmbedder) and _cached_settings is not None
                and settings.embedding_provider == "local"
                and _local_model_config(_cached_settings) == _local_model_config(settings)):
            return _cached
        if _cached is None or _cached_settings is not settings:
            cls = {"local": LocalBGEEmbedder, "http": HttpEmbedder, "fake": HashEmbedder}[settings.embedding_provider]
            _cached = cls(settings)
            _cached_settings = settings
        return _cached


def embedding_state(settings: Settings | None = None) -> tuple[str, str]:
    """只读进程状态；不加载模型，也不请求 HTTP。"""
    settings = settings or get_settings()
    embedder = get_embedder(settings)
    if settings.embedding_provider == "fake":
        return "fake", "确定性测试向量"
    if settings.embedding_provider == "http":
        try:
            embedder._url()  # type: ignore[attr-defined]
        except EmbeddingUnavailable:
            return "not_configured", "HTTP 嵌入地址未配置或格式无效"
        return "configured", "HTTP 嵌入已配置；未发起连接检查"
    if embedder.loaded:  # type: ignore[attr-defined]
        return "ok", "本机模型已加载"
    if embedder.load_failed:  # type: ignore[attr-defined]
        return "down", "本机模型或缓存权重不可用"
    return "not_loaded", "本机模型尚未加载"
