import copy
import unittest

from behavior_proto.primitive import CATALOG
from data_factory.retriever import BM25Retriever, make_retriever, retrieve
from data_factory.retrieval_v012 import build_retrieval_query


D1_QUERY = ("Compute an order total by summing exact integer amounts and clamp "
            "a negative total to zero.")


class BM25RetrievalTests(unittest.TestCase):
    def test_core_query_ignores_feedback_symbols_and_generic_words(self):
        query, meta = build_retrieval_query(
            policy='core_v1', task={'description': 'Implement function to sum integers',
                                    'feedback': 'clamp', 'symbols': ['unrelated_symbol']},
            explicit_query='clamp', environment={'failure': 'count'},
            l1={'verified': False, 'contract': {'ensures': ['database lookup']}})
        self.assertIn('sum', query)
        for word in ('implement', 'function', 'clamp', 'unrelated', 'database', 'count'):
            self.assertNotIn(word, query)
        self.assertEqual(meta['policy'], 'core_v1')
        self.assertEqual(build_retrieval_query(task='sum')[0], 'sum')

    def test_core_query_keeps_bilingual_phrases_without_accidental_bigrams(self):
        query, meta = build_retrieval_query(
            policy='core_v1', task='对整数列表求和，其他描述文字只用于说明边界')
        self.assertIn('求和', meta['core_terms'])
        self.assertIn('列表', meta['core_terms'])
        self.assertNotIn('数列', meta['core_terms'])
        self.assertNotIn('述文', meta['core_terms'])
        self.assertEqual(query, ' '.join(meta['core_terms']))

    def test_d1_style_description_retrieves_sum_and_clamp(self):
        candidates = retrieve(D1_QUERY, limit=5)
        top_ids = [row["id"] for row in candidates[:2]]

        self.assertEqual(set(top_ids), {"list.int_sum", "int.clamp_nonnegative"})
        self.assertEqual(candidates, sorted(candidates, key=lambda row: (-row["score"], row["id"])))
        for field in ("id", "revision", "description", "inputs", "output", "tags", "errors",
                      "effects", "contracts", "obligations", "expandable", "provenance"):
            self.assertIn(field, candidates[0])
        self.assertIsInstance(candidates[0]["score"], float)
        self.assertTrue(candidates[0]["matched_terms"])
        self.assertEqual(candidates[0]["retriever"], "bm25")

    def test_count_query_ranks_count_above_sum(self):
        ids = [row["id"] for row in retrieve("Count items in a list", limit=5)]

        self.assertLess(ids.index("list.int_count"), ids.index("list.int_sum"))

    def test_equal_scores_break_ties_by_catalog_id(self):
        entry = {"id": "primitive.same", "description": "Alpha capability", "tags": [],
                 "inputs": [], "output": {}, "errors": [], "effects": [], "contracts": {},
                 "obligations": []}
        catalog = {"primitive.z": dict(entry, id="primitive.z"),
                   "primitive.a": dict(entry, id="primitive.a")}
        candidates = BM25Retriever(catalog).retrieve("alpha capability")

        self.assertEqual([row["id"] for row in candidates], ["primitive.a", "primitive.z"])
        self.assertEqual(candidates[0]["score"], candidates[1]["score"])

    def test_unknown_query_returns_no_candidates(self):
        self.assertEqual(retrieve("zzzz nonexistent capability"), [])

    def test_catalog_injection_is_read_only(self):
        catalog = copy.deepcopy(CATALOG)
        before = copy.deepcopy(catalog)
        candidate = BM25Retriever(catalog).retrieve("clamp", limit=1)[0]
        candidate["description"] = "mutated result"

        self.assertEqual(catalog, before)
        self.assertNotEqual(candidate["description"], catalog[candidate["id"]]["description"])

    def test_limits_and_reserved_vector_interface(self):
        retriever = make_retriever("bm25")
        self.assertEqual(retriever.name, "bm25")
        self.assertEqual(len(retriever.retrieve("integer", limit=1)), 1)
        with self.assertRaises(ValueError):
            retriever.retrieve("integer", limit=0)
        with self.assertRaises(ValueError):
            retriever.retrieve("integer", limit=True)
        with self.assertRaises(TypeError):
            retriever.retrieve(None)
        with self.assertRaises(NotImplementedError):
            make_retriever("vector")
        with self.assertRaises(ValueError):
            make_retriever("unknown")


if __name__ == "__main__":
    unittest.main()
