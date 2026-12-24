"""Join local application facts across repositories using bounded, explicit route evidence."""

import re
from collections import defaultdict
from itertools import pairwise
from pathlib import PurePosixPath

from .app_deployment import forward
from .client_analysis import sanitize_path
from .integration_sources import token
from .table_access import table_step

_PARAM = re.compile(r"^(?::\w+|\{\w+\}|\[\w+\])$")
_TARGETS = {
    "S3": {"AWS::S3::Bucket"},
    "DynamoDB": {"AWS::DynamoDB::Table"},
    "SNS": {"AWS::SNS::Topic"},
    "SFN": {"AWS::StepFunctions::StateMachine"},
    "Lambda": {"AWS::Lambda::Function"},
    "SSM": {"AWS::SSM::Parameter"},
    "SecretsManager": {"AWS::SecretsManager::Secret"},
    "Kinesis": {"AWS::Kinesis::Stream"},
    "EventBridge": {"AWS::Events::EventBus"},
    "SQS": {"AWS::SQS::Queue"},
    "PostgreSQL": {"AWS::RDS::DBInstance", "AWS::RDS::DBCluster", "AWS::RDS::DBProxy"},
    "MongoDB": {"AWS::DocDB::DBCluster"},
    "Redis": {"AWS::ElastiCache::ReplicationGroup", "AWS::ElastiCache::CacheCluster"},
    "Valkey": {"AWS::ElastiCache::ReplicationGroup", "AWS::ElastiCache::CacheCluster"},
}
_MAX_FLOWS = 2048
_MAX_STEPS = 32768


def _shape(path):
    return tuple(":" if _PARAM.fullmatch(p) else p for p in path.strip("/").split("/"))


def _fits(path, template, *, uncertain=False):
    actual, pattern = _shape(path), _shape(template)
    return len(actual) == len(pattern) and all(
        a == b or b == ":" or (uncertain and a == ":") for a, b in zip(actual, pattern, strict=True)
    )


def _loc(repo, item):
    return repo, item["file"], item.get("line") or 1


def _identity(repo, row):
    return (*_loc(repo, row), row.get("service"), row.get("operation"))


def _sourced(repo, row):
    return {**row, "repository": repo}


def _same_app(a, b):
    return a["repository"] == b["repository"] and a.get("app_root", "") == b.get("app_root", "")


class Assembly:
    def __init__(self, graph, facts, roles, units):
        self.graph = graph
        self.nodes = graph["nodes"]
        self.workspace = "repositories" in graph["metadata"]
        self.facts = facts
        self.roles = roles
        self.edges = set()
        self.reports = {u["report"]["id"]: u["report"] for u in units}
        self.flows = []
        self.seen = set()
        self.steps = 0
        self.limited = False
        self.routed = set()
        self.routes = []
        self.specs = []
        self.containers = []
        self.proxies = []
        self.calls = []
        self.operations = []
        self.known = {}
        self.by_type = defaultdict(list)
        self.images = defaultdict(list)
        self.api_index = defaultdict(list)
        self.spec_index = defaultdict(list)
        for key, node in self.nodes.items():
            if node["type"] == "CI::Code::Source":
                self.known[node["source"]["template"]] = key
            if node.get("state") != "true" or node.get("tf_instances") == []:
                continue
            self.by_type[node["type"]].append(key)
            for image, line in facts.get(key, {}).get("images", {}).items():
                self.images[image].append((key, line))
        for unit in units:
            repo = unit["report"]["id"]
            client = unit.get("client", {})
            server = unit.get("server", {})
            deploy = unit.get("deploy", {})
            for page in client.get("pages", ()):
                self.step(repo, page)
            self.calls.extend(_sourced(repo, x) for x in client.get("calls", ()))
            self.operations.extend(_sourced(repo, x) for x in server.get("operations", ()))
            for group, key in [(self.routes, "routes"), (self.specs, "specs")]:
                for entry in server.get(key, ()):
                    path = sanitize_path(entry["path"])
                    if path:
                        group.append(_sourced(repo, {**entry, "path": path}))
            self.containers.extend(_sourced(repo, x) for x in deploy.get("containers", ()))
            if deploy.get("proxies"):
                self.proxies.append((repo, deploy["proxies"]))
        for i, route in enumerate(self.routes):
            self.api_index[route["method"], len(_shape(route["path"]))].append(i)
        for i, spec in enumerate(self.specs):
            self.spec_index[spec["method"], _shape(spec["path"])].append(i)
        self.matched_specs = set()
        self.ambiguous_specs = set()
        self.linked_routes = set()

    def template(self, repo, file):
        return repo + "/" + file if self.workspace else file

    def step(self, repo, row, kind=None, label=None, *, node=None, status=None, reason=None):
        kind = kind or row["kind"]
        label = label or row["label"]
        file = row["file"]
        line = row.get("line") or 1
        template = self.template(repo, file)
        if node is None:
            category = {
                "page": "Code::Page",
                "function": "Code::Function",
                "handler": "Code::Function",
                "route": "Code::Route",
                "spec": "Code::Spec",
                "proxy": "Code::Proxy",
                "container": "Code::Container",
                "database": "Endpoint::DB",
                "sdk": "Code::SDK",
            }.get(kind, "Code::Source")
            if category == "Code::Source":
                node = self.known.get(template)
                display = PurePosixPath(file).name
                subkey = ""
            else:
                display = "nginx 転送" if kind == "proxy" else label
                if kind in {"page", "route", "spec"} and row.get("app_root"):
                    display = f"[{row['app_root']}] {label}"
                subkey = str(line) if kind == "proxy" else (label, line)
                if kind == "database" and "column" in row:
                    subkey = (label, line, row["column"])
            if not node:
                node = "app-" + token(repr((repo, file, category, subkey)))[:24]
            if node not in self.nodes:
                self.nodes[node] = {
                    "id": node,
                    "logical_id": display,
                    "type": "CI::" + category,
                    "source": {"template": template, "line": line},
                    "state": "true",
                }
                if self.workspace:
                    self.nodes[node]["repository"] = repo
            self.roles[repo].add("delivery" if kind in {"container", "proxy"} else "application")
        reason = reason or row.get("reason")
        result = {
            "kind": kind,
            "label": label,
            "file": file,
            "line": line,
            "repository": repo,
            "node": node,
            "status": status or ("unresolved" if reason else "static"),
        }
        if reason:
            result["reason"] = reason
        if row.get("branch"):
            result["branch"] = row["branch"]
        return result

    def infrastructure(self, node, line=None):
        item = self.nodes[node]
        repo = item.get("repository") or self.graph["metadata"]["scope"].get("repository", "main")
        source = item["source"]
        file = source["template"]
        if self.workspace:
            file = file.removeprefix(repo + "/")
        return self.step(
            repo,
            {"file": file, "line": line or source.get("line")},
            "infrastructure",
            item["logical_id"],
            node=node,
            status="conditional",
        )

    def site(self, step):
        return {
            "node": step["node"],
            "template": self.template(step["repository"], step["file"]),
            "line": step["line"],
        }

    def link(self, a, b, kind):
        if a["node"] == b["node"]:
            return
        key = a["node"], b["node"], kind
        if key in self.edges:
            return
        self.edges.add(key)
        self.graph["edges"].append(
            {
                "id": "app-" + token(repr(key))[:24],
                "kind": "APP_" + kind,
                "status": "conditional",
                "rule_id": "app." + kind.lower(),
                "origin": "automatic",
                "source_id": a["node"],
                "target_id": b["node"],
                "operation": None,
                "evidence_ids": [],
                "evidence_sites": [self.site(a), self.site(b)],
            }
        )

    def add(self, method, path, status, steps, reason=None):
        identity = token(
            repr(
                (
                    method,
                    path,
                    [(s["repository"], s["file"], s["line"], s["kind"], s["label"]) for s in steps],
                )
            )
        )[:24]
        if identity in self.seen:
            return
        self.seen.add(identity)
        self.steps += len(steps)
        if len(self.flows) >= _MAX_FLOWS or self.steps > _MAX_STEPS:
            self.limited = True
            return
        flow = {"id": identity, "method": method, "path": path, "status": status, "steps": steps}
        if reason:
            flow["reason"] = reason
        self.flows.append(flow)

    def containers_for(self, r):
        return [
            c
            for c in self.containers
            if c.get("entry")
            and c["repository"] == r["repository"]
            and r["entry"] in (c.get("app_files") or [c["entry"]])
        ]

    def accepts(self, r, host, port):
        if not host:
            return True
        containers = self.containers_for(r)
        if not containers and any(c["repository"] == r["repository"] for c in self.containers):
            return False
        if host in {token("localhost"), token("127.0.0.1")}:
            if not port:
                return False
            if containers:
                return any(
                    c.get("published") == port
                    and c.get("target") == c.get("port")
                    and c.get("port")
                    for c in containers
                )
            return bool(port and port == r.get("port"))
        if containers:
            return any(
                c.get("service_hash") == host and port and port == c.get("port") for c in containers
            )
        return bool(host == token(r["repository"].lower()) and port and port == r.get("port"))

    def destination(self, route):
        available = self.containers_for(route)
        if len(available) != 1:
            return None, None
        container = available[0]
        matches = self.images.get(container.get("image_hash"), [])
        return container, matches[0] if len(matches) == 1 else None

    def operation(self, repo, row, caller, container=None, placement=None):
        """Explicit configured names and image-bound ECS environment references only."""
        service = row.get("service")
        possible = [key for t in sorted(_TARGETS.get(service, ())) for key in self.by_type[t]]
        engines = {
            "PostgreSQL": {"postgres", "aurora-postgresql"},
            "Redis": {"redis", "valkey"},
            "Valkey": {"valkey", "redis"},
        }
        if service in engines:
            possible = [
                key
                for key in possible
                if self.facts.get(key, {}).get("engine") in {None, *engines[service]}
            ]
        explicit = row.get("target_hash")
        target = None
        if placement and container and row.get("env_hash"):
            variables = (
                self.facts[placement[0]]
                .get("container_env", {})
                .get(container.get("image_hash"), [])
            )
            if len(variables) == 1:
                target = variables[0].get(row["env_hash"])
        matches = [
            key
            for key in possible
            if (key == target and not explicit)
            or (explicit and self.facts.get(key, {}).get("physical_token") == explicit)
        ]
        if row.get("table") and not matches:
            step = table_step(self, repo, row)
            self.link(caller, step, "STORAGE")
            return [step]
        step = self.step(repo, row)
        kind = "SDK" if row["kind"] == "sdk" else "STORAGE"
        self.link(caller, step, kind)
        if len(matches) == 1:
            dest = self.infrastructure(matches[0])
            self.link(step, dest, kind)
            step.update(status="conditional")
            step.pop("reason", None)
            return [step, dest]
        step["reason"] = row.get("reason") or (
            "宛先の候補が複数あります"
            if len(matches) > 1
            else "操作を検出しました。接続先の定義を特定できません"
        )
        step["status"] = "unresolved"
        if not explicit and not target:
            step["candidates"] = possible[:8] if len(possible) <= 8 else []
        return [step]

    def endpoint(self, i):
        r = self.routes[i]
        return self.step(r["repository"], r, "route", r["method"] + " " + r["path"])

    def backend(self, i, prefix):
        self.linked_routes.add(i)
        r = self.routes[i]
        repo = r["repository"]
        first = self.endpoint(i)
        if prefix:
            self.link(prefix[-1], first, "ROUTE" if prefix[-1]["kind"] == "proxy" else "REQUEST")
            first["status"] = "conditional"
        steps = [*prefix, first]
        spec_ids = self.spec_index[r["method"], _shape(r["path"])]
        local = [j for j in spec_ids if _same_app(self.specs[j], r)]
        if local:
            spec_ids = local
        else:
            # Repository-level specifications may describe one app, never prefer
            # a same-named definition under a different app.
            spec_ids = [j for j in spec_ids if not self.specs[j].get("app_root")]
        status = "implementation_only"
        reason = None
        if len(spec_ids) == 1:
            j = spec_ids[0]
            spec = self.specs[j]
            others = [
                k
                for k in self.api_index[r["method"], len(_shape(r["path"]))]
                if _shape(self.routes[k]["path"]) == _shape(r["path"])
                and (not local or _same_app(self.routes[k], r))
            ]
            if len(others) == 1:
                self.matched_specs.add(j)
                status = "matched"
                steps.append(
                    self.step(
                        spec["repository"],
                        spec,
                        "spec",
                        "OpenAPI " + spec["method"] + " " + spec["path"],
                    )
                )
            else:
                reason = "仕様に一致する実装が複数あります"
        elif spec_ids:
            reason = "対応する OpenAPI 定義が複数あります"
        if reason:
            status = "ambiguous"
            self.ambiguous_specs.update(spec_ids)
        container, placement = self.destination(r)
        if container:
            label = "Docker"
            if container.get("port"):
                label += " ・ 待受 " + str(container["port"])
            if container.get("published"):
                label += " ・ 公開 " + str(container["published"])
            c = self.step(
                repo,
                container,
                "container",
                label,
                status="conditional" if not container.get("reason") else "unresolved",
            )
            steps.append(c)
            self.link(first, c, "DEPLOYMENT")
            for site in container.get("sites", []):
                if _loc(repo, site) != _loc(repo, container):
                    steps.append(
                        self.step(
                            repo,
                            site,
                            "container",
                            "起動・配置の根拠",
                            node=c["node"],
                            status="conditional",
                        )
                    )
            if placement:
                target = self.infrastructure(*placement)
                self.link(c, target, "DEPLOYMENT")
                steps.append(target)
            elif not c.get("reason"):
                c.update(status="unresolved", reason="配置先のイメージを一意に特定できません")
        elif self.containers_for(r):
            reason = reason or "同じ起動ファイルを使うコンテナが複数あります"
        positions = []
        for row in r["steps"]:
            source = positions[row["caller"]] if "caller" in row else len(prefix)
            caller = steps[source]
            positions.append(len(steps))
            if row["kind"] in {"sdk", "database"}:
                self.routed.add(_identity(repo, row))
                steps.extend(self.operation(repo, row, caller, container, placement))
            else:
                step = self.step(repo, row)
                self.link(caller, step, "CALL")
                steps.append(step)
            steps[positions[-1]]["caller"] = source
        self.add(r["method"], r["path"], status, steps, reason)

    def frontend(self, call):
        repo = call["repository"]
        steps = [self.step(repo, s) for s in call["steps"]]
        for a, b in pairwise(steps):
            self.link(a, b, "CALL")
        path, method = call["path"], call["method"]
        steps[-1]["label"] += " ・ " + method + " " + (path or "未解決")
        host, port = call["origin"], call["port"]
        reason = "URL を解決できません" if not path else None
        if not reason and not host:
            forwards = [(k, result) for k, rules in self.proxies for result in forward(rules, path)]
            local = [p for p in forwards if p[0] == repo]
            if local:
                forwards = local
            if len(forwards) > 1:
                reason = "nginx の転送先が複数あります"
            elif forwards:
                key, hit = forwards[0]
                path = sanitize_path(hit.get("path") or "")
                host = token(hit["host"].lower()) if hit.get("host") else None
                port = hit.get("port")
                reason = hit.get("reason") or (None if path and host else "転送先が未解決です")
                peer = f"{hit['host']}:{port}" if host and port else ""
                step = self.step(
                    key, hit, "proxy", "nginx → " + peer + (path or "未解決"), reason=reason
                )
                if hit.get("sites"):
                    step["sites"] = hit["sites"]
                self.link(steps[-1], step, "REQUEST")
                steps.append(step)
        steps[0]["label"] = steps[0]["label"] or "/"
        choices = []
        if path and not reason:
            indexes = (
                self.api_index[method, len(_shape(path))]
                if method != "?"
                else range(len(self.routes))
            )
            for i in indexes:
                r = self.routes[i]
                if (
                    not host
                    and (r.get("next") or r.get("app_root") or call.get("app_root"))
                    and not _same_app(call, r)
                ):
                    continue
                if _fits(path, r["path"], uncertain=True) and (
                    host == "dynamic" or self.accepts(r, host, port)
                ):
                    choices.append(i)
        if len(choices) == 1 and not _fits(path, self.routes[choices[0]]["path"]):
            reason = "可変パスが固定の API に一致するか判断できません"
        if len(choices) == 1 and method != "?" and host != "dynamic" and not reason:
            self.backend(choices[0], steps)
            return
        if not reason:
            if len(choices) > 1:
                reason = "接続先の候補が複数あります"
            elif method == "?":
                reason = "HTTP メソッドを特定できません"
            elif host == "dynamic":
                reason = "接続先ホストが動的です"
            else:
                reason = "一致する API または転送先がありません"
        step = steps[-1]
        step.update(status="unresolved", reason=reason)
        if 0 < len(choices) <= 8:
            step["candidates"] = [self.endpoint(i)["node"] for i in choices]
        self.add(
            method,
            call["path"] or "未解決",
            "ambiguous"
            if len(choices) > 1
            else "unmatched"
            if not choices and path
            else "unresolved",
            steps,
            reason,
        )

    def php_flow(self, repo, flow):
        steps = []
        for row in flow:
            storage = row["kind"] == "database"
            step = (
                table_step(self, repo, row)
                if storage
                else self.step(repo, row, status="conditional")
            )
            if row["caller"] is not None:
                step["caller"] = row["caller"]
                source = steps[row["caller"]]
                if row.get("call_line"):
                    source = {**source, "line": row["call_line"]}
                self.link(source, step, "STORAGE" if storage else "CALL")
            steps.append(step)
        root = flow[0]
        if root["kind"] == "page":
            self.add("—", root["file"], "operation", steps)
        else:
            self.add(
                "—",
                root["label"],
                "operation",
                steps,
                "呼び出し元を特定できないためメソッドから表示しています",
            )

    def finish(self, units):
        for call in self.calls:
            if self.limited:
                break
            self.frontend(call)
        for i in range(len(self.routes)):
            if self.limited:
                break
            if i not in self.linked_routes:
                self.backend(i, [])
        for i, s in enumerate(self.specs):
            if self.limited:
                break
            if i in self.matched_specs:
                continue
            step = self.step(s["repository"], s, "spec", "OpenAPI " + s["method"] + " " + s["path"])
            status = "ambiguous" if i in self.ambiguous_specs else "spec_only"
            self.add(s["method"], s["path"], status, [step], "実装と一意に照合できません")
        bound = {
            (op["source"]["file"], op["operation"]) for op in self.graph.get("code_operations", ())
        }
        for row in self.operations:
            if self.limited:
                break
            repo = row["repository"]
            if (
                _identity(repo, row) in self.routed
                or (self.template(repo, row["file"]), row["operation"]) in bound
            ):
                continue
            label = PurePosixPath(row["file"]).name
            if row.get("cli_line"):
                label = "別プロセス候補 ・ " + label
            src = self.step(
                repo,
                {"file": row["file"], "line": row.get("cli_line", row["line"])},
                "function",
                label,
            )
            title = f"{label} ・ {row['label']}" if row.get("cli_line") else row["label"]
            self.add("—", title, "operation", [src, *self.operation(repo, row, src)])
        for unit in units:
            for flow in unit.get("php_flows", ()):
                if self.limited:
                    break
                self.php_flow(unit["report"]["id"], flow)
        if self.limited:
            self.graph["diagnostics"].append({"code": "APPLICATION_LIMIT", "severity": "warning"})
            self.graph["metadata"]["partial"] = True
        touched = set()
        for e in self.graph["edges"]:
            for k in ("source_id", "target_id"):
                src = self.nodes.get(e[k], {}).get("source") or {}
                touched.add(src.get("template"))
        touched.update(o["source"]["file"] for o in self.graph.get("code_operations", ()))
        for unit in units:
            info = unit["report"]
            info["no_connections"] = sum(
                self.template(info["id"], file) not in touched for file in unit.get("sources", ())
            )
        return {
            "version": 1,
            "repositories": list(self.reports.values()),
            "flows": self.flows,
            "technologies": sorted(
                {t for report in self.reports.values() for t in report["technologies"]}
            ),
        }


def assemble(graph, facts, roles):
    units = graph.pop("_applications", [])
    if units:
        site = Assembly(graph, facts, roles, units)
        graph["application"] = site.finish(units)
