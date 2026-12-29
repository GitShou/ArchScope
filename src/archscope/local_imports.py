"""Confine static local import traversal to regular files within the input tree."""

import re


def resolve_local(root, folder, module, extensions):
    from .analysis_cache import observe_input_candidate

    if not re.fullmatch(r"(?:\./)?(?:[\w-]+/)*[\w-]+(?:\.(?:js|ts|php))?", module):
        return None
    base = folder / module
    files = [base] if base.suffix else [base.with_suffix(ext) for ext in extensions]
    for path in files:
        observe_input_candidate(root, path)
    try:
        valid = [p for p in files if p.suffix in extensions and p.is_file()]
        if len(valid) != 1:
            return None
        path = valid[0]
        if (
            path.is_symlink()
            or path.stat().st_size > 1048576
            or not path.resolve().is_relative_to(root)
        ):
            return None
        return path
    except OSError:
        return None
