"""Offline P0-02a registry and binding contract tests."""

from dataclasses import FrozenInstanceError, replace
import unittest

from data_factory.common.schema import digest
from data_factory.profile_registry import (ProfileDescription, ProfileRegistryError,
                                           Registry, assert_same_batch)


def profile(language="Python", profile_id="python-3.12", revision=3):
    return ProfileDescription(profile_id, revision, language, "3.12.16", "a" * 64,
                              "PythonAdapter", ("types", "scope"))


def snapshot():
    return {
        "repo": "repo:fixture", "commit": "c" * 40,
        "blobs": {"pkg/a.py": "b" * 64, "web/a.ts": "e" * 64},
        "build_targets": {
            "pkg-test": {
                "paths": ["pkg/a.py"], "profile_id": "python-3.12", "revision": 3,
                "language": "Python", "language_version": "3.12.16",
                "toolchain_version": "CPython 3.12.16", "dependency_digest": "d" * 64,
                "build_digest": "1" * 64, "rules_digest": "a" * 64,
                "scope_ref": "scope:pkg-test", "build_ref": "manifest:pkg-test",
                "evidence_refs": ["manifest:pkg-test", "lock:pkg-test"],
            },
        },
    }


class ProfileRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        self.registry.register(profile())

    def assert_code(self, code, fn):
        with self.assertRaises(ProfileRegistryError) as caught:
            fn()
        self.assertEqual(caught.exception.code, code)
        self.assertIsInstance(caught.exception.message, str)
        self.assertIsInstance(caught.exception.details, dict)
        return caught.exception.details

    def test_selection_binding_digest_and_detached_export(self):
        source = snapshot()
        selected = self.registry.select(source, "pkg/a.py", "pkg-test", "Python")
        self.assertEqual(selected, self.registry.select(snapshot(), "pkg/a.py", "pkg-test", "Python"))
        self.assertEqual(selected.selection_digest, digest({
            key: value for key, value in vars(selected).items() if key != "selection_digest"}))
        self.assertRegex(selected.profile_ref, r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
        self.assertEqual(selected.language_version, "3.12.16")
        self.assertEqual(selected.toolchain_version, "CPython 3.12.16")
        self.assertFalse(selected.to_dict()["training_eligible"])
        with self.assertRaises(FrozenInstanceError):
            selected.repo = "changed"
        exported = selected.to_dict()
        exported["capabilities"].append("mutated")
        exported["evidence_refs"].append("mutated")
        source["build_targets"]["pkg-test"]["evidence_refs"].append("mutated")
        self.assertEqual(selected.capabilities, ("types", "scope"))
        self.assertEqual(selected.evidence_refs, ("manifest:pkg-test", "lock:pkg-test"))

    def test_every_binding_change_changes_digest(self):
        base = self.registry.select(snapshot(), "pkg/a.py", "pkg-test")
        fields = [key for key in vars(base) if key != "selection_digest"]
        for field in fields:
            old = getattr(base, field)
            changed = old + ("other",) if isinstance(old, tuple) else (
                old + 1 if isinstance(old, int) else old + "x")
            payload = {key: getattr(base, key) for key in fields}
            payload[field] = changed
            with self.subTest(field=field):
                self.assertNotEqual(digest(payload), base.selection_digest)
        second = snapshot()
        second["build_targets"]["pkg-test"]["toolchain_version"] = "CPython 3.12.17"
        self.assertNotEqual(self.registry.select(second, "pkg/a.py", "pkg-test").selection_digest,
                            base.selection_digest)

    def test_explicit_registration_and_invalid_descriptors(self):
        self.assert_code("INVALID_PROFILE", lambda: self.registry.register({"profile_id": "fake"}))
        self.assert_code("MISSING_FIELD", lambda: self.registry.register(replace(profile(), rules_digest="")))
        self.assert_code("INVALID_RULES_DIGEST", lambda: self.registry.register(
            replace(profile(), rules_digest="bad")))
        self.assert_code("INVALID_REVISION", lambda: self.registry.register(
            replace(profile(), revision=0)))
        self.assert_code("INVALID_REVISION", lambda: self.registry.register(
            replace(profile(), revision=True)))
        self.assert_code("INVALID_PROFILE", lambda: self.registry.register(
            replace(profile(), adapter="pkg.module:load")))
        self.assert_code("DUPLICATE_PROFILE", lambda: self.registry.register(profile()))

    def test_no_default_and_missing_fields(self):
        source = snapshot()
        source["build_targets"]["pkg-test"]["profile_id"] = "fake-python"
        self.assert_code("UNREGISTERED_PROFILE", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))
        source = snapshot()
        del source["build_targets"]["pkg-test"]["profile_id"]
        details = self.assert_code("MISSING_FIELD", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))
        self.assertIn("profile_id", details["missing"])
        source = snapshot()
        del source["build_targets"]["pkg-test"]["dependency_digest"]
        details = self.assert_code("MISSING_FIELD", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))
        self.assertIn("dependency_digest", details["missing"])
        source = snapshot()
        source["build_targets"]["pkg-test"]["evidence_refs"] = []
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))

    def test_conflict_and_profile_mismatch_include_evidence(self):
        source = snapshot()
        details = self.assert_code("LANGUAGE_CONFLICT", lambda: self.registry.select(
            source, "pkg/a.py", "pkg-test", "Rust"))
        self.assertEqual(details["requested_language"], "Rust")
        self.assertEqual(details["repository_language"], "Python")
        self.assertIn("manifest:pkg-test", details["evidence_refs"])
        source["build_targets"]["pkg-test"]["rules_digest"] = "f" * 64
        details = self.assert_code("PROFILE_MISMATCH", lambda: self.registry.select(
            source, "pkg/a.py", "pkg-test"))
        self.assertEqual(details["field"], "rules_digest")

    def test_build_membership_multilanguage_and_ambiguous_target(self):
        source = snapshot()
        self.assert_code("EVIDENCE_INSUFFICIENT", lambda: self.registry.select(
            source, "web/a.ts", "pkg-test"))
        self.assert_code("MISSING_FIELD", lambda: self.registry.select(
            source, "pkg/a.py", None))
        second = dict(source["build_targets"]["pkg-test"])
        second.update(build_digest="2" * 64, build_ref="manifest:other",
                      scope_ref="scope:other", evidence_refs=["manifest:other"])
        source["build_targets"]["other"] = second
        self.assert_code("AMBIGUOUS_TARGET", lambda: self.registry.select(source, "pkg/a.py", None))
        first_selection = self.registry.select(source, "pkg/a.py", "pkg-test")
        other_selection = self.registry.select(source, "pkg/a.py", "other")
        self.assertNotEqual(first_selection.selection_digest, other_selection.selection_digest)
        self.assert_code("BATCH_MISMATCH", lambda: assert_same_batch([first_selection, other_selection]))
        ts = replace(profile(), profile_id="typescript-5", language="TypeScript",
                     language_version="5.8", adapter="TypeScriptAdapter", rules_digest="9" * 64)
        self.registry.register(ts)
        target = dict(second)
        target.update(paths=["web/a.ts"], profile_id=ts.profile_id, revision=ts.revision,
                      language=ts.language, language_version=ts.language_version,
                      rules_digest=ts.rules_digest)
        source["build_targets"]["web-test"] = target
        self.assertEqual(self.registry.select(source, "web/a.ts", "web-test").language, "TypeScript")

    def test_executable_config_rejected_without_execution(self):
        source = snapshot()
        source["build_targets"]["pkg-test"]["plugin_path"] = "evil.module"
        self.assert_code("EXECUTABLE_CONFIG", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))
        source = snapshot()
        source["callable"] = lambda: self.fail("called repository code")
        self.assert_code("EXECUTABLE_CONFIG", lambda: self.registry.select(source, "pkg/a.py", "pkg-test"))

    def test_batch_consistency(self):
        selected = self.registry.select(snapshot(), "pkg/a.py", "pkg-test")
        self.assertIsNone(assert_same_batch([selected, selected]))
        for field, value in (("profile_id", "other"), ("revision", 4),
                             ("rules_digest", "f" * 64), ("build_digest", "2" * 64)):
            with self.subTest(field=field):
                different = replace(selected, **{field: value})
                details = self.assert_code("BATCH_MISMATCH", lambda: assert_same_batch(
                    [selected, different]))
                self.assertIn(field, details["mismatches"][0]["changed"])
        self.assert_code("INVALID_BATCH", lambda: assert_same_batch([]))


if __name__ == "__main__":
    unittest.main()
