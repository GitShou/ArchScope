"""Resolve local module instances and their conditional IaC dependencies.

Only block IDs, opaque instance IDs, source locations and reason codes leave
this pass. Never persist evaluated variable values or collection keys.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from .mapping import instance_id, subscript
from .tf_expressions import (
    LIMIT,
    Evaluation,
    Reference,
    Unknown,
    entries,
    leaves,
    parts,
    references,
)

TOTAL_LIMIT = 2048
PAIR_LIMIT = 8192
DIAGNOSTIC_LIMIT = 1024
CONSTANTS = {"true": True, "false": False, "null": None}


def attributes(body):
    return {
        str(item.children[0].children[0]): item.children[-1]
        for item in parts(body)
        if item.data == "attribute"
    }


@dataclass
class Module:
    inputs: dict = field(default_factory=dict)
    defaults: dict = field(default_factory=dict)
    locals: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    calls: dict = field(default_factory=dict)
    resources: dict = field(default_factory=dict)
    sensitive: set = field(default_factory=set)
    invalid_variables: bool = False

    def add(self, root, rel):
        from .tf_dependencies import label

        for block in parts(root.children[0]):
            if block.data != "block":
                continue
            names = [label(x) for x in parts(block)[:-1]]
            body = block.children[-1]
            attrs = attributes(body)
            match names:
                case ["resource", kind, name]:
                    self.resources[kind + "." + name] = (rel, body, attrs)
                case ["locals"]:
                    self.locals.update(attrs)
                case ["variable", name]:
                    self.defaults[name] = attrs.get("default")
                    if (
                        "sensitive" in attrs
                        and Evaluation().evaluate(attrs["sensitive"], CONSTANTS) is not False
                    ):
                        self.sensitive.add(name)
                case ["output", name] if "value" in attrs:
                    self.outputs[name] = attrs["value"]
                case ["module", name]:
                    self.calls[name] = attrs


def iteration(expr, names, evaluator, *, dynamic=False):
    # Preserve the difference between a single, zero and unknown number of instances.
    if "count" in expr and "for_each" in expr:
        return Unknown("conflicting_iteration")
    if "count" in expr:
        size = evaluator.evaluate(expr["count"], names)
        if isinstance(size, Unknown):
            return size
        if type(size) is not int or size < 0:
            return Unknown("unknown_count")
        if size > LIMIT:
            return Unknown("expansion_limit")
        return [(index, {"count": {"index": index}}) for index in range(size)]
    if "for_each" in expr:
        value = evaluator.evaluate(expr["for_each"], names)
        if isinstance(value, Unknown):
            return value
        if not dynamic and not isinstance(value, (dict, frozenset)):
            return Unknown("unknown_collection")
        pairs = entries(value)
        if pairs is None:
            return Unknown("unknown_collection")
        if len(pairs) > LIMIT:
            return Unknown("expansion_limit")
        return [(k, {"each": {"key": k, "value": v}}) for k, v in pairs]
    return [(None, {})]


class Analysis:
    def __init__(self, modules, result):
        self.modules = modules
        self.result = result
        self.eval = Evaluation()
        self.frames = []
        self.expanded = 0
        self.pair_count = 0
        self.partial = set()
        self.empty_modules = set()
        self.diagnostics = set()
        self.truncated: dict | None = None
        self.relations = {}
        self.pairs = defaultdict(dict)
        self.dynamic = {}
        self.unknown_dynamic = set()

    def issue(self, scope, reason):
        if (scope, reason) in self.diagnostics:
            return
        if len(self.diagnostics) >= DIAGNOSTIC_LIMIT:
            # Count omitted occurrences without growing the set of IDs beyond the cap.
            if self.truncated is None:
                self.truncated = {
                    "code": "TF_DIAGNOSTICS_TRUNCATED",
                    "severity": "warning",
                    "count": 0,
                }
                self.result["diagnostics"].append(self.truncated)
            self.truncated["count"] += 1
            return
        self.diagnostics.add((scope, reason))
        self.result["diagnostics"].append(
            {
                "code": "TF_EXPRESSION_UNRESOLVED",
                "severity": "info",
                "scope": scope,
                "reason": reason,
            }
        )

    def run(self):
        for sid in self.modules:
            if "/" not in sid:
                Frame(self, sid, "", False, None)
        # Child frames are appended lazily as calls are evaluated. Walk each once.
        for frame in self.frames:
            frame.walk()
        # A zero-iteration module creates no frame. Mark all of its descendants
        # without overwriting instances contributed by other parent iterations.
        if self.empty_modules:
            for key, node in self.result["nodes"].items():
                scope = key.partition("#")[0]
                while "/" in scope:
                    if scope in self.empty_modules:
                        node.setdefault("tf_instances", [])
                        break
                    scope = scope.rpartition("/")[0]
        for key in self.partial:
            self.result["nodes"][key].pop("tf_instances", None)

    def connect(self, source, value, location):
        candidates = set()
        known = set()
        for obj in leaves(value):
            if isinstance(obj, Unknown):
                self.issue(source.block, obj.reason)
                candidates.update(obj.refs)
            elif isinstance(obj, Reference):
                known.add(obj)
        for target in sorted(known | candidates, key=lambda r: (r.block, r.instance or "")):
            dest = self.result["nodes"].get(target.block)
            if not dest or source.block == target.block or dest["state"] in ("inactive", "false"):
                continue
            key = (source.block, target.block)
            self.relations.setdefault(key, location)
            if target not in known or not source.instance or not target.instance:
                # An unknown index or condition is a block-level candidate only.
                # Explicit [] stops the diagram guessing even a single instance.
                self.pairs.setdefault(key, {})
                continue
            if (source.instance, target.instance) != key:
                if self.pair_count >= PAIR_LIMIT:
                    self.issue(source.block, "expansion_limit")
                    self.partial.add(source.block)
                    continue
                pair = (source.instance, target.instance)
                if pair not in self.pairs[key]:
                    self.pairs[key][pair] = None
                    self.pair_count += 1

    def reconcile_dynamic(self, graph):
        # The resolver sees all declarations once, even when there are no
        # instances. Keep both service inference and the block graph consistent.
        empty = {k for k, node in self.result["nodes"].items() if node.get("tf_instances") == []}
        if not self.dynamic and not empty:
            return
        dynamic = set()
        inactive = set()
        for rid, ref in graph.references.items():
            if ref.source_entity in empty or (
                ref.resolved_target_ids and empty.issuperset(ref.resolved_target_ids)
            ):
                inactive.add(rid)
            elif "dynamic" in ref.path:
                path = ref.path[3:]
                for index, segment in enumerate(path):
                    if segment != "content":
                        continue
                    block = ref.source_entity, path[: index + 1]
                    if block in self.dynamic:
                        dynamic.add(rid)
                        if not self.dynamic[block]:
                            inactive.add(rid)
                            break
            public = self.result["references"].get(rid)
            if public and (rid in inactive or rid in dynamic):
                if rid in inactive:
                    public["status"] = "inactive"
                elif public["status"] == "resolved":
                    public["status"] = "conditional"
        edges = []
        for edge in self.result["edges"]:
            key = edge["source_id"], edge["target_id"]
            if empty.intersection(key):
                edge["status"] = "inactive"
                edges.append(edge)
                continue
            refs = {
                rid
                for e in edge["evidence_ids"]
                for rid in self.result["evidence"].get(e, {}).get("reference_ids", [])
            }
            if refs and refs <= dynamic:
                if refs <= inactive or (
                    key not in self.relations and key[0] not in self.unknown_dynamic
                ):
                    continue
                if edge["status"] != "inactive":
                    edge["status"] = "conditional"
            edges.append(edge)
        self.result["edges"] = edges

    def attach(self):
        for edge in self.result["edges"]:
            key = (edge["source_id"], edge["target_id"])
            if key in self.pairs:
                rows = [] if self.partial.intersection(key) else self.pairs[key]
                edge["tf_pairs"] = [{"from": a, "to": b} for a, b in rows]


class Frame:
    def __init__(self, analysis, sid, prefix, uncertain, parent):
        self.analysis = analysis
        self.sid = sid
        self.spec = analysis.modules[sid]
        self.prefix = prefix
        self.uncertain = uncertain
        self.parent = parent
        self.memo = {}
        self.bindings = {}
        self.names = {
            **CONSTANTS,
            "var": self.variable,
            "local": lambda name: self.symbol("local", name, self.spec.locals),
            "module": lambda name: self.group(name, True),
        }
        for address in self.spec.resources:
            kind = address.partition(".")[0]
            self.names[kind] = lambda name, kind=kind: self.group(kind + "." + name, False)
        analysis.frames.append(self)

    def cached(self, key, resolve):
        if key not in self.memo:
            self.memo[key] = Unknown("cycle")
            self.memo[key] = resolve()
        return self.memo[key]

    def symbol(self, kind, name, expressions):
        def resolve():
            expr = expressions.get(name)
            if expr is None:
                return Unknown("missing_" + kind)
            return self.analysis.eval.evaluate(expr, self.names)

        return self.cached((kind, name), resolve)

    def variable(self, name):
        def resolve():
            if name in self.spec.sensitive:
                return Unknown("sensitive_variable")
            if name not in self.spec.defaults or self.spec.invalid_variables:
                return Unknown("missing_variable")
            if self.parent:
                attrs, names = self.parent
                if name in attrs:
                    return self.analysis.eval.evaluate(attrs[name], names)
            if name in self.spec.inputs:
                return self.spec.inputs[name]
            return self.symbol("variable", name, self.spec.defaults)

        return self.cached(("var", name), resolve)

    def group(self, name, module):
        return self.cached(
            ("module" if module else "resource", name), lambda: self.expand(name, module)
        )

    def expand(self, name, module):
        state = self.analysis
        key = self.sid + ("/" if module else "#") + name
        if module:
            if name not in self.spec.calls or key not in state.modules:
                return Unknown("module_unavailable")
            attrs = self.spec.calls[name]
        else:
            if key not in state.result["nodes"] or name not in self.spec.resources:
                return Unknown("missing_resource")
            attrs = self.spec.resources[name][2]
            self.bindings[name] = []
        iterations = iteration(attrs, self.names, state.eval)
        repeated = bool({"count", "for_each"} & attrs.keys())
        if not isinstance(iterations, Unknown) and (module or repeated or "[" in self.prefix):
            if state.expanded + len(iterations) > TOTAL_LIMIT:
                iterations = Unknown("expansion_limit")
            else:
                state.expanded += len(iterations)
        unresolved = isinstance(iterations, Unknown)
        if unresolved:
            state.issue(key, iterations.reason)
            if module and len(state.frames) > TOTAL_LIMIT:
                return iterations
            iterations = [(None, {})]
        grouped = {}
        if not iterations:
            if module:
                state.empty_modules.add(key)
            else:
                state.result["nodes"][key].setdefault("tf_instances", [])
        for index, bindings in iterations:
            names = {**self.names, **bindings}
            suffix = subscript(index) if index is not None else ""
            if module:
                child = Frame(
                    state,
                    key,
                    self.prefix + "module." + name + suffix + ".",
                    self.uncertain or unresolved,
                    (attrs, names),
                )
                grouped[index] = lambda field, child=child: child.symbol(
                    "output", field, child.spec.outputs
                )
            else:
                node = state.result["nodes"][key]
                ident = key
                if unresolved or self.uncertain:
                    state.partial.add(key)
                    ident = None
                elif repeated or "[" in self.prefix:
                    ident = instance_id(key, self.prefix + name + suffix)
                    rows = node.setdefault("tf_instances", [])
                    rows.append({"id": ident, "index": len(rows)})
                ref = Reference(key, ident)
                self.bindings[name].append((ref, names))
                grouped[index] = ref
        if unresolved:
            return Unknown("unresolved_instances", references(grouped))
        if not repeated:
            return grouped[None]
        return list(grouped.values()) if "count" in attrs else grouped

    def body(self, body, source, names, rel, depth=0, path=()):
        from .tf_dependencies import label

        state = self.analysis
        if depth > 16:
            state.issue(source.block, "evaluation_limit")
            return
        indices = defaultdict(int)
        for item in parts(body):
            field = label(item.children[0])
            location = (field, item.meta.line, rel)
            if item.data == "attribute":
                value = state.eval.evaluate(item.children[-1], names)
                state.connect(source, value, location)
            elif item.data == "block":
                nested = item.children[-1]
                subpath = (*path, field, indices[field])
                indices[field] += 1
                if field != "dynamic":
                    self.body(nested, source, names, rel, depth + 1, subpath)
                    continue
                attrs = attributes(nested)
                variable = label(item.children[1])
                content = (*subpath, variable, "content")
                if "iterator" in attrs:
                    variable = label(attrs["iterator"].children[0])
                sequence = iteration(attrs, names, state.eval, dynamic=True)
                # Path, not just source/target, distinguishes sibling dynamic
                # declarations. A second parent instance may activate the same path.
                block = source.block, content
                state.dynamic[block] = state.dynamic.get(block, False) or bool(sequence)
                if isinstance(sequence, Unknown) or "for_each" not in attrs or not variable:
                    state.unknown_dynamic.add(source.block)
                    state.issue(
                        source.block,
                        sequence.reason if isinstance(sequence, Unknown) else "invalid_iterator",
                    )
                    continue
                if state.expanded + len(sequence) > TOTAL_LIMIT:
                    state.unknown_dynamic.add(source.block)
                    state.issue(source.block, "expansion_limit")
                    continue
                state.expanded += len(sequence)
                for part in parts(nested):
                    if part.data == "block" and label(part.children[0]) == "content":
                        for _, env in sequence:
                            self.body(
                                part.children[-1],
                                source,
                                {**names, variable: env["each"]},
                                rel,
                                depth + 1,
                                (*content, 0),
                            )

    def walk(self):
        for name in self.spec.calls:
            self.group(name, True)
        for name, (rel, body, _) in self.spec.resources.items():
            key = self.sid + "#" + name
            node = self.analysis.result["nodes"].get(key)
            if not node:
                continue
            if node["state"] in ("false", "inactive"):
                if node.get("instance_count") == 0:
                    node["tf_instances"] = []
                continue
            self.group(name, False)
            for source, names in self.bindings.get(name, []):
                self.body(body, source, names, rel)
