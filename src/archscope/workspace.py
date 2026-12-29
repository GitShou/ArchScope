"""Resolve independent worktrees under a single explicitly selected local directory."""

from pathlib import Path

from .adapters import ANALYSIS_ERRORS
from .input_files import MAX_FILE_BYTES


class NoAnalysisTargets(ValueError):
    """Auto-discovery found neither an IaC root nor another supported input."""

    def __init__(self, message, report=None, diagnostics=None, coverage=None):
        super().__init__(message)
        self.report = report
        self.iac_diagnostics = diagnostics or []
        self.iac_coverage = coverage

    def user_message(self) -> str:
        """Describe unreadable candidates without echoing paths or parser text."""
        if not self.iac_diagnostics:
            return "解析対象がありません。リポジトリとルートを確認してください。"
        codes = {row["code"] for row in self.iac_diagnostics}
        reasons = {row.get("reason") for row in self.iac_diagnostics}
        hints = ["構成ファイルの候補をすべて確認できず、解析を開始できませんでした。"]
        if "encoding" in reasons:
            hints.append("ファイルの文字コードが UTF-8 か確認してください。")
        if "size" in reasons:
            hints.append(f"1ファイルの容量は {MAX_FILE_BYTES // 1024**2} MiB 以下にしてください。")
        if "link" in reasons:
            hints.append("リンク先は読み込みません。対象の実ファイルを指定してください。")
        if "invalid_template" in reasons:
            hints.append("CloudFormation の Resources とテンプレート形式を確認してください。")
        if "TF_MODULE_UNREACHABLE" in codes:
            hints.append("Terraform のモジュール間に循環参照があります。")
        if "read_error" in reasons or "IAC_SCAN_INCOMPLETE" in codes:
            hints.append("ファイルとフォルダーの読み取り権限を確認してください。")
        if "IAC_OMISSIONS_INCOMPLETE" in codes:
            hints.append(
                "Git の除外記録が不完全です。除外したファイル数とパス長を確認してください。"
            )
        return "".join(hints)


def tag(graph, repo):
    for node in graph["nodes"].values():
        node["repository"] = repo
    for group in ("nodes", "containers", "references", "evidence"):
        for obj in graph[group].values():
            source = obj.get("source")
            if source:
                source["template"] = repo + "/" + source["template"]
    for group in ("candidates", "code_operations"):
        for op in graph.get(group, []):
            source = op.get("source", op)
            if "file" in source:
                source["file"] = repo + "/" + source["file"]
    for diag in graph["diagnostics"]:
        diag["repository"] = repo
    meta = graph["metadata"]
    meta.setdefault("input_formats", {key: "cloudformation" for key in meta["stack_status"]})
    meta["templates"] = [repo + "/" + name for name in meta["templates"]]


def merge(target, part):
    for key in ("nodes", "containers", "references", "evidence"):
        if target[key].keys() & part[key].keys():
            raise ValueError("repository graph collision")
        target[key].update(part[key])
    for key in (
        "edges",
        "diagnostics",
        "memberships",
        "stack_references",
        "code_operations",
        "candidates",
    ):
        if key in part:
            target[key].extend(part[key])
    target.setdefault("_applications", []).extend(part.get("_applications", []))
    if "_source_bindings" in part:
        target.setdefault("_source_bindings", []).extend(part["_source_bindings"])
    for group in ("cfn", "nested_templates"):
        if group in part:
            target.setdefault(group, {}).update(part[group])
    if "network" in part:
        network = target.setdefault("network", {})
        for collection, entries in part["network"].items():
            if isinstance(entries, dict):
                network.setdefault(collection, {}).update(entries)
            else:
                network.setdefault(collection, []).extend(entries)
    meta = target["metadata"]
    if unrecognized := part["metadata"].get("non_templates"):
        meta.setdefault("non_templates", {}).update(unrecognized)
    meta.setdefault("iac_coverage", []).extend(part["metadata"].get("iac_coverage", []))
    if checks := part["metadata"].get("tf_vars_checked"):
        meta.setdefault("tf_vars_checked", {}).update(checks)
    for key in ("roots", "templates"):
        meta[key].extend(part["metadata"][key])
    for key in ("input_formats", "stack_status"):
        meta[key].update(part["metadata"][key])
    for key, num in part["metadata"].get("missing_parameters", {}).items():
        counts = meta.setdefault("missing_parameters", {})
        counts[key] = counts.get(key, 0) + num
    if part["metadata"].get("partial"):
        meta["partial"] = True


def workspace(base: Path, settings, analyze, preview, *, registered=None, source_map=None):
    entries = settings["repositories"]
    if (
        set(settings) - {"project", "environment", "repositories", "cfn_inputs"}
        or not isinstance(entries, list)
        or not entries
    ):
        raise ValueError("repositories")
    sources = {}
    paths: set[Path] = set()
    for item in entries:
        if not isinstance(item, dict) or set(item) - {"id", "path", "roots"}:
            raise ValueError("repository fields")
        name = item.get("id")
        path = item.get("path")
        if (
            not isinstance(name, str)
            or name in sources
            or not isinstance(path, str)
            or not path
            or Path(path).anchor
        ):
            raise ValueError("repository")
        directory = registered[name] if registered is not None else (base / path).resolve()
        if (registered is None and not directory.is_relative_to(base)) or any(
            directory.is_relative_to(p) or p.is_relative_to(directory) for p in paths
        ):
            raise ValueError("external or overlapping repository")
        paths.add(directory)
        sources[name] = (directory, item)
    if source_map is not None:
        source_map.update({key: path for key, (path, _) in sources.items()})
    combined = None
    problems = []
    missing_inputs = []
    skipped_coverage = []
    skipped = []
    for name, (directory, item) in sorted(sources.items()):
        if not directory.is_dir():
            raise ValueError("repository missing")
        cfg = {
            "project": settings.get("project", "local"),
            "environment": settings.get("environment", "dev"),
            "repository": name,
            "cfn_inputs": settings.get("cfn_inputs", {}),
        }
        if "roots" in item:
            cfg["roots"] = item["roots"]
        try:
            graph = analyze(directory, cfg, preview=preview)
        except NoAnalysisTargets as exc:
            if "roots" in item:
                raise ValueError("roots") from exc
            if exc.report:
                skipped.append({"report": exc.report})
            missing_inputs.extend(exc.iac_diagnostics)
            if exc.iac_coverage:
                skipped_coverage.append(exc.iac_coverage)
            problems.append({"severity": "warning", "code": "REPOSITORY_EMPTY", "scope": name})
            continue
        except ANALYSIS_ERRORS as exc:
            missing_inputs.extend(getattr(exc, "iac_diagnostics", []))
            if coverage := getattr(exc, "iac_coverage", None):
                skipped_coverage.append(coverage)
            problems.append(
                {
                    "severity": "warning",
                    "code": "REPOSITORY_SKIPPED",
                    "scope": name,
                    "reason": type(exc).__name__,
                }
            )
            if len(problems) == len(entries):
                raise
            continue
        tag(graph, name)
        if combined is None:
            combined = graph
        else:
            merge(combined, graph)
    if combined is None:
        if all(d["code"] == "REPOSITORY_EMPTY" for d in problems):
            raise NoAnalysisTargets("empty project", diagnostics=missing_inputs)
        raise ValueError("no usable repository")
    combined.setdefault("_applications", []).extend(skipped)
    meta = combined["metadata"]
    meta["scope"].pop("repository")
    meta["repositories"] = sorted(sources)
    if problems:
        combined["diagnostics"].extend(problems)
        combined["diagnostics"].extend(missing_inputs)
        meta.setdefault("iac_coverage", []).extend(skipped_coverage)
        meta["iac_coverage"].sort(key=lambda row: row["repository"])
        meta["partial"] = True
    from .endpoints import correlate

    correlate(combined)
    return combined
