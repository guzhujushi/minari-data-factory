"""Handwritten, offline baseline; no production task answers."""

class Bad(Exception):
    def __init__(self, index):
        self.index = index


class TextError(Exception):
    def __init__(self, code):
        self.code = code


def add(a, b):
    value = a + b
    if not -(2**31) <= value < 2**31:
        raise OverflowError('Overflow')
    return value


def remove(xs, key):
    kept = [value for value in xs if value != key]
    removed = len(xs) - len(kept)
    xs[:] = kept
    return removed


def lookup(d):
    if 'x' not in d:
        return ('Missing', None)
    if d['x'] is None:
        return ('Null', None)
    return ('Value', d['x'])


def accept(items, log):
    for index, item in enumerate(items):
        if item < 0:
            log[:] = []
            raise Bad(index)
        log.append(item)


def first(it):
    for item in it:
        if item > 0:
            return item
    return None


def prefix(raw, n):
    try:
        raw.decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        raise TextError('Invalid') from None
    if n > len(raw):
        raise TextError('Range')
    try:
        raw[:n].decode('utf-8', errors='strict')
    except UnicodeDecodeError:
        raise TextError('Boundary') from None
    return raw[:n]
