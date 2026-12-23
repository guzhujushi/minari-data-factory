"""Independent Python 3.12 offline contract checks for an explicit candidate path."""
import importlib.util
from pathlib import Path
import sys
import unittest


def load(path):
    candidate = Path(path).resolve(strict=True)
    spec = importlib.util.spec_from_file_location('candidate', candidate)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if len(sys.argv) != 2:
    raise SystemExit('usage: accept_py.py PATH_TO_CANDIDATE')
candidate = load(sys.argv.pop())


def exact_i32(value):
    if type(value) is not int or not -(2**31) <= value < 2**31:
        raise ValueError('outside I32')
    return value


class Counting:
    def __init__(self, values, stop_after_hit=False):
        self.values = iter(values)
        self.pulls = 0
        self.stop_after_hit = stop_after_hit
        self.seen_positive = False

    def __iter__(self):
        return self

    def __next__(self):
        if self.stop_after_hit and self.seen_positive:
            raise RuntimeError('extra pull')
        self.pulls += 1
        value = next(self.values)
        self.seen_positive |= value > 0
        return value


class Acceptance(unittest.TestCase):
    def test_1_add(self):
        for a, b, expected in ((0, 0, 0), (2**31 - 1, 0, 2**31 - 1)):
            with self.subTest(a=a, b=b):
                self.assertEqual(candidate.add(exact_i32(a), exact_i32(b)), expected)
        for a, b in ((2**31 - 1, 1), (-(2**31), -1)):
            with self.subTest(a=a, b=b):
                with self.assertRaises(OverflowError):
                    candidate.add(exact_i32(a), exact_i32(b))
        for value in (True, 2**31):
            with self.assertRaises(ValueError):
                exact_i32(value)

    def test_2_remove(self):
        for initial, key, count, remaining in (([3, 2, 3, 1, 2], 3, 2, [2, 1, 2]),
                                                ([], 3, 0, []), ([3, 3], 3, 2, []),
                                                ([2, 1], 3, 0, [2, 1])):
            with self.subTest(initial=initial):
                xs = list(initial)
                alias = xs
                self.assertEqual(candidate.remove(xs, key), count)
                self.assertIs(xs, alias)
                self.assertEqual(alias, remaining)

    def test_3_lookup(self):
        for value, expected in (({}, ('Missing', None)), ({'x': None}, ('Null', None)),
                                ({'x': 0}, ('Value', 0)), ({'x': 7}, ('Value', 7))):
            with self.subTest(value=value):
                self.assertEqual(candidate.lookup(value), expected)

    def test_4_accept(self):
        for items, before, index, after in (([2, -1, 4], [9], 1, [9, 2]),
                                            ([-1], [9], 0, [9])):
            with self.subTest(items=items):
                log = list(before)
                with self.assertRaises(candidate.Bad) as caught:
                    candidate.accept(items, log)
                self.assertEqual(caught.exception.index, index)
                self.assertEqual(log, after)
        log = [9]
        self.assertIsNone(candidate.accept([2, 4], log))
        self.assertEqual(log, [9, 2, 4])

    def test_5_first(self):
        for values, result, pulls in (([-1, 2, 3], 2, 2), ([], None, 1),
                                      ([-1, 0], None, 3)):
            with self.subTest(values=values):
                it = Counting(values)
                self.assertEqual(candidate.first(it), result)
                self.assertEqual(it.pulls, pulls)
                if result == 2:
                    self.assertEqual(list(it), [3])
        guarded = Counting([-1, 2, 3], stop_after_hit=True)
        try:
            guarded_result = candidate.first(guarded)
        except RuntimeError as error:
            self.fail('candidate pulled after the first match: ' + str(error))
        self.assertEqual(guarded_result, 2)
        self.assertEqual(guarded.pulls, 2)

    def test_6_prefix(self):
        for raw, n, expected in ((b'', 0, b''), (b'\xc3\xa9', 0, b''),
                                 (b'\xc3\xa9', 2, b'\xc3\xa9')):
            with self.subTest(raw=raw, n=n):
                self.assertEqual(candidate.prefix(raw, n), expected)
        for raw, n, code in ((b'\xc3\xa9', 1, 'Boundary'),
                             (b'\xc3\xa9', 3, 'Range'), (b'\xff', 0, 'Invalid'),
                             (b'a\xff', 1, 'Invalid')):
            with self.subTest(raw=raw, n=n):
                with self.assertRaises(candidate.TextError) as caught:
                    candidate.prefix(raw, n)
                self.assertEqual(caught.exception.code, code)


if __name__ == '__main__':
    unittest.main()
