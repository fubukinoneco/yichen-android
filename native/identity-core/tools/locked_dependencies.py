"""Read Cargo TOML structurally and restrict resolution to the desktop lock."""

import argparse
import collections
import hashlib
import json
from pathlib import Path
import tomllib


CORE = Path(__file__).resolve().parent.parent


def load(path):
    with path.open("rb") as source:
        return tomllib.load(source)


def key(package):
    return package["name"], package["version"], package.get("source", "")


def workspace_contract():
    original = load(CORE / "upstream-workspace.Cargo.toml")["workspace"]
    standalone = load(CORE / "Cargo.toml")["workspace"]
    if standalone.get("members") != ["upstream"]:
        raise ValueError("Only the unchanged upstream identity crate may be a workspace member")
    for field in ("package", "lints", "resolver"):
        if standalone.get(field) != original.get(field):
            raise ValueError(f"Standalone workspace changed the original {field} contract")
    manifest = load(CORE / "upstream" / "Cargo.toml")
    if manifest["package"]["name"] != "yichen-identity":
        raise ValueError("Unexpected identity package")
    for name, requirement in manifest["dependencies"].items():
        version = requirement if isinstance(requirement, str) else requirement["version"]
        if not version.startswith("="):
            raise ValueError(f"An original direct dependency is not exact-pinned: {name}")
    return original["package"]


def original_closure():
    package_contract = workspace_contract()
    original = load(CORE / "upstream-workspace.Cargo.lock")
    packages = original["package"]
    by_name = collections.defaultdict(list)
    for package in packages:
        by_name[package["name"]].append(package)
    roots = [package for package in packages if package["name"] == "yichen-identity"
             and package["version"] == package_contract["version"] and not package.get("source")]
    if len(roots) != 1:
        raise ValueError("Original lock does not contain one identity root")
    seen = {}
    pending = roots[:]
    while pending:
        package = pending.pop()
        if key(package) in seen:
            continue
        seen[key(package)] = package
        for dependency in package.get("dependencies", []):
            parts = dependency.split()
            candidates = by_name[parts[0]]
            if len(parts) > 1:
                candidates = [item for item in candidates if item["version"] == parts[1]]
            if len(parts) > 2:
                candidates = [item for item in candidates if item.get("source", "") == parts[2].strip("()")]
            if len(candidates) != 1:
                raise ValueError(f"Ambiguous original lock dependency: {dependency}")
            pending.extend(candidates)
    for package in seen.values():
        if package is not roots[0] and package.get("source") != "registry+https://github.com/rust-lang/crates.io-index":
            raise ValueError("Identity closure contains a non-crates.io dependency")
    return original, seen


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("closure", "verify"))
    mode = parser.parse_args().mode
    original, closure = original_closure()
    registry = sorted((item for item in closure.values() if item.get("source")),
                      key=lambda item: (item["name"], item["version"]))
    if mode == "closure":
        result = {"lock_version": original["version"], "closure_packages": len(closure),
                  "registry_packages": registry}
    else:
        current = load(CORE / "Cargo.lock")
        if current["version"] != original["version"]:
            raise ValueError("Standalone lock format differs from the original")
        for package in current["package"]:
            locked = closure.get(key(package))
            if locked is None or package.get("checksum") != locked.get("checksum"):
                raise ValueError(f"Standalone lock introduced or changed {package['name']} {package['version']}")
        result = {"passed": True, "standalone_packages": len(current["package"]),
                  "registry_packages": sum(bool(item.get("source")) for item in current["package"]),
                  "versions_and_checksums_match_original": True,
                  "lock_sha256": hashlib.sha256((CORE / "Cargo.lock").read_bytes()).hexdigest()}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
