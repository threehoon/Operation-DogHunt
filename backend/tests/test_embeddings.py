"""P5.1 离线检查：不安装模型、不下载权重、不连接 HTTP 服务。"""

import _isolation  # noqa: F401
import io
import json
import math
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic import SecretStr

from app.core.config import Settings, get_settings
from app.integrations.embeddings import (
    EmbeddingUnavailable, HashEmbedder, HttpEmbedder, LocalBGEEmbedder, embedding_state, get_embedder,
)


def settings(**kwargs):
    return Settings(_env_file=None, **{"embedding_dim": 4, **kwargs})


class HashTests(unittest.TestCase):
    def test_repeatable_unit_vectors_and_batch(self):
        embedder = HashEmbedder(settings())
        first = embedder.embed_query("你好")
        self.assertEqual(first, embedder.embed_texts(["你好", "其他"])[0])
        self.assertNotEqual(first, embedder.embed_query("其他"))
        self.assertEqual(len(first), 4)
        self.assertAlmostEqual(math.sqrt(sum(x * x for x in first)), 1)
        self.assertEqual(embedder.embed_texts([]), [])


class LocalTests(unittest.TestCase):
    def test_parent_modes_reuse_same_local_model_but_embedding_changes_replace_it(self):
        config = settings(embedding_provider="local")
        original = get_embedder(config)
        for mode in ("off", "boost", "filter"):
            with self.subTest(mode=mode):
                self.assertIs(get_embedder(config.model_copy(update={"memory_parent_recall": mode})), original)
        for key, value in {"embedding_dim": 8, "embedding_device": "mps", "embedding_model": "other",
                           "embedding_batch_size": 1, "embedding_max_tokens": 16, "embedding_provider": "fake"}.items():
            with self.subTest(key=key):
                current = get_embedder(config)
                self.assertIsNot(get_embedder(config.model_copy(update={key: value})), current)

    def test_lazy_cached_only_batch_and_dimension(self):
        calls = []

        class FakeModel:
            def __init__(self, model_id, *, device, local_files_only):
                calls.append((model_id, device, local_files_only))

            def get_sentence_embedding_dimension(self):
                return 4

            def encode(self, texts, **kwargs):
                calls.append((list(texts), kwargs))
                return [[3, 4, 0, 0] for _ in texts]

        with patch.dict("sys.modules", {"sentence_transformers": type("Module", (), {"SentenceTransformer": FakeModel})()}):
            embedder = LocalBGEEmbedder(settings(embedding_provider="local", embedding_batch_size=2))
            self.assertFalse(embedder.loaded)
            rows = embedder.embed_texts(["a", "b", "c"], timeout=1)
        self.assertTrue(embedder.loaded)
        self.assertEqual(calls[0], ("BAAI/bge-m3", "cpu", True))
        self.assertEqual([len(call[0]) for call in calls[1:]], [2, 1])
        self.assertTrue(all(abs(row[0] - .6) < 1e-9 for row in rows))

    def test_missing_dependency_sanitized(self):
        with patch.dict("sys.modules", {"sentence_transformers": None}):
            embedder = LocalBGEEmbedder(settings(embedding_provider="local"))
            with self.assertRaisesRegex(EmbeddingUnavailable, "缓存权重不可用") as captured:
                embedder.embed_query("test")
        self.assertNotIn("sentence_transformers", str(captured.exception))

    def test_health_does_not_load_model(self):
        config = settings(embedding_provider="local")
        with patch.object(LocalBGEEmbedder, "_load", side_effect=AssertionError("loaded")):
            self.assertEqual(embedding_state(config)[0], "not_loaded")


class RecallEvaluationTests(unittest.TestCase):
    def setUp(self):
        for name in ("_cached", "_cached_settings"):
            self.enterContext(patch(f"app.integrations.embeddings.{name}", None))
        self.addCleanup(get_settings.cache_clear)

    def test_offline_evaluator_separates_raw_scores_and_reuses_loaded_encoder(self):
        from app.services.memory import evaluate

        components = {text: index for index, case in enumerate(evaluate.CASES)
                      for text in (case.query, f"{case.title}\n{case.body}")}
        loads = []

        class FixtureModel:
            def __init__(self, model_id, *, device, local_files_only):
                loads.append((model_id, device, local_files_only))

            def get_sentence_embedding_dimension(self):
                return 1024

            def encode(self, texts, **kwargs):
                return [[float(i == components.get(text, 1023)) for i in range(1024)] for text in texts]

        stdout, stderr = io.StringIO(), io.StringIO()
        with (patch.dict("os.environ", {"DOGHUNT_EMBEDDING_BATCH_SIZE": "2"}),
              patch.dict("sys.modules", {"sentence_transformers": SimpleNamespace(SentenceTransformer=FixtureModel)}),
              patch("sys.argv", ["evaluate"]), patch.object(evaluate, "version", return_value="fixture"),
              redirect_stdout(stdout), redirect_stderr(stderr)):
            self.assertEqual(evaluate.main(), 0, stderr.getvalue())
        result = json.loads(stdout.getvalue())
        self.assertEqual(loads, [("BAAI/bge-m3", "cpu", True)])
        self.assertEqual(set(result["modes"]), set(evaluate.MODES))
        self.assertEqual(result["recommended_mode"], "off")  # Keep default when hits are tied.
        self.assertEqual(result["modes"]["off"]["hits"], 10)
        self.assertEqual(list(result["scores"]["positive"].values()), [1.] * 10)
        for scores in result["scores"]["unrelated"].values():
            self.assertEqual(list(scores.values()), [0.] * 10)
        self.assertEqual(len(result["fixture_sha256"]), 64)

    def test_cli_fails_without_optional_model_dependency(self):
        from app.services.memory import evaluate

        stderr = io.StringIO()
        self.addCleanup(get_settings.cache_clear)
        with (patch.dict("os.environ"), patch.dict("sys.modules", {"sentence_transformers": None}),
              patch("sys.argv", ["evaluate"]), redirect_stderr(stderr)):
            self.assertEqual(evaluate.main(), 2)
        self.assertIn("缓存权重或可选 Python 依赖不可用", stderr.getvalue())


class HttpTests(unittest.TestCase):
    def test_opt_in_uses_separate_key_no_redirect_and_ordered_normalized_vectors(self):
        config = settings(
            embedding_provider="http", embedding_http_url="https://embedding.example/v1",
            embedding_http_api_key=SecretStr("EmbedSecret123"),
            model_api_key=SecretStr("ChatSecret123"),
        )
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"data": [
                {"index": 1, "embedding": [0, 4, 0, 0]},
                {"index": 0, "embedding": [3, 4, 0, 0]},
            ]})

        original_client = httpx.Client
        with patch("app.integrations.embeddings.httpx.Client",
                   side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs)) as client:
            rows = HttpEmbedder(config).embed_texts(["a", "b"])
        self.assertEqual(client.call_args.kwargs["follow_redirects"], False)
        self.assertEqual(client.call_args.kwargs["trust_env"], False)
        self.assertEqual(str(requests[0].url), "https://embedding.example/v1/embeddings")
        self.assertEqual(requests[0].headers["authorization"], "Bearer EmbedSecret123")
        self.assertNotIn("ChatSecret123", str(requests[0].headers))
        self.assertAlmostEqual(rows[0][0], .6)
        self.assertAlmostEqual(rows[1][1], 1)

    def test_redirect_and_bad_vector_are_sanitized(self):
        config = settings(embedding_provider="http", embedding_http_url="https://embedding.example")
        original_client = httpx.Client
        for response in (
            httpx.Response(302, headers={"location": "https://other.example"}),
            httpx.Response(200, content=b'{"data":[{"index":0,"embedding":[NaN,0,0,0]}]}'),
            httpx.Response(200, json={"data": [{"index": 0, "embedding": [1, 0, 0]}]}),
            httpx.Response(200, json={"data": [{"index": 1, "embedding": [1, 0, 0, 0]}]}),
        ):
            with self.subTest(response=response.status_code):
                with patch("app.integrations.embeddings.httpx.Client",
                           side_effect=lambda **kwargs: original_client(
                               transport=httpx.MockTransport(lambda _: response), **kwargs)):
                    with self.assertRaises(EmbeddingUnavailable):
                        HttpEmbedder(config).embed_query("private")

    def test_invalid_address_never_calls_http(self):
        config = settings(embedding_provider="http", embedding_http_url="https://user:pass@example.test/v1")
        with patch("app.integrations.embeddings.httpx.Client") as client:
            with self.assertRaises(EmbeddingUnavailable):
                HttpEmbedder(config).embed_query("private")
        client.assert_not_called()
