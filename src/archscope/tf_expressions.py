"""Bounded interpretation of a small, pure subset of the HCL expression tree.

Values (including for_each keys) live only for one analysis. No provider calls,
filesystem functions, user functions or Terraform processes are permitted.
"""

import json
import operator
from dataclasses import dataclass

from lark import Tree

LIMIT = 256
MAX_STEPS = 150_000


@dataclass(frozen=True, slots=True)
class Reference:
    block: str
    instance: str | None


@dataclass(frozen=True, slots=True)
class Unknown:
    reason: str
    refs: frozenset[Reference] = frozenset()


def label(tree):
    if not isinstance(tree, Tree):
        return ""
    if tree.data == "identifier":
        return str(tree.children[0])
    if tree.data == "string" and len(tree.children) == 1:
        part = tree.children[0].children[0]
        if isinstance(part, str):
            return str(part)
    return ""


def parts(tree):
    return [t for t in tree.children if isinstance(t, Tree) and t.data != "new_line_or_comment"]


def leaves(value):
    """Visit an expression result without following shared collections repeatedly."""
    pending = [value]
    seen = set()
    while pending:
        item = pending.pop()
        if isinstance(item, (dict, list, tuple)):
            if id(item) not in seen:
                seen.add(id(item))
                pending.extend(item.values() if isinstance(item, dict) else item)
        else:
            yield item


def references(value):
    refs = set()
    for item in leaves(value):
        if isinstance(item, Reference):
            refs.add(item)
        if isinstance(item, Unknown):
            refs.update(item.refs)
    return frozenset(refs)


def unknown(reason, *values):
    return Unknown(reason, references(values))


def entries(value):
    if isinstance(value, dict):
        return [(k, value[k]) for k in sorted(value)]
    if isinstance(value, list):
        return list(enumerate(value))
    if isinstance(value, frozenset):
        return [(k, k) for k in sorted(value)]
    return None


def access(value, key):
    if isinstance(value, Unknown):
        return value
    if isinstance(key, (Reference, Unknown)):
        return unknown("unknown_index", value, key)
    if callable(value) and isinstance(key, str):
        return value(key)
    if isinstance(value, Reference):
        # We can identify the originating resource, but not its deployed ID.
        return value
    if isinstance(value, dict) and isinstance(key, str) and key in value:
        return value[key]
    if isinstance(value, list):
        if type(key) is int and 0 <= key < len(value):
            return value[key]
        if isinstance(key, str):
            return unknown("missing_index", value)
    return Unknown("invalid_index")


def _function(name, args):
    if name == "try":
        for x in args:
            if not isinstance(x, Unknown) or x.reason != "invalid_index":
                return x
        return Unknown("invalid_index")
    if name == "lookup" and len(args) in {2, 3}:
        found = access(args[0], args[1])
        if len(args) == 3 and isinstance(found, Unknown) and found.reason == "invalid_index":
            return args[2]
        return found
    if name == "coalesce":
        return next((v for v in args if v is not None and v != ""), None)
    first = args[0] if args else None
    if isinstance(first, Unknown):
        return first
    if name == "element" and len(args) == 2 and isinstance(first, list):
        index = args[1]
        if first and type(index) is int and index >= 0:
            return first[index % len(first)]
        return unknown("invalid_index", first)
    if name in {"keys", "values"} and len(args) == 1 and isinstance(first, dict):
        return sorted(first) if name == "keys" else [first[k] for k in sorted(first)]
    if name == "merge" and all(isinstance(v, dict) for v in args):
        return {k: value for obj in args for k, value in obj.items()}
    if (
        name == "zipmap"
        and len(args) == 2
        and isinstance(first, list)
        and isinstance(args[1], list)
        and all(isinstance(k, str) for k in first)
    ):
        return dict(zip(first, args[1], strict=True))
    if name == "length" and len(args) == 1 and isinstance(first, (str, dict, list, frozenset)):
        return len(first)
    if name == "concat" and all(isinstance(a, list) for a in args):
        if sum(len(a) for a in args) > LIMIT:
            return Unknown("expansion_limit")
        return [v for a in args for v in a]
    if name == "flatten" and len(args) == 1 and isinstance(first, list):
        result = []
        pending = list(reversed(first))
        steps = 0
        while pending:
            steps += 1
            if steps > LIMIT * 2:
                return Unknown("expansion_limit")
            value = pending.pop()
            if isinstance(value, list):
                pending.extend(reversed(value))
            else:
                result.append(value)
        return result
    if name == "tolist" and len(args) == 1 and isinstance(first, (frozenset, list)):
        return sorted(first) if isinstance(first, frozenset) else first
    if name == "tomap" and len(args) == 1 and isinstance(first, dict):
        return first
    if (
        name == "toset"
        and len(args) == 1
        and isinstance(first, (list, frozenset))
        and all(isinstance(v, str) for v in first)
    ):
        return frozenset(first)
    if (
        name == "distinct"
        and len(args) == 1
        and isinstance(first, list)
        and all(type(v) in (str, int) for v in first)
    ):
        return list(dict.fromkeys(first))
    if (
        name == "sort"
        and len(args) == 1
        and isinstance(first, list)
        and all(isinstance(v, str) for v in first)
    ):
        return sorted(first)
    if name == "range" and 1 <= len(args) <= 3 and all(type(v) is int for v in args):
        start, stop = (0, first) if len(args) == 1 else args[:2]
        step = args[2] if len(args) == 3 else (-1 if stop < start else 1)
        if not step or (stop - start) * step < 0:
            return Unknown("invalid_expression")
        seq = range(start, stop, step)
        return list(seq) if len(seq) <= LIMIT else Unknown("expansion_limit")
    if name in ("min", "max") and args and all(type(v) is int for v in args):
        return min(args) if name == "min" else max(args)
    if name in ("lower", "upper", "trimspace") and len(args) == 1 and isinstance(first, str):
        return {"lower": str.lower, "upper": str.upper, "trimspace": str.strip}[name](first)
    if name == "tonumber" and len(args) == 1 and isinstance(first, str) and len(first) < 12:
        return int(first)
    if name == "tostring" and len(args) == 1 and type(first) in (int, str, bool):
        return str(first).lower() if isinstance(first, bool) else str(first)
    if name == "split" and len(args) == 2 and all(isinstance(a, str) for a in args):
        return args[1].split(first, LIMIT)
    if (
        name == "join"
        and len(args) == 2
        and isinstance(first, str)
        and isinstance(args[1], list)
        and all(isinstance(v, str) for v in args[1])
    ):
        if sum(len(v) + len(first) for v in args[1]) > 4096:
            return Unknown("expansion_limit")
        return first.join(args[1])
    return unknown("unsupported_function", args)


_OPERATORS = {
    "||": (1, operator.or_),
    "&&": (2, operator.and_),
    "==": (3, operator.eq),
    "!=": (3, operator.ne),
    "<": (4, operator.lt),
    "<=": (4, operator.le),
    ">": (4, operator.gt),
    ">=": (4, operator.ge),
    "+": (5, operator.add),
    "-": (5, operator.sub),
    "*": (6, operator.mul),
    "/": (6, operator.truediv),
    "%": (6, operator.mod),
}


def _binary(tree, evaluate):
    # python-hcl2's binary_term is right-recursive, including same-precedence
    # operators. Parenthesised terms remain intact.
    pending = []
    values = []

    def reduce_one():
        op = pending.pop()
        right, left = values.pop(), values.pop()
        if op in {"==", "!="}:
            valid = all(type(v) in (int, str, bool, type(None)) for v in (left, right))
        elif op in {"||", "&&"}:
            valid = type(left) is bool and type(right) is bool
        else:
            valid = type(left) is int and type(right) is int
        if not valid:
            values.append(unknown("unresolved_operand", left, right))
            return
        if op in {"==", "!="} and type(left) is not type(right):
            values.append(op == "!=")
            return
        value = _OPERATORS[op][1](left, right)
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        if type(value) is int and abs(value) > 10**12:
            raise OverflowError
        values.append(value)

    while tree.data == "binary_op":
        first, tail = parts(tree)
        values.append(evaluate(first))
        token, tree = parts(tail)
        op = str(token.children[0])
        while pending and _OPERATORS[pending[-1]][0] >= _OPERATORS[op][0]:
            reduce_one()
        pending.append(op)
    # A trailing conditional belongs to the whole binary expression. Parentheses
    # around a conditional would leave an expr_term here instead.
    branches = parts(tree) if tree.data == "conditional" else None
    values.append(evaluate(branches[0] if branches else tree))
    while pending:
        reduce_one()
    if branches:
        if type(values[0]) is bool:
            return evaluate(branches[1 if values[0] else 2])
        return unknown("unknown_condition", values[0], evaluate(branches[1]), evaluate(branches[2]))
    return values[0]


class Evaluation:
    def __init__(self):
        self.steps = 0

    def evaluate(self, tree, names, depth=0):
        self.steps += 1
        if self.steps > MAX_STEPS or depth > 64:
            return Unknown("evaluation_limit")
        try:
            value = self._read(tree, names, depth)
        except (ArithmeticError, TypeError, ValueError, KeyError, IndexError, RecursionError):
            return Unknown("invalid_expression")
        if isinstance(value, (list, dict, frozenset)) and len(value) > LIMIT:
            return Unknown("expansion_limit")
        if isinstance(value, str) and len(value) > 4096:
            return Unknown("evaluation_limit")
        return value

    def _read(self, tree, names, depth):
        def read(expr, context=names):
            return self.evaluate(expr, context, depth + 1)

        kind = tree.data
        nodes = parts(tree)
        if kind == "identifier":
            name = str(tree.children[0])
            return names.get(name, Unknown("unresolved_symbol"))
        if kind == "int_lit":
            text = "".join(map(str, tree.children))
            return int(text) if len(text) <= 12 else Unknown("expansion_limit")
        if kind in {"expr_term", "interpolation", "object_elem_key_expression"} and len(nodes) == 1:
            return read(nodes[0])
        if kind == "string":
            strings = []
            for part in nodes:
                token = part.children[0]
                if isinstance(token, Tree):
                    value = read(token)
                    if len(nodes) == 1:
                        return value
                    if type(value) not in (str, int, bool):
                        return unknown("unresolved_interpolation", value)
                    strings.append(str(value).lower() if isinstance(value, bool) else str(value))
                else:
                    strings.append(json.loads('"' + str(token) + '"'))
                if sum(map(len, strings)) > 4096:
                    return Unknown("evaluation_limit")
            return "".join(strings)
        if kind == "tuple":
            return [read(n) for n in nodes] if len(nodes) <= LIMIT else Unknown("expansion_limit")
        if kind == "object":
            result = {}
            if len(nodes) > LIMIT:
                return Unknown("expansion_limit")
            for item in nodes:
                key, expr = parts(item)
                key = parts(key)[0]
                field = str(key.children[0]) if key.data == "identifier" else read(key)
                if not isinstance(field, str) or field in result:
                    return Unknown("unknown_key")
                result[field] = read(expr)
            return result
        if kind == "conditional":
            condition = read(nodes[0])
            if type(condition) is bool:
                return read(nodes[1] if condition else nodes[2])
            return unknown("unknown_condition", condition, read(nodes[1]), read(nodes[2]))
        if kind == "unary_op":
            value = read(nodes[0])
            if tree.children[0] == "!" and isinstance(value, bool):
                return not value
            if tree.children[0] == "-" and type(value) is int:
                return -value
            return unknown("unresolved_operand", value)
        if kind == "binary_op":
            return _binary(tree, read)
        if kind == "function_call":
            args = parts(nodes[1]) if len(nodes) > 1 else []
            if len(args) > LIMIT:
                return Unknown("expansion_limit")
            return _function(str(nodes[0].children[0]), [read(n) for n in args])
        if kind in {
            "get_attr_expr_term",
            "index_expr_term",
            "attr_splat_expr_term",
            "full_splat_expr_term",
        }:
            value = read(nodes[0])

            def step(obj, part):
                key = part.children[0]
                if part.data == "get_attr":
                    return access(obj, str(key.children[0]))
                return access(obj, read(key) if isinstance(key, Tree) else int(key))

            if kind in {"get_attr_expr_term", "index_expr_term"}:
                return step(value, nodes[1])
            if isinstance(value, Unknown):
                return value
            rows = value if isinstance(value, list) else [] if value is None else [value]
            for part in parts(nodes[1]):
                rows = [step(row, part) for row in rows]
            return rows
        if kind in {"for_tuple_expr", "for_object_expr"}:
            intro = parts(nodes[0])
            seq = read(intro[-1])
            pairs = entries(seq)
            if pairs is None:
                return unknown("unknown_collection", seq)
            items = []
            mapped = {}
            keys = [str(n.children[0]) for n in intro[:-1]]
            for key, val in pairs:
                context = {**names, keys[-1]: val}
                if len(keys) == 2:
                    context[keys[0]] = key
                if nodes[-1].data == "for_cond":
                    flag = read(parts(nodes[-1])[0], context)
                    if type(flag) is not bool:
                        return Unknown("unknown_condition")
                    if not flag:
                        continue
                value = read(nodes[1], context)
                if kind == "for_tuple_expr":
                    items.append(value)
                elif isinstance(value, str) and value not in mapped:
                    mapped[value] = read(nodes[2], context)
                else:
                    return Unknown("unknown_key")
            return items if kind == "for_tuple_expr" else mapped
        return Unknown("unsupported_expression")
