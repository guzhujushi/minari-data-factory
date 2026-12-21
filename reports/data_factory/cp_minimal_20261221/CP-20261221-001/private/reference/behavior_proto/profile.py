"""Rules for the prototype's Python 3.12 semantic profile."""
import ast
import json
import keyword
import platform
import sys
import builtins
import typing
import collections.abc
from pathlib import Path

DATA = Path(__file__).with_name("data")
PROFILE = json.loads((DATA / "python-3.12.json").read_text())
OPS = {
    "add": (ast.Add, 2), "sub": (ast.Sub, 2), "mul": (ast.Mult, 2),
    "floor_div": (ast.FloorDiv, 2), "mod": (ast.Mod, 2),
    "lt": (ast.Lt, 2), "le": (ast.LtE, 2), "eq": (ast.Eq, 2),
    "gt": (ast.Gt, 2), "ge": (ast.GtE, 2), "ne": (ast.NotEq, 2),
    "and": (ast.And, 2), "or": (ast.Or, 2), "neg": (ast.USub, 1),
    "not": (ast.Not, 1),
}
SPECIAL_ARITIES = {"list": None, "tuple": None, "call": None, "get_item": 2}
BUILTINS = {"int", "bool", "str", "none"}
UNKNOWN = {"unknown": True}


_TYPE_OBJECTS={'int':int,'bool':bool,'str':str,'none':type(None)}


def annotation_type(node, resolver=None):
    """Parse known annotations without executing source expressions."""
    if node is None:return UNKNOWN
    if isinstance(node,ast.Constant):
        if node.value is None:return {'builtin':'none'}
        if isinstance(node.value,str) and len(node.value)<4096:
            try:return annotation_type(ast.parse(node.value,mode='eval').body,resolver)
            except (SyntaxError,ValueError,RecursionError):return UNKNOWN
        return UNKNOWN
    def resolve(expr):
        if resolver is not None:return resolver(expr)
        return getattr(builtins,expr.id,None) if isinstance(expr,ast.Name) else None
    if isinstance(node,(ast.Name,ast.Attribute)):
        value=resolve(node)
        for name,target in _TYPE_OBJECTS.items():
            if value is target:return {'builtin':name}
        if value is list:return {'list':UNKNOWN}
    if isinstance(node,ast.Subscript):
        target=resolve(node.value)
        if target is list:return {'list':annotation_type(node.slice,resolver)}
        if target is typing.Optional:return {'optional':annotation_type(node.slice,resolver)}
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        for key in ('iterator', 'iterable', 'generator'):
            name = key.capitalize()
            if target is getattr(typing, name) or target is getattr(collections.abc, name):
                fields = ('yield', 'send', 'return') if key == 'generator' else ('element',)
                if len(parts) == len(fields):
                    return {key:dict(zip(fields, (annotation_type(p,resolver) for p in parts)))}
        if target is typing.Union:
            return union_type(*(annotation_type(p,resolver) for p in parts))
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.BitOr):
        left,right=annotation_type(node.left,resolver),annotation_type(node.right,resolver)
        none={'builtin':'none'}
        if left==none or right==none:
            other=right if left==none else left
            return other if other==none or 'optional' in other else {'optional':other}
        return union_type(left, right)
    return UNKNOWN


def truth_domain(kind):
    if kind in ({'builtin':name} for name in _TYPE_OBJECTS):return True
    if 'list' in kind or 'tuple' in kind:return True
    return 'optional' in kind and truth_domain(kind['optional'])


def truth_refinement(kind, positive):
    return kind['optional'] if positive and 'optional' in kind else kind


def environment():
    return {"implementation": platform.python_implementation(),
            "python": platform.python_version(), "optimize": sys.flags.optimize}


def identifier(name):
    return (isinstance(name, str) and name.isascii() and name.isidentifier()
            and not keyword.iskeyword(name) and name != "__debug__")


def valid_type(value, *, references=False):
    if not isinstance(value, dict) or len(value) != 1:
        return False
    key, arg = next(iter(value.items()))
    if key == "builtin":
        return isinstance(arg, str) and arg in BUILTINS
    if key == "unknown":
        return arg is True
    if key == "type_ref":
        return references and isinstance(arg, str) and bool(arg)
    if key in {"list", "optional"}:
        return valid_type(arg, references=references)
    if key == 'type_var':
        return identifier(arg)
    if key in {'iterator','iterable','generator'}:
        fields = {'yield','send','return'} if key == 'generator' else {'element'}
        return (isinstance(arg,dict) and arg.keys() == fields and
                all(valid_type(t,references=references) for t in arg.values()))
    if key == 'union':
        return (isinstance(arg,list) and 2 <= len(arg) <= 16 and
                all(valid_type(t,references=references) and finite_member(t) for t in arg)
                and union_type(*arg) == value)
    if key == "named":
        return (isinstance(arg, dict) and arg.keys() == {"id", "base"}
                and isinstance(arg["id"], str) and bool(arg["id"])
                and valid_type(arg["base"], references=references))
    return False


def finite_member(value):
    if not isinstance(value,dict) or len(value) != 1: return False
    key,arg = next(iter(value.items()))
    if key in {'list','optional'}: return finite_member(arg)
    if key in {'iterator','iterable','generator'}:
        return isinstance(arg,dict) and all(finite_member(t) for t in arg.values())
    if key == 'union': return isinstance(arg,list) and all(finite_member(t) for t in arg)
    return key in {'builtin','type_var'}


def union_type(*members):
    """Normalize a finite known set; missing facts never become Any."""
    flat=[]
    def add(t):
        if not finite_member(t): raise ValueError('unknown member')
        if 'union' in t:
            for child in t['union']: add(child)
        elif 'optional' in t:
            add(t['optional']); add({'builtin':'none'})
        else:
            if not valid_type(t): raise ValueError('invalid member')
            flat.append(t)
    try:
        for member in members: add(member)
    except (ValueError,TypeError): return UNKNOWN
    unique={json.dumps(t,sort_keys=True,separators=(',',':')):t for t in flat}
    if not unique or len(unique)>16: return UNKNOWN
    rows=[unique[k] for k in sorted(unique)]
    if len(rows)==1: return rows[0]
    none={'builtin':'none'}
    if none in rows: return {'optional':union_type(*(t for t in rows if t != none))}
    return {'union':rows}


def element_type(kind):
    if 'generator' in kind: return kind['generator']['yield']
    for key in ('iterator','iterable'):
        if key in kind: return kind[key]['element']
    return kind.get('list',kind.get('tuple',UNKNOWN))


def instantiate_type(kind, declarations, bindings):
    """Substitute explicit function-local bindings satisfying declared constraints."""
    if 'type_var' in kind:
        name=kind['type_var']
        actual,constraint=bindings.get(name,UNKNOWN),declarations.get(name,UNKNOWN)
        if not valid_type(actual) or not valid_type(constraint): return UNKNOWN
        return actual if compatible(actual,constraint)=='PASS' else UNKNOWN
    key,arg=next(iter(kind.items()))
    if key in {'list','optional'}: return {key:instantiate_type(arg,declarations,bindings)}
    if key in {'iterator','iterable','generator'}:
        return {key:{k:instantiate_type(v,declarations,bindings) for k,v in arg.items()}}
    if key=='union': return union_type(*(instantiate_type(v,declarations,bindings) for v in arg))
    return kind


def compatible(actual, expected):
    if any(k in t for k in ('unknown','type_var') for t in (actual,expected)):
        return "UNKNOWN"
    if "named" in actual and "named" in expected:
        a, b = actual["named"], expected["named"]
        return compatible(a["base"], b["base"]) if a["id"] == b["id"] else "UNKNOWN" if a["base"] == UNKNOWN or b["base"] == UNKNOWN else "FAIL"
    if "named" in actual or "named" in expected:
        return "UNKNOWN"
    if 'union' in actual:
        cases=[compatible(t,expected) for t in actual['union']]
        return 'FAIL' if 'FAIL' in cases else 'UNKNOWN' if 'UNKNOWN' in cases else 'PASS'
    if 'union' in expected:
        cases=[compatible(actual,t) for t in expected['union']]
        return 'PASS' if 'PASS' in cases else 'UNKNOWN' if 'UNKNOWN' in cases else 'FAIL'
    if 'generator' in actual and 'generator' in expected:
        a,b=actual['generator'],expected['generator']
        cases=[compatible(a['yield'],b['yield']),compatible(b['send'],a['send']),compatible(a['return'],b['return'])]
        return 'FAIL' if 'FAIL' in cases else 'UNKNOWN' if 'UNKNOWN' in cases else 'PASS'
    for key,sources in [('iterator',('iterator','generator')),('iterable',('iterator','iterable','generator','list'))]:
        if key in expected and any(k in actual for k in sources):
            return compatible(element_type(actual),element_type(expected))
    if "optional" in expected:
        if actual == {"builtin": "none"}:
            return "PASS"
        return compatible(actual.get("optional", actual), expected["optional"])
    if "optional" in actual:
        cases = {compatible(actual["optional"], expected), compatible({"builtin": "none"}, expected)}
        return cases.pop() if len(cases) == 1 else "UNKNOWN"
    if "list" in actual and "list" in expected:
        return compatible(actual["list"], expected["list"])
    return "PASS" if actual == expected else "FAIL"


def join_type(left, right):
    """Least known outer type using only the existing type grammar."""
    if left == right:
        return left
    if left == UNKNOWN or right == UNKNOWN:
        return UNKNOWN
    none = {'builtin':'none'}
    if left == none or right == none:
        other = right if left == none else left
        return other if 'optional' in other else {'optional':other}
    if 'optional' in left or 'optional' in right:
        return {'optional':join_type(left.get('optional',left),right.get('optional',right))}
    if 'list' in left and 'list' in right:
        return {'list':join_type(left['list'],right['list'])}
    if 'named' in left and 'named' in right and left['named']['id'] == right['named']['id']:
        return {'named':{'id':left['named']['id'],'base':join_type(left['named']['base'],right['named']['base'])}}
    for key in ('iterator','iterable'):
        if key in left and key in right:
            return {key:{'element':join_type(element_type(left),element_type(right))}}
    if 'generator' in left and 'generator' in right:
        a,b=left['generator'],right['generator']
        if a['send'] != b['send']: return UNKNOWN
        return {'generator':{'yield':join_type(a['yield'],b['yield']), 'send':a['send'],
                             'return':join_type(a['return'],b['return'])}}

    return UNKNOWN


def load_bundle(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject(value):
        raise ValueError(f"non-JSON constant: {value}")

    return json.loads(Path(path).read_text(encoding="utf-8"),
                      object_pairs_hook=pairs, parse_constant=reject)


def extended_type(kind):
    if not isinstance(kind,dict): return False
    if kind.keys() & {'iterator','iterable','generator','union','type_var'}: return True
    return any(extended_type(v) for v in kind.values())
