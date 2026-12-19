"""Targeted tests for ARA TRACE redaction, manifest and completeness helpers."""

import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from data_factory.adapters.workspace import visible_slice
from data_factory.common.client import Client
from data_factory.common.schema import canonical, digest
from data_factory.common.storage import Store, safe
from data_factory.trace_capture import (
    REDACTION_RULES_VERSION,
    TraceScanError,
    build_run_manifest,
    record_run_manifest,
    redact_payload,
    verify_trace_completeness,
)


def _fixture_task():
    return {
        "target": "task-fixture",
        "description": "cancel order",
        "obligations": ["root"],
        "unknowns": [],
        "permissions": [],
        "catalog": [],
        "hidden_tests": "DO NOT EXPOSE",
        "reference": "SECRET ANSWER",
    }


def _fixture_visible_and_action():
    state = visible_slice(_fixture_task())
    base_revision = digest(state)
    action = {
        "action": "REQUIRE",
        "target": state["target"],
        "base_revision": base_revision,
        "params": {"query": "missing business fact"},
        "dependencies": [],
        "obligations": state["obligations"],
        "rationale": "Need an independent fact",
    }
    visible = dict(state, base_revision=base_revision)
    return visible, action


def _store_surface(store):
    chunks = []
    connection = store.connect()
    try:
        rows = connection.execute("SELECT channel, id, payload FROM records").fetchall()
    finally:
        connection.close()
    for channel, record_id, payload in rows:
        chunks.extend((str(channel), str(record_id), str(payload)))
    artifacts = Path(store.root) / "artifacts"
    if artifacts.exists():
        for path in sorted(artifacts.iterdir()):
            if path.is_file():
                chunks.append(path.name)
                chunks.append(path.read_text())
    return "\n".join(chunks)


def _store_byte_surface(store):
    return b"\n".join(
        path.read_bytes()
        for path in sorted(Path(store.root).rglob("*"))
        if path.is_file()
    )


class TraceCaptureRedactionTests(unittest.TestCase):
    def test_redacts_credential_keys_without_mutating_input(self):
        original = {
            "visible": {
                "api_key": "SENTINEL_API_KEY_7Q",
                "nested": [{"access_token": "SENTINEL_ACCESS_TOKEN_9Z"}],
            }
        }
        snapshot = copy.deepcopy(original)

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertEqual(original, snapshot)
        self.assertIs(original["visible"]["nested"][0]["access_token"], snapshot["visible"]["nested"][0]["access_token"])
        self.assertEqual(redacted["visible"]["api_key"], "[REDACTED:credential_key]")
        self.assertEqual(redacted["visible"]["nested"][0]["access_token"], "[REDACTED:credential_key]")
        self.assertFalse(replay_exact)
        rendered = canonical(redacted)
        self.assertNotIn("SENTINEL_API_KEY_7Q", rendered)
        self.assertNotIn("SENTINEL_ACCESS_TOKEN_9Z", rendered)
        self.assertEqual(len(redactions), 2)
        for entry in redactions:
            self.assertEqual(entry["type"], "credential_key")
            self.assertEqual(entry["rules_version"], REDACTION_RULES_VERSION)
            self.assertEqual(len(entry["redacted_digest"]), 64)
            self.assertIn("path", entry)
        self.assertEqual({entry["path"] for entry in redactions}, {"$.visible.api_key", "$.visible.nested[0].access_token"})
        self.assertNotIn("SENTINEL_API_KEY_7Q", canonical(redactions))
        self.assertNotIn("SENTINEL_ACCESS_TOKEN_9Z", canonical(redactions))

    def test_redacts_bearer_and_sk_tokens(self):
        original = {"text": "Authorization: Bearer SENTINEL_BEARER_TOKEN_5 and key sk-SENTINELKEY123456"}
        snapshot = copy.deepcopy(original)

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertEqual(original, snapshot)
        self.assertFalse(replay_exact)
        self.assertIn("[REDACTED:bearer_token]", redacted["text"])
        self.assertIn("[REDACTED:sk_key]", redacted["text"])
        self.assertNotIn("SENTINEL_BEARER_TOKEN_5", canonical(redacted))
        self.assertNotIn("sk-SENTINELKEY123456", canonical(redacted))
        self.assertEqual({entry["type"] for entry in redactions}, {"bearer_token", "sk_key"})
        self.assertTrue(all(entry["path"] == "$.text" for entry in redactions))
        self.assertTrue(all(entry["rules_version"] == REDACTION_RULES_VERSION for entry in redactions))
        self.assertNotIn("SENTINEL_BEARER_TOKEN_5", canonical(redactions))
        self.assertNotIn("SENTINELKEY123456", canonical(redactions))

    def test_redacts_assignment_forms_and_remains_safe_and_idempotent(self):
        cases = {
            "Authorization: Bearer SENTINEL_AUTH_BEARER_1": ("[REDACTED:bearer_token]", "bearer_token"),
            "authorization=SENTINEL_AUTH_2": ("[REDACTED:credential_key]", "credential_key"),
            "api_key=SENTINEL_API_KEY_3": ("[REDACTED:credential_key]", "credential_key"),
            "password: SENTINEL_PASSWORD_4": ("[REDACTED:credential_key]", "credential_key"),
            "access_token=SENTINEL_ACCESS_TOKEN_5": ("[REDACTED:credential_key]", "credential_key"),
            "private_key=SENTINEL_PRIVATE_KEY_6": ("[REDACTED:credential_key]", "credential_key"),
        }
        for original, (expected, expected_type) in cases.items():
            with self.subTest(original=original):
                redacted, redactions, replay_exact = redact_payload({"text": original})

                self.assertEqual(redacted["text"], expected)
                self.assertFalse(replay_exact)
                safe(redacted)
                self.assertEqual(len(redactions), 1)
                entry = redactions[0]
                self.assertEqual(set(entry), {"type", "path", "rules_version", "redacted_digest"})
                self.assertEqual(entry["type"], expected_type)
                self.assertEqual(entry["path"], "$.text")
                self.assertEqual(entry["rules_version"], REDACTION_RULES_VERSION)
                self.assertEqual(entry["redacted_digest"], digest(expected))
                self.assertNotIn("SENTINEL_", canonical(redacted))
                self.assertNotIn("SENTINEL_", canonical(redactions))

                again, again_redactions, again_replay_exact = redact_payload(redacted)
                self.assertEqual(again, redacted)
                self.assertEqual(again_redactions, [])
                self.assertTrue(again_replay_exact)

    def test_redacts_assignments_via_credential_key_classifier(self):
        cases = (
            ("Authorization: Basic SENTINEL_BASIC_1", "[REDACTED:credential_key]", "credential_key"),
            ("Authorization: Token SENTINEL_TOKEN_2", "[REDACTED:credential_key]", "credential_key"),
            (
                'Authorization: Digest username="SENTINEL_DIGEST_USER_3", realm="fixture", '
                'nonce="SENTINEL_DIGEST_NONCE_4", uri="/path", '
                'response="SENTINEL_DIGEST_RESPONSE_5"',
                "[REDACTED:credential_key]",
                "credential_key",
            ),
            ("Authorization: CustomScheme SENTINEL_CUSTOM_6", "[REDACTED:credential_key]", "credential_key"),
            ("x-api-key: SENTINEL_X_API_KEY_7", "[REDACTED:credential_key]", "credential_key"),
            ('"x-api-key": "SENTINEL_JSON_X_API_KEY_8"', "[REDACTED:credential_key]", "credential_key"),
            ('"apiKey": "SENTINEL_JSON_API_KEY_9"', "[REDACTED:credential_key]", "credential_key"),
            ("accessToken=SENTINEL_ACCESS_TOKEN_10", "[REDACTED:credential_key]", "credential_key"),
            ("client_secret=SENTINEL_CLIENT_SECRET_11", "[REDACTED:credential_key]", "credential_key"),
            ("authorization=SENTINEL_SCHEMELESS_12", "[REDACTED:credential_key]", "credential_key"),
            ("Authorization: SENTINEL_SCHEMELESS_13", "[REDACTED:credential_key]", "credential_key"),
            ('password="SENTINEL QUOTED PASSWORD 14"', "[REDACTED:credential_key]", "credential_key"),
            ("Authorization: Bearer SENTINEL_BEARER_15", "[REDACTED:bearer_token]", "bearer_token"),
        )
        for original, expected, expected_type in cases:
            with self.subTest(original=original):
                wrapped = f"head\n{original}\ntail"
                redacted, redactions, replay_exact = redact_payload({"text": wrapped})

                self.assertEqual(redacted["text"], f"head\n{expected}\ntail")
                self.assertFalse(replay_exact)
                safe(redacted)
                self.assertEqual(len(redactions), 1)
                entry = redactions[0]
                self.assertEqual(set(entry), {"type", "path", "rules_version", "redacted_digest"})
                self.assertEqual(entry["type"], expected_type)
                self.assertEqual(entry["path"], "$.text")
                self.assertEqual(entry["rules_version"], "ara-trace-redaction-v2")
                self.assertEqual(entry["rules_version"], REDACTION_RULES_VERSION)
                self.assertEqual(entry["redacted_digest"], digest(redacted["text"]))
                self.assertNotIn("SENTINEL", canonical(redacted))
                self.assertNotIn("SENTINEL", canonical(redactions))

                again, again_redactions, again_replay_exact = redact_payload(redacted)
                self.assertEqual(again, redacted)
                self.assertEqual(again_redactions, [])
                self.assertTrue(again_replay_exact)

    def test_non_credential_assignments_are_preserved_exact(self):
        original = {
            "text": "max_tokens=4096 token_count=12 author=alice",
            "json_like": 'max_tokens=4096, token_count=12, author="alice smith"',
            "max_tokens": 2048,
            "token_count": 3,
            "author": "carol",
        }
        snapshot = copy.deepcopy(original)

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertTrue(replay_exact)
        self.assertEqual(redactions, [])
        self.assertEqual(redacted, snapshot)
        safe(redacted)

        again, again_redactions, again_replay_exact = redact_payload(redacted)
        self.assertEqual(again, snapshot)
        self.assertEqual(again_redactions, [])
        self.assertTrue(again_replay_exact)

    def test_mixed_assignments_preserve_non_credential_assignments(self):
        sentinel = "SENTINEL_MIXED_17"
        original = {
            "text": (
                f"max_tokens=4096 token_count=12 author=alice "
                f"Authorization: Basic {sentinel} accessToken={sentinel}"
            )
        }

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertEqual(
            redacted["text"],
            "max_tokens=4096 token_count=12 author=alice "
            "[REDACTED:credential_key] [REDACTED:credential_key]",
        )
        self.assertFalse(replay_exact)
        self.assertEqual(len(redactions), 1)
        self.assertEqual(redactions[0]["type"], "credential_key")
        self.assertEqual(redactions[0]["path"], "$.text")
        self.assertEqual(redactions[0]["rules_version"], REDACTION_RULES_VERSION)
        safe(redacted)
        self.assertNotIn(sentinel, canonical(redacted))
        self.assertNotIn(sentinel, canonical(redactions))

        again, again_redactions, again_replay_exact = redact_payload(redacted)
        self.assertEqual(again, redacted)
        self.assertEqual(again_redactions, [])
        self.assertTrue(again_replay_exact)

    def test_redacts_short_bearer_and_uppercase_sk(self):
        original = {"text": "short Bearer ab and SK-SENTINELKEY123456"}

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertFalse(replay_exact)
        self.assertNotIn("Bearer ab", redacted["text"])
        self.assertIn("[REDACTED:bearer_token]", redacted["text"])
        self.assertIn("[REDACTED:sk_key]", redacted["text"])
        self.assertEqual({entry["type"] for entry in redactions}, {"bearer_token", "sk_key"})
        self.assertNotIn("SENTINELKEY123456", canonical(redacted))
        self.assertNotIn("SENTINELKEY123456", canonical(redactions))
        safe(redacted)

        again, again_redactions, again_replay_exact = redact_payload(redacted)
        self.assertEqual(again, redacted)
        self.assertEqual(again_redactions, [])
        self.assertTrue(again_replay_exact)

    def test_redacts_url_embedded_credentials(self):
        original = {"url": "https://alice:SENTINEL_URL_PASS_3X@example.test/path?x=1"}
        snapshot = copy.deepcopy(original)

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertEqual(original, snapshot)
        self.assertFalse(replay_exact)
        self.assertEqual(
            redacted["url"],
            "https://[REDACTED:url_credentials]@example.test/path?x=1",
        )
        self.assertNotIn("SENTINEL_URL_PASS_3X", canonical(redacted))
        self.assertEqual(len(redactions), 1)
        self.assertEqual(redactions[0]["type"], "url_credentials")
        self.assertEqual(redactions[0]["path"], "$.url")
        self.assertEqual(redactions[0]["rules_version"], REDACTION_RULES_VERSION)
        self.assertNotIn("SENTINEL_URL_PASS_3X", canonical(redactions))
        safe(redacted)

        again, again_redactions, again_replay_exact = redact_payload(redacted)
        self.assertEqual(again, redacted)
        self.assertEqual(again_redactions, [])
        self.assertTrue(again_replay_exact)

    def test_no_hit_returns_deep_copy_and_replay_exact(self):
        original = {"count": 3, "note": "plain text", "max_tokens": 100, "nested": {"flag": True}}
        snapshot = copy.deepcopy(original)

        redacted, redactions, replay_exact = redact_payload(original)

        self.assertTrue(replay_exact)
        self.assertEqual(redactions, [])
        self.assertEqual(redacted, snapshot)
        redacted["nested"]["flag"] = False
        self.assertEqual(original, snapshot)

    def test_cyclic_input_raises_trace_scan_error(self):
        cyclic = {}
        cyclic["self"] = cyclic
        with self.assertRaises(TraceScanError):
            redact_payload(cyclic)


class TraceCaptureManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)

    def test_build_manifest_unknowns_and_redacted_visible_scope(self):
        manifest = build_run_manifest(
            run_id="run-build-1",
            provenance=None,
            manifest_digest=None,
            search=None,
            harness_limits=None,
            code_version="code-v1",
            provider_id=None,
            model_id=None,
            config_digest=None,
            repo_commit=None,
            tool_definitions=None,
            visible_scope={"scope": "public", "password": "SENTINEL_VISIBLE_PASSWORD"},
            budget_caps={"max_total_calls": 3},
        )

        self.assertEqual(manifest["kind"], "ara-trace-run-manifest")
        self.assertEqual(manifest["schema_version"], "ara-trace-manifest-v1")
        self.assertIs(manifest["training_eligible"], False)
        for field in (
            "provenance",
            "manifest_digest",
            "search",
            "search_digest",
            "harness_limits",
            "harness_limits_digest",
            "provider_id",
            "model_id",
            "config_digest",
            "repo_commit",
            "tool_definitions",
            "tool_definitions_digest",
        ):
            self.assertEqual(manifest[field], "UNKNOWN", field)
        self.assertNotIn("password", manifest["visible_scope"])
        self.assertEqual(
            manifest["visible_scope"]["password[REDACTED_KEY_NAME]"],
            "[REDACTED:credential_key]",
        )
        self.assertFalse(manifest["replay_exact"])
        self.assertTrue(manifest["redactions"])
        self.assertNotIn("SENTINEL_VISIBLE_PASSWORD", canonical(manifest))
        self.assertNotIn("SENTINEL_VISIBLE_PASSWORD", canonical(manifest["redactions"]))

    def test_build_manifest_digests_public_copies(self):
        manifest = build_run_manifest(
            run_id="run-build-2",
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": 1}),
            search={"query": "fixture", "api_key": "SENTINEL_SEARCH_KEY"},
            harness_limits={"max_total_calls": 4, "token_limit": 1200},
            code_version="code-v2",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-digest",
            repo_commit="commit-a",
            tool_definitions=[{"name": "tool-a", "headers": {"authorization": "Bearer SENTINEL_TOOL_BEARER"}}],
            visible_scope={"scope": "public"},
            budget_caps={"max_total_calls": 4},
        )

        self.assertNotIn("api_key", manifest["search"])
        self.assertEqual(
            manifest["search"]["api_key[REDACTED_KEY_NAME]"],
            "[REDACTED:credential_key]",
        )
        self.assertEqual(manifest["search_digest"], digest(manifest["search"]))
        self.assertEqual(manifest["harness_limits_digest"], digest(manifest["harness_limits"]))
        self.assertEqual(manifest["tool_definitions_digest"], digest(manifest["tool_definitions"]))
        self.assertEqual(manifest["model_id"], "model-a")
        self.assertEqual(manifest["provider_id"], "provider-a")
        self.assertEqual(manifest["repo_commit"], "commit-a")
        self.assertEqual(manifest["budget_caps"], {"max_total_calls": 4})
        self.assertFalse(manifest["replay_exact"])
        rendered = canonical(manifest)
        self.assertNotIn("SENTINEL_SEARCH_KEY", rendered)
        self.assertNotIn("SENTINEL_TOOL_BEARER", rendered)

    def test_build_manifest_is_store_safe_and_stored_digest_matches(self):
        manifest = build_run_manifest(
            run_id="run-store-safe-1",
            provenance={"source": "fixture", "password": "SENTINEL_PROVENANCE_PASSWORD"},
            manifest_digest=digest({"fixture": "store-safe"}),
            search={
                "query": "fixture",
                "api_key": "SENTINEL_SEARCH_API_KEY",
                "note": "Authorization: Bearer SENTINEL_SEARCH_AUTH",
            },
            harness_limits={"max_total_calls": 2, "access_token": "SENTINEL_LIMITS_TOKEN"},
            code_version="code-safe-1",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-safe",
            repo_commit="commit-safe",
            tool_definitions=[{"name": "tool-a", "headers": {"authorization": "Bearer SENTINEL_TOOL_AUTH"}}],
            visible_scope={
                "scope": "public",
                "password": "SENTINEL_VISIBLE_PASSWORD",
                "private_key": "SENTINEL_VISIBLE_PRIVATE_KEY",
            },
            budget_caps={"max_total_calls": 2},
        )

        safe(manifest)
        self.assertNotIn("api_key", manifest["search"])
        self.assertEqual(
            manifest["search"]["api_key[REDACTED_KEY_NAME]"],
            "[REDACTED:credential_key]",
        )
        self.assertEqual(
            manifest["search"]["note"],
            "[REDACTED:bearer_token]",
        )
        for forbidden in ("password", "private_key"):
            self.assertNotIn(forbidden, manifest["visible_scope"])
            self.assertEqual(
                manifest["visible_scope"][forbidden + "[REDACTED_KEY_NAME]"],
                "[REDACTED:credential_key]",
            )
        self.assertNotIn("access_token", manifest["harness_limits"])
        self.assertNotIn("authorization", manifest["tool_definitions"][0]["headers"])
        for field in ("search", "harness_limits", "tool_definitions"):
            self.assertEqual(manifest[f"{field}_digest"], digest(manifest[field]))

        record_id = record_run_manifest(self.store, manifest)
        stored = self.store.get("raw", record_id)
        self.assertEqual(stored, manifest)
        for field in ("search", "harness_limits", "tool_definitions"):
            self.assertEqual(digest(stored[field]), stored[f"{field}_digest"])
        surface = _store_surface(self.store)
        for sentinel in (
            "SENTINEL_PROVENANCE_PASSWORD",
            "SENTINEL_SEARCH_API_KEY",
            "SENTINEL_SEARCH_AUTH",
            "SENTINEL_LIMITS_TOKEN",
            "SENTINEL_TOOL_AUTH",
            "SENTINEL_VISIBLE_PASSWORD",
            "SENTINEL_VISIBLE_PRIVATE_KEY",
        ):
            self.assertNotIn(sentinel, surface)
        self.assertEqual(record_run_manifest(self.store, manifest), record_id)
        self.assertEqual(len(self.store.records("raw")), 1)

    def test_record_manifest_idempotent_and_conflict(self):
        manifest = build_run_manifest(
            run_id="run-idem-1",
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": 2}),
            search={"query": "fixture"},
            harness_limits={"max_total_calls": 2},
            code_version="code-v3",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-digest-a",
            repo_commit="commit-a",
            tool_definitions=[{"name": "tool-a"}],
            visible_scope={"scope": "public"},
            budget_caps={"max_total_calls": 2},
        )

        first_id = record_run_manifest(self.store, manifest)
        second_id = record_run_manifest(self.store, manifest)

        self.assertEqual(first_id, "ara-trace-manifest:" + digest("run-idem-1"))
        self.assertEqual(first_id, second_id)
        self.assertEqual(len(self.store.records("raw")), 1)
        self.assertEqual(self.store.get("raw", first_id), manifest)

        conflicting = dict(manifest, code_version="code-v4")
        with self.assertRaises(ValueError):
            record_run_manifest(self.store, conflicting)
        self.assertEqual(len(self.store.records("raw")), 1)
        self.assertEqual(self.store.get("raw", first_id), manifest)

    def test_record_manifest_persists_redacted_forbidden_key_names(self):
        manifest = build_run_manifest(
            run_id="run-forbidden-key",
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": 3}),
            search={"query": "fixture"},
            harness_limits={"max_total_calls": 1},
            code_version="code-v6",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-digest-c",
            repo_commit="commit-c",
            tool_definitions=[{"name": "tool-a"}],
            visible_scope={"password": "SENTINEL_RECORD_PASSWORD"},
            budget_caps={"max_total_calls": 1},
        )

        record_id = record_run_manifest(self.store, manifest)
        stored = self.store.get("raw", record_id)
        rendered = canonical(stored)

        self.assertNotIn("SENTINEL_RECORD_PASSWORD", rendered)
        self.assertIn("[REDACTED:credential_key]", rendered)
        self.assertEqual(record_run_manifest(self.store, manifest), record_id)
        self.assertEqual(len(self.store.records("raw")), 1)
        with self.assertRaises(ValueError):
            record_run_manifest(self.store, dict(manifest, code_version="code-v7"))
        self.assertEqual(len(self.store.records("raw")), 1)

    def test_record_manifest_with_authorization_bearer_is_store_safe(self):
        manifest = build_run_manifest(
            run_id="run-auth-manifest-1",
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": "authorization-manifest"}),
            search={"query": "fixture", "note": "Authorization: Bearer SENTINEL_MANIFEST_AUTHORIZATION"},
            harness_limits={"max_total_calls": 1},
            code_version="code-auth-1",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-auth",
            repo_commit="commit-auth",
            tool_definitions=[{"name": "tool-a"}],
            visible_scope={"scope": "public"},
            budget_caps={"max_total_calls": 1},
        )

        self.assertEqual(manifest["search"]["note"], "[REDACTED:bearer_token]")
        self.assertEqual(manifest["search_digest"], digest(manifest["search"]))

        record_id = record_run_manifest(self.store, manifest)
        stored = self.store.get("raw", record_id)
        self.assertEqual(stored, manifest)
        self.assertEqual(digest(stored["search"]), stored["search_digest"])
        self.assertNotIn("SENTINEL_MANIFEST_AUTHORIZATION", _store_surface(self.store))
        self.assertEqual(record_run_manifest(self.store, manifest), record_id)
        with self.assertRaises(ValueError):
            record_run_manifest(self.store, dict(manifest, code_version="code-auth-2"))
        self.assertEqual(len(self.store.records("raw")), 1)

    def test_record_manifest_redacts_authorization_basic_and_token(self):
        basic_sentinel = "SENTINEL_MANIFEST_BASIC_7K"
        token_sentinel = "SENTINEL_MANIFEST_TOKEN_8M"
        manifest = build_run_manifest(
            run_id="run-auth-schemes-1",
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": "authorization-schemes"}),
            search={
                "query": "fixture",
                "note": f"Authorization: Basic {basic_sentinel}",
            },
            harness_limits={"max_total_calls": 1},
            code_version="code-auth-schemes-1",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-auth-schemes",
            repo_commit="commit-auth-schemes",
            tool_definitions=[{"name": "tool-a"}],
            visible_scope={
                "scope": "public",
                "note": f"Authorization: Token {token_sentinel}",
            },
            budget_caps={"max_total_calls": 1},
        )

        self.assertIs(manifest["training_eligible"], False)
        self.assertEqual(manifest["search"]["note"], "[REDACTED:credential_key]")
        self.assertEqual(manifest["visible_scope"]["note"], "[REDACTED:credential_key]")
        self.assertFalse(manifest["replay_exact"])
        self.assertEqual(manifest["search_digest"], digest(manifest["search"]))
        self.assertTrue(
            all(entry["rules_version"] == REDACTION_RULES_VERSION for entry in manifest["redactions"])
        )
        self.assertNotIn(basic_sentinel, canonical(manifest))
        self.assertNotIn(token_sentinel, canonical(manifest))

        record_id = record_run_manifest(self.store, manifest)
        stored = self.store.get("raw", record_id)
        self.assertEqual(stored, manifest)
        self.assertEqual(digest(stored["search"]), stored["search_digest"])
        surface = _store_byte_surface(self.store)
        self.assertNotIn(basic_sentinel.encode(), surface)
        self.assertNotIn(token_sentinel.encode(), surface)
        self.assertEqual(record_run_manifest(self.store, manifest), record_id)
        self.assertEqual(len(self.store.records("raw")), 1)


class TraceCaptureCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.index_path = Path(self.tmp.name) / "index.sqlite"

    def _manifest(self, run_id):
        return build_run_manifest(
            run_id=run_id,
            provenance={"source": "fixture"},
            manifest_digest=digest({"fixture": run_id}),
            search={"query": "fixture"},
            harness_limits={"max_total_calls": 1},
            code_version="code-v5",
            provider_id="provider-a",
            model_id="model-a",
            config_digest="config-digest-b",
            repo_commit="commit-b",
            tool_definitions=[{"name": "tool-a"}],
            visible_scope={"scope": "public"},
            budget_caps={"max_total_calls": 1},
        )

    def test_verify_empty_store_reports_gaps(self):
        before = self.index_path.read_bytes()

        result = verify_trace_completeness(self.store, run_id="run-empty")

        after = self.index_path.read_bytes()
        self.assertEqual(before, after)
        self.assertEqual(result["run_id"], "run-empty")
        self.assertFalse(result["manifest_present"])
        self.assertIs(result["training_eligible"], False)
        self.assertTrue(result["gaps"])
        self.assertIn("missing:ara-trace-manifest", result["gaps"])
        self.assertIn("missing:teacher-batch-input", result["gaps"])
        self.assertTrue(all(value == 0 for value in result["counts"].values()))

    def test_verify_complete_store_no_gaps_and_read_only(self):
        run_id = "run-complete"
        record_run_manifest(self.store, self._manifest(run_id))
        self.store.append("raw", f"{run_id}:batch-input", {"kind": "teacher-batch-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:input", {"kind": "teacher-visible-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:proposal", {"kind": "teacher-proposal", "run_id": run_id})
        self.store.append("raw", f"{run_id}:tool-observation", {"kind": "teacher-tool-observation", "run_id": run_id})
        self.store.append("raw", f"{run_id}:settlement", {"kind": "teacher-model-settlement", "run_id": run_id})
        self.store.append("raw", "other-run:input", {"kind": "teacher-visible-input", "run_id": "other-run"})

        before = self.index_path.read_bytes()
        result = verify_trace_completeness(self.store, run_id=run_id)
        second = verify_trace_completeness(self.store, run_id=run_id)
        after = self.index_path.read_bytes()

        self.assertEqual(before, after)
        self.assertEqual(result, second)
        self.assertTrue(result["manifest_present"])
        self.assertEqual(result["gaps"], [])
        self.assertIs(result["training_eligible"], False)
        self.assertEqual(result["counts"]["ara-trace-manifest"], 1)
        self.assertEqual(result["counts"]["teacher-batch-input"], 1)
        self.assertEqual(result["counts"]["teacher-visible-input"], 1)
        self.assertEqual(result["counts"]["teacher-proposal"], 1)
        self.assertEqual(result["counts"]["teacher-tool-observation"], 1)
        self.assertEqual(result["counts"]["teacher-model-settlement"], 1)
        self.assertEqual(result["counts"]["teacher-model-error"], 0)

    def test_verify_counts_error_records_when_present(self):
        run_id = "run-with-error"
        record_run_manifest(self.store, self._manifest(run_id))
        self.store.append("raw", f"{run_id}:batch-input", {"kind": "teacher-batch-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:input", {"kind": "teacher-visible-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:proposal", {"kind": "teacher-proposal", "run_id": run_id})
        self.store.append("raw", f"{run_id}:tool-observation", {"kind": "teacher-tool-observation", "run_id": run_id})
        self.store.append("raw", f"{run_id}:settlement", {"kind": "teacher-model-settlement", "run_id": run_id})
        self.store.append("raw", f"{run_id}:error", {"kind": "teacher-model-error", "run_id": run_id})

        result = verify_trace_completeness(self.store, run_id=run_id)

        self.assertEqual(result["counts"]["teacher-model-error"], 1)
        self.assertEqual(result["gaps"], [])
        self.assertIs(result["training_eligible"], False)

    def test_verify_other_run_traces_are_not_counted(self):
        run_a = "run-with-traces-a"
        run_b = "run-manifest-only-b"
        record_run_manifest(self.store, self._manifest(run_a))
        record_run_manifest(self.store, self._manifest(run_b))
        for suffix, kind in (
            ("batch-input", "teacher-batch-input"),
            ("input", "teacher-visible-input"),
            ("proposal", "teacher-proposal"),
            ("tool-observation", "teacher-tool-observation"),
            ("settlement", "teacher-model-settlement"),
        ):
            self.store.append("raw", f"{run_a}:{suffix}", {"kind": kind, "run_id": run_a})

        result = verify_trace_completeness(self.store, run_id=run_b)

        self.assertEqual(result["counts"]["ara-trace-manifest"], 1)
        for required in (
            "teacher-batch-input",
            "teacher-visible-input",
            "teacher-proposal",
            "teacher-tool-observation",
            "teacher-model-settlement",
        ):
            self.assertEqual(result["counts"][required], 0, required)
            self.assertIn(f"missing:{required}", result["gaps"])
        self.assertTrue(result["gaps"])

    def test_verify_wire_input_and_bare_input_tail_are_not_visible_input(self):
        run_id = "run-wire-only"
        record_run_manifest(self.store, self._manifest(run_id))
        self.store.append("raw", f"{run_id}:input", {"kind": "teacher-wire-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:visible-input", {"kind": "teacher-wire-input", "run_id": run_id})
        self.store.append("raw", f"{run_id}:other:input", {"run_id": run_id})

        result = verify_trace_completeness(self.store, run_id=run_id)

        self.assertEqual(result["counts"]["teacher-visible-input"], 0)
        self.assertIn("missing:teacher-visible-input", result["gaps"])
        self.assertTrue(result["gaps"])

    def test_verify_unattributable_records_do_not_complete_run(self):
        run_id = "run-unattributable-only"
        record_run_manifest(self.store, self._manifest(run_id))
        for suffix, kind in (
            ("batch-input", "teacher-batch-input"),
            ("input", "teacher-visible-input"),
            ("proposal", "teacher-proposal"),
            ("tool-observation", "teacher-tool-observation"),
            ("settlement", "teacher-model-settlement"),
        ):
            self.store.append("raw", f"unattributed:{suffix}", {"kind": kind})

        result = verify_trace_completeness(self.store, run_id=run_id)

        self.assertEqual(result["counts"]["ara-trace-manifest"], 1)
        for required in (
            "teacher-batch-input",
            "teacher-visible-input",
            "teacher-proposal",
            "teacher-tool-observation",
            "teacher-model-settlement",
        ):
            self.assertEqual(result["counts"][required], 0, required)
            self.assertIn(f"missing:{required}", result["gaps"])
            self.assertIn(f"unattributable:{required}:1", result["gaps"])

    def test_verify_reports_unattributable_extras_without_inflating_counts(self):
        run_id = "run-complete-with-unattributable"
        record_run_manifest(self.store, self._manifest(run_id))
        for suffix, kind in (
            ("batch-input", "teacher-batch-input"),
            ("input", "teacher-visible-input"),
            ("proposal", "teacher-proposal"),
            ("tool-observation", "teacher-tool-observation"),
            ("settlement", "teacher-model-settlement"),
        ):
            self.store.append("raw", f"{run_id}:{suffix}", {"kind": kind, "run_id": run_id})
        self.store.append("raw", "unattributed:extra-input", {"kind": "teacher-visible-input"})

        result = verify_trace_completeness(self.store, run_id=run_id)

        self.assertEqual(result["counts"]["teacher-visible-input"], 1)
        self.assertEqual(result["gaps"], ["unattributable:teacher-visible-input:1"])


class TraceCaptureClientReasoningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.config = dict(
            network_enabled=True,
            fixture_transport=True,
            max_retries=0,
            max_total_calls=1,
            max_paid_budget=0,
            versions={},
            routing={"route": "a"},
            providers={
                "a": {
                    "base_url": "https://fixture.invalid/v1",
                    "model": "fixture",
                    "response_mode": "json",
                }
            },
        )

    def _call(self, message, sample_id):
        response = {
            "model": "mock-endpoint",
            "usage": {"total_tokens": 12, "prompt_tokens": 5, "completion_tokens": 7},
            "choices": [{"finish_reason": "stop", "message": message}],
        }
        client = Client(
            self.config,
            self.store,
            transport=httpx.MockTransport(lambda request: httpx.Response(200, json=response)),
            sleep=lambda _: None,
        )
        visible, action = _fixture_visible_and_action()
        result = client.request("route", "reasoning_action", visible, sample_id=sample_id)
        return result, action

    def _public_records(self):
        return [
            record
            for record in self.store.records("raw")
            if isinstance(record, dict) and "content" in record and "model" in record
        ]

    def _store_surface(self):
        chunks = [canonical(self.store.records("raw"))]
        connection = self.store.connect()
        try:
            rows = connection.execute("SELECT id, payload FROM records WHERE channel = ?", ("raw",)).fetchall()
        finally:
            connection.close()
        for record_id, payload in rows:
            chunks.append(str(record_id))
            chunks.append(str(payload))
        return "\n".join(chunks)

    def test_client_reasoning_content_redacted_and_saved(self):
        visible, action = _fixture_visible_and_action()
        reasoning = (
            "Plan: use Bearer SENTINEL_BEARER_VALUE_7Q, "
            "key sk-SENTINELKEY123456, and "
            "https://alice:SENTINEL_URL_PASS_9Z@example.invalid/path"
        )
        result, expected_action = self._call(
            {
                "content": canonical(action),
                "reasoning_content": reasoning,
            },
            "trace-reasoning-1",
        )

        self.assertEqual(result["data"], expected_action)
        self.assertNotIn("reasoning", result)
        public_records = self._public_records()
        self.assertEqual(len(public_records), 1)
        public = public_records[0]
        self.assertEqual(public["content"], canonical(action))
        self.assertEqual(public["model"], "mock-endpoint")
        self.assertEqual(public["finish_reason"], "stop")
        self.assertEqual(public["usage"], {"total_tokens": 12, "prompt_tokens": 5, "completion_tokens": 7})
        self.assertIn("[REDACTED:bearer_token]", public["reasoning"])
        self.assertIn("[REDACTED:sk_key]", public["reasoning"])
        self.assertIn("[REDACTED:url_credentials]", public["reasoning"])
        self.assertFalse(public["replay_exact"])
        self.assertTrue(public["reasoning_redactions"])
        self.assertTrue(all(entry["path"] == "$.reasoning" for entry in public["reasoning_redactions"]))
        surface = self._store_surface()
        for sentinel in ("SENTINEL_BEARER_VALUE_7Q", "sk-SENTINELKEY123456", "SENTINEL_URL_PASS_9Z"):
            self.assertNotIn(sentinel, surface)

    def test_client_reasoning_alias_saved_exact(self):
        _visible, action = _fixture_visible_and_action()
        result, expected_action = self._call(
            {
                "content": canonical(action),
                "reasoning": "explicit reasoning without credentials",
            },
            "trace-reasoning-2",
        )

        self.assertEqual(result["data"], expected_action)
        public = self._public_records()[0]
        self.assertEqual(public["reasoning"], "explicit reasoning without credentials")
        self.assertEqual(public["reasoning_redactions"], [])
        self.assertTrue(public["replay_exact"])

    def test_client_reasoning_scan_failure_marks_safe_flag(self):
        _visible, action = _fixture_visible_and_action()
        with patch(
            "data_factory.common.client.redact_payload",
            side_effect=TraceScanError("forced scan failure"),
        ):
            result, expected_action = self._call(
                {
                    "content": canonical(action),
                    "reasoning_content": "SENTINEL_SCAN_FAILURE_REASONING",
                },
                "trace-reasoning-3",
            )

        self.assertEqual(result["data"], expected_action)
        public = self._public_records()[0]
        self.assertIs(public["reasoning_scan_failed"], True)
        self.assertNotIn("reasoning", public)
        self.assertNotIn("reasoning_redactions", public)
        self.assertNotIn("replay_exact", public)
        self.assertNotIn("SENTINEL_SCAN_FAILURE_REASONING", self._store_surface())

    def test_client_reasoning_authorization_bearer_redacted_and_saved(self):
        _visible, action = _fixture_visible_and_action()
        sentinel = "SENTINEL_REASONING_AUTHORIZATION_8Q"
        result, expected_action = self._call(
            {
                "content": canonical(action),
                "reasoning_content": f"Authorization: Bearer {sentinel}",
            },
            "trace-reasoning-authorization",
        )

        self.assertEqual(result["data"], expected_action)
        self.assertEqual(result["model"], "mock-endpoint")
        self.assertIs(result["replay"], False)
        self.assertNotIn("reasoning", result)
        public = self._public_records()[0]
        self.assertEqual(public["content"], canonical(action))
        self.assertEqual(public["reasoning"], "[REDACTED:bearer_token]")
        self.assertFalse(public["replay_exact"])
        self.assertTrue(public["reasoning_redactions"])
        self.assertNotIn(sentinel, _store_surface(self.store))

    def test_client_reasoning_authorization_basic_redacted_and_store_bytes_clean(self):
        _visible, action = _fixture_visible_and_action()
        sentinel = "SENTINEL_REASONING_BASIC_9X"
        result, expected_action = self._call(
            {
                "content": canonical(action),
                "reasoning_content": f"Authorization: Basic {sentinel}",
            },
            "trace-reasoning-authorization-basic",
        )

        self.assertEqual(result["data"], expected_action)
        self.assertEqual(result["model"], "mock-endpoint")
        self.assertEqual(
            result["usage"],
            {"total_tokens": 12, "prompt_tokens": 5, "completion_tokens": 7},
        )
        self.assertIs(result["replay"], False)
        self.assertNotIn("reasoning", result)
        public = self._public_records()[0]
        self.assertEqual(public["content"], canonical(action))
        self.assertEqual(public["reasoning"], "[REDACTED:credential_key]")
        self.assertFalse(public["replay_exact"])
        self.assertTrue(public["reasoning_redactions"])
        self.assertTrue(
            all(entry["path"] == "$.reasoning" for entry in public["reasoning_redactions"])
        )
        self.assertTrue(
            all(
                entry["rules_version"] == REDACTION_RULES_VERSION
                for entry in public["reasoning_redactions"]
            )
        )
        self.assertNotIn(sentinel.encode(), _store_byte_surface(self.store))

    def test_client_reasoning_append_value_error_falls_back_to_safe_flag(self):
        _visible, action = _fixture_visible_and_action()
        sentinel = "SENTINEL_FALLBACK_REASONING_6M"
        unsafe_redacted = {"reasoning": f"Authorization: Bearer {sentinel}"}
        with patch(
            "data_factory.common.client.redact_payload",
            return_value=(unsafe_redacted, [], False),
        ):
            result, expected_action = self._call(
                {
                    "content": canonical(action),
                    "reasoning_content": "explicit reasoning requiring fallback",
                },
                "trace-reasoning-fallback",
            )

        self.assertEqual(result["data"], expected_action)
        self.assertNotIn("reasoning", result)
        public = self._public_records()[0]
        self.assertEqual(public["content"], canonical(action))
        self.assertIs(public["reasoning_scan_failed"], True)
        self.assertNotIn("reasoning", public)
        self.assertNotIn("reasoning_redactions", public)
        self.assertNotIn("replay_exact", public)
        self.assertNotIn(sentinel, _store_surface(self.store))


if __name__ == "__main__":
    unittest.main()
