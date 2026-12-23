"""Static deployment declarations. No command execution or template rendering."""

import re

import yaml


def mapping(value):
    return value if isinstance(value, dict) else {}


def name_of(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.-]{1,128}", value) else None


def labels(data):
    fields = mapping(data)
    if not fields or not all(isinstance(v, str) for v in fields.values()):
        return set()
    return set(fields.items())


def scan(path, text, vertex, connect, services, workloads):
    if path.suffix.lower() in {".sh", ".ps1"}:
        for num, line in enumerate(text.splitlines(), 1):
            match = re.match(
                r"^\s*(aws\s+[\w-]+\s+[\w-]+|kubectl\s+(?:apply|create|set)|helm\s+(?:install|upgrade)|docker\s+(?:build|push)|(?:Get|Set|New|Update|Write)-[a-z0-9]+)\b",
                line,
                re.IGNORECASE,
            )
            if match:
                shell = vertex(
                    "Script::PowerShell" if path.suffix.lower() == ".ps1" else "Script::Shell",
                    path.name,
                )
                action = vertex("Script::Command", f"{' '.join(match[1].split())} L{num}", num)
                connect(shell, action, "DECLARES")
        return
    if path.name != "Chart.yaml" and not re.search(
        r"(?m)^(?:apiVersion\s*:|\s*-\s+hosts\s*:)", text
    ):
        return
    if "{{" in text and "templates" in path.parts:
        return
    for doc in yaml.load_all(text, Loader=yaml.BaseLoader):
        if isinstance(doc, list):
            for index, play in enumerate(doc):
                if "hosts" not in mapping(play):
                    continue
                ident = vertex("Ansible::Play", f"Play {index + 1}")
                for item in play.get("roles") or []:
                    role = name_of(mapping(item).get("role") if isinstance(item, dict) else item)
                    if role:
                        connect(ident, vertex("Ansible::Role", role), "ROLE")
            continue
        if not isinstance(doc, dict):
            continue
        if path.name == "Chart.yaml" and (chart := name_of(doc.get("name"))):
            ident = vertex("Helm::Chart", chart)
            for dep in doc.get("dependencies") or []:
                dep_name = name_of(mapping(dep).get("name"))
                if dep_name:
                    connect(ident, vertex("Helm::Dependency", dep_name), "CHART")
            continue
        if not doc.get("apiVersion"):
            continue
        kind = doc.get("kind")
        meta = mapping(doc.get("metadata"))
        name = name_of(meta.get("name"))
        ns = name_of(meta.get("namespace", "default"))
        if (
            not name
            or not ns
            or kind
            not in (
                "Deployment",
                "Service",
                "DaemonSet",
                "StatefulSet",
                "Pod",
                "Job",
                "Ingress",
                "CronJob",
            )
        ):
            continue
        ident = vertex("Kubernetes::" + kind, ns + "/" + name)
        spec = mapping(doc.get("spec"))
        if kind == "Service":
            sel = labels(spec.get("selector"))
            if sel:
                services.append((ident, ns, sel))
        else:
            pod = meta if kind == "Pod" else mapping(mapping(spec.get("template")).get("metadata"))
            if found := labels(pod.get("labels")):
                workloads.append((ident, ns, found))
