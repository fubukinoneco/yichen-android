"""Build and verify the separate GPL Samsung Notes executable and its matching source."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import tarfile
import tomllib
import urllib.request
from uuid import uuid4
import zipfile


ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache/journal-sdocx"
PACKAGE = CACHE / "package"
SOURCE_ROOT = "sdocx-sdocx-cli-v1.0.1"
UPSTREAM = "sdocx-cli-1.0.1-source.zip"
UPSTREAM_SHA = "0445861f257cad676a09184e66add1f7978b33d362a96142ca92db29f76d797e"
REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"
BIN = "yichen-journal-sdocx"
LIB = "libyichen_journal_sdocx.so"
ASSET = "third_party/journal_sdocx"
ASSET_FILES = ("LICENSE", "BUILD.md", "source.zip", "distribution.json")
ABIS = {"arm64-v8a": ("aarch64-linux-android", 183), "x86_64": ("x86_64-linux-android", 62)}
SYSTEM = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libz.so", "libandroid.so"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def require(valid: bool, message: str) -> None:
    if not valid:
        raise ValueError(message)


def owned(path: Path) -> Path:
    path = path.absolute()
    require(path.resolve() == path and path.is_relative_to(ROOT), f"output escaped project: {path}")
    return path


def lock_rows(data: bytes) -> list[dict]:
    rows = tomllib.loads(data.decode("utf-8"))["package"]
    require(len(rows) <= 250, "unexpected dependency lock size")
    return rows


def crate_name(row: dict) -> str:
    name, version = row["name"], row["version"]
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", name) is not None and
            re.fullmatch(r"[0-9a-zA-Z.+-]+", version) is not None and
            row.get("source") == REGISTRY and re.fullmatch(r"[a-f0-9]{64}", row.get("checksum", "")) is not None,
            "unsupported dependency pin")
    return f"{name}-{version}.crate"


def dependency_candidates(rows: list[dict]) -> dict[str, dict]:
    def resolve(spec: str) -> dict:
        fields = spec.split()
        matches = [row for row in rows if row["name"] == fields[0] and
                   (len(fields) == 1 or row["version"] == fields[1])]
        require(len(matches) == 1, f"ambiguous source lock dependency: {spec}")
        return matches[0]

    pending = [resolve(spec) for spec in ("sdocx", "resvg 0.47.0", "roxmltree 0.21.1", "serde_json")]
    seen = set()
    crates = {}
    while pending:
        row = pending.pop()
        key = row["name"], row["version"]
        if key in seen:
            continue
        seen.add(key)
        if row.get("source"):
            crates[crate_name(row)] = row
        pending.extend(resolve(spec) for spec in row.get("dependencies", ()))
    return crates


def selected_crates(lock: bytes, pinned: dict[str, dict]) -> dict[str, dict]:
    rows = lock_rows(lock)
    local = {row["name"] for row in rows if "source" not in row}
    require(local == {BIN, "sdocx"}, "unexpected local dependency in Android lock")
    selected = {crate_name(row): row for row in rows if "source" in row}
    for name, row in selected.items():
        require(name in pinned and row["checksum"] == pinned[name]["checksum"], f"unpinned Android dependency: {name}")
    return selected


def member_path(name: str, prefix: str) -> PurePosixPath:
    path = PurePosixPath(name)
    require(not path.is_absolute() and path.parts and path.parts[0] == prefix and
            all(part not in (".", "..") and "\\" not in part and ":" not in part for part in path.parts),
            f"unexpected archive member: {name}")
    return path


def unpack_upstream(data: bytes, stage: Path) -> tuple[bytes, bytes]:
    require(sha(data) == UPSTREAM_SHA, "pinned Samsung source archive mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        require(sum(member.file_size for member in archive.infolist()) < 64 * 1024 * 1024, "upstream extraction budget")
        seen = set()
        for item in archive.infolist():
            relative = member_path(item.filename, SOURCE_ROOT)
            # The published ZIP also contains repository symlinks not used to build the adapter.
            # Do not materialize those links; the unmodified ZIP is in the source distribution.
            if stat.S_ISLNK(item.external_attr >> 16):
                require("crates/sdocx/" not in item.filename, "symlink inside the compiled upstream crate")
                continue
            require(str(relative).lower() not in seen, "duplicate upstream archive path")
            seen.add(str(relative).lower())
            dest = owned((stage / "upstream").joinpath(*relative.parts))
            if item.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as output, archive.open(item) as source:
                    shutil.copyfileobj(source, output)
        return archive.read(f"{SOURCE_ROOT}/Cargo.lock"), archive.read(f"{SOURCE_ROOT}/LICENSE")


def cached_crate(name: str, row: dict, stage: Path, incoming: Path, fetch: bool, *, unpack: bool = True) -> None:
    seed = CACHE / "crates" / name
    digest = row["checksum"]
    if not seed.exists():
        archive = incoming / name
        if archive.is_file():
            data = archive.read_bytes()
        elif fetch:
            url = f"https://static.crates.io/crates/{row['name']}/{name}"
            with urllib.request.urlopen(url, timeout=60) as remote:
                data = remote.read(32 * 1024 * 1024 + 1)
        else:
            raise FileNotFoundError(f"Missing {name}; use supplied source crates or --fetch-missing")
        require(len(data) <= 32 * 1024 * 1024 and sha(data) == digest, f"crate archive pin mismatch: {name}")
        owned(seed).write_bytes(data)
    else:
        data = seed.read_bytes()
        require(sha(data) == digest, f"cached crate archive pin mismatch: {name}")

    if not unpack:
        return
    prefix = name.removesuffix(".crate")
    folder = stage / "registry"
    checksums = {}
    unpacked = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for item in archive:
            relative = member_path(item.name, prefix)
            dest = owned(folder.joinpath(*relative.parts))
            if item.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            require(item.isfile() and item.size <= 48 * 1024 * 1024 and len(relative.parts) >= 2,
                    f"unsupported crate member: {item.name}")
            unpacked += item.size
            require(unpacked <= 96 * 1024 * 1024, f"crate extraction budget: {name}")
            require(relative.name != ".cargo-checksum.json", "crate must not override generated checksum")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as source, dest.open("xb") as output:
                content = source.read()
                output.write(content)
            checksums[PurePosixPath(*relative.parts[1:]).as_posix()] = sha(content)
    (folder / prefix / ".cargo-checksum.json").write_text(
        json.dumps({"package": digest, "files": checksums}, separators=(",", ":")), encoding="utf-8"
    )


def pie_info(data: bytes, abi: str) -> dict:
    require(len(data) in range(64, 32 * 1024 * 1024) and data[:6] == b"\x7fELF\x02\x01", "expected ELF64")
    header = struct.unpack_from("<16sHHIQQQIHHHHHH", data)
    typ, machine, entry, offset, stride, count = header[1], header[2], header[4], header[5], header[9], header[10]
    require(typ == 3 and machine == ABIS[abi][1] and entry > 0 and stride == 56 and
            1 <= count <= 64 and offset + stride * count <= len(data), f"not an Android {abi} PIE")
    segments = [struct.unpack_from("<IIQQQQQQ", data, offset + pos * stride) for pos in range(count)]
    require(all(s[2] + s[5] <= len(data) for s in segments), "invalid ELF segment bounds")
    loads = [s for s in segments if s[0] == 1]
    require(loads and all(s[7] >= 16384 and s[2] % s[7] == s[3] % s[7] for s in loads), "PIE load alignment")
    require(any(s[1] & 1 and s[3] <= entry < s[3] + s[5] for s in loads), "PIE entry point is not executable")
    interpreters = [data[s[2]:s[2] + s[5]] for s in segments if s[0] == 3]
    require(interpreters == [b"/system/bin/linker64\x00"], "PIE must use the Android dynamic linker")
    return {"sha256": sha(data), "bytes": len(data), "interpreter": "/system/bin/linker64", "elf16KbLoadAligned": True}


def inspect_apk(apk: zipfile.ZipFile, abi: str, native: dict) -> dict:
    expected = f"lib/{abi}/{LIB}"
    require([f.filename for f in apk.infolist() if f.filename.rsplit("/", 1)[-1] == LIB] == [expected],
            "missing or duplicate packaged Samsung PIE")
    entry = apk.getinfo(expected)
    require(entry.compress_type == zipfile.ZIP_DEFLATED, "PIE must be packaged for installer extraction")
    info = pie_info(apk.read(entry), abi)
    require(native["androidApiNote"] == 34 and set(native["needed"]) <= SYSTEM,
            "PIE Android API or system-only dependency contract")
    contents = {}
    for name in ASSET_FILES:
        path = f"assets/{ASSET}/{name}"
        require(apk.namelist().count(path) == 1, f"missing or duplicate source distribution asset: {name}")
        contents[name] = apk.read(path)
    receipt = json.loads(contents["distribution.json"])
    source = contents["source.zip"]
    source_hash = sha(source)
    require(len(source) <= 96 * 1024 * 1024 and receipt["schema_version"] == 1 and
            receipt["binary"] == LIB and receipt["source_sha256"] == source_hash and
            receipt["upstream_sha256"] == UPSTREAM_SHA and receipt["abis"][abi] == info,
            "Samsung source distribution or executable digest mismatch")
    with zipfile.ZipFile(io.BytesIO(source)) as package:
        names = package.namelist()
        required = {"LICENSE", "BUILD.md", "adapter/Cargo.toml", "adapter/Cargo.lock", "adapter/src/main.rs",
                    f"upstream/{UPSTREAM}", "scripts/journal_sdocx_dist.py"}
        require(required <= set(names) and len(names) == len(set(names)), "missing corresponding source/build files")
        upstream = package.read(f"upstream/{UPSTREAM}")
        require(sha(upstream) == UPSTREAM_SHA and package.read("LICENSE") == contents["LICENSE"] and
                package.read("BUILD.md") == contents["BUILD.md"], "source and license mismatch")
        with zipfile.ZipFile(io.BytesIO(upstream)) as original:
            lock = original.read(f"{SOURCE_ROOT}/Cargo.lock")
            require(original.read(f"{SOURCE_ROOT}/LICENSE") == contents["LICENSE"], "upstream license mismatch")
        crates = selected_crates(package.read("adapter/Cargo.lock"), dependency_candidates(lock_rows(lock)))
        require({name for name in names if name.startswith("crates/")} == {f"crates/{name}" for name in crates},
                "corresponding registry crate source closure incomplete")
        for name, row in crates.items():
            require(sha(package.read(f"crates/{name}")) == row["checksum"], f"corresponding source crate hash: {name}")
        require(receipt["adapter_lock_sha256"] == sha(package.read("adapter/Cargo.lock")), "adapter lock hash mismatch")
        sources = {name.removeprefix("adapter/"): sha(package.read(name))
                   for name in names if name.startswith("adapter/") and name != "adapter/Cargo.lock"}
        require(receipt["adapter_sources"] == sources, "adapter source hash mismatch")
    return {"verified": True, "abi": abi, "executable_sha256": info["sha256"], "source_sha256": source_hash,
            "source_crates": len(crates), "installerExtractionExpected": True, "deviceExecutionVerified": False}


def run_cargo(cargo: Path, env: dict, stage: Path, task: str, *args: str) -> None:
    with (stage / f"{task}.log").open("xb") as log:
        result = subprocess.run([str(cargo), *args], cwd=stage / "adapter", env=env, stdout=log,
                                stderr=subprocess.STDOUT, timeout=1800, check=False)
    require(result.returncode == 0, f"Cargo {task} failed; see {stage / (task + '.log')}")


def zip_entry(package: zipfile.ZipFile, name: str, data: bytes, compress: bool = True) -> None:
    item = zipfile.ZipInfo(name)
    item.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    item.external_attr = 0o100644 << 16
    package.writestr(item, data)


def build(args: argparse.Namespace) -> None:
    stage = owned(CACHE / f"build-{uuid4().hex}")
    for path in (stage, stage / "home", stage / "tmp", stage / "cargo", CACHE / "crates"):
        owned(path).mkdir(parents=True, exist_ok=True)
    print(f"Samsung renderer build: {stage}", flush=True)
    origin = args.upstream_zip or ROOT / "upstream" / UPSTREAM
    require(origin.is_file(), "give --upstream-zip pointing to the pinned sdocx-cli 1.0.1 source archive")
    upstream = origin.read_bytes()
    src_lock, license_bytes = unpack_upstream(upstream, stage)
    pinned = dependency_candidates(lock_rows(src_lock))
    if args.fetch_only:
        with ThreadPoolExecutor(max_workers=8) as workers:
            list(workers.map(lambda pair: cached_crate(*pair, stage, args.crates or ROOT / "crates",
                                                        args.fetch_missing, unpack=False), sorted(pinned.items())))
        print(f"Cached {len(pinned)} checksum-locked crate archives", flush=True)
        return
    adapter_src = args.adapter or (ROOT / "adapter" if (ROOT / "adapter/Cargo.toml").exists()
                                   else ROOT / "native/journal-sdocx")
    require((adapter_src / "Cargo.toml").is_file(), "missing Samsung renderer adapter")
    adapter = stage / "adapter"
    shutil.copytree(adapter_src / "src", adapter / "src")
    shutil.copyfile(adapter_src / "Cargo.toml", adapter / "Cargo.toml")
    lock = adapter / "Cargo.lock"
    existing = adapter_src / "Cargo.lock"
    lock.write_bytes(existing.read_bytes() if existing.is_file() else src_lock)
    crates = selected_crates(lock.read_bytes(), pinned) if existing.is_file() else pinned
    with ThreadPoolExecutor(max_workers=8) as workers:
        list(workers.map(lambda pair: cached_crate(*pair, stage, args.crates or ROOT / "crates", args.fetch_missing),
                         sorted(crates.items())))
    print(f"Prepared {len(crates)} pinned dependency archives", flush=True)

    cargo = args.toolchain / "bin/cargo.exe"
    rustc = args.toolchain / "bin/rustc.exe"
    llvm = args.ndk / "toolchains/llvm/prebuilt/windows-x86_64/bin"
    compiler = llvm / "clang.exe"
    require(cargo.is_file() and rustc.is_file() and compiler.is_file(), "missing read-only Rust/NDK tools")
    # Never inherit global Cargo configuration, SDK mutation, or an alternate compiler wrapper.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("CARGO_", "RUST", "CC_", "CXX_", "AR_"))}
    env.update(HOME=str(stage / "home"), USERPROFILE=str(stage / "home"), TEMP=str(stage / "tmp"),
               TMP=str(stage / "tmp"), CARGO_HOME=str(stage / "cargo"), CARGO_NET_OFFLINE="true",
               CARGO_TARGET_DIR=str(CACHE / "target"), CARGO_BUILD_JOBS="3", RUSTC=str(rustc),
               PATH=f"{args.toolchain / 'bin'}{os.pathsep}{llvm}{os.pathsep}{os.environ['PATH']}")
    (stage / "cargo/config.toml").write_text(
        '[source.crates-io]\nreplace-with = "locked-crates"\n[source.locked-crates]\ndirectory = ' +
        json.dumps((stage / "registry").as_posix()) + '\n[net]\noffline = true\n', encoding="utf-8"
    )
    if not existing.is_file():
        # Resolve only from the verified upstream versions, then freeze the pruned adapter lock.
        run_cargo(cargo, env, stage, "lock", "metadata", "--format-version=1", "--offline")
    locked_bytes = lock.read_bytes()
    selected = selected_crates(locked_bytes, pinned)
    artifacts = {}
    for abi, (target, _) in ABIS.items():
        require((args.sysroot / "lib/rustlib" / target / "lib").is_dir(), f"missing isolated Rust stdlib: {target}")
        flags = ("--sysroot", str(args.sysroot), f"-Clinker={compiler.as_posix()}",
                 f"-Clink-arg=--target={target}34", "-Clink-arg=-Wl,-z,max-page-size=16384", "-Cstrip=symbols",
                 f"--remap-path-prefix={stage.as_posix()}=/journal-sdocx",
                 f"--remap-path-prefix={CACHE.as_posix()}=/journal-sdocx-cache")
        print(f"Building {abi}", flush=True)
        run_cargo(cargo, dict(env, CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags)), stage, abi, "build", "--bin", BIN,
                  "--target", target, "--release", "--locked", "--offline")
        data = (CACHE / "target" / target / "release" / BIN).read_bytes()
        info = pie_info(data, abi)
        dest = owned(stage / "package/jniLibs" / abi / LIB)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        artifacts[abi] = info

    docs = (ROOT / "BUILD.md" if (ROOT / "BUILD.md").exists() else ROOT / "native/journal-sdocx/BUILD.md").read_bytes()
    adapter_sources = {file.relative_to(adapter).as_posix(): sha(file.read_bytes())
                       for file in sorted(adapter.rglob("*")) if file.is_file() and file != lock}
    assets = owned(stage / "package/assets" / ASSET)
    assets.mkdir(parents=True, exist_ok=True)
    source_path = assets / "source.zip"
    with zipfile.ZipFile(source_path, "x") as package:
        zip_entry(package, "LICENSE", license_bytes)
        zip_entry(package, "BUILD.md", docs)
        zip_entry(package, f"upstream/{UPSTREAM}", upstream, compress=False)
        for file in sorted(adapter.rglob("*")):
            if file.is_file():
                zip_entry(package, "adapter/" + file.relative_to(adapter).as_posix(), file.read_bytes())
        zip_entry(package, "scripts/journal_sdocx_dist.py", Path(__file__).read_bytes())
        for name in sorted(selected):
            zip_entry(package, f"crates/{name}", (CACHE / "crates" / name).read_bytes(), compress=False)
    (assets / "LICENSE").write_bytes(license_bytes)
    (assets / "BUILD.md").write_bytes(docs)
    receipt = {"schema_version": 1, "binary": LIB, "upstream_sha256": UPSTREAM_SHA,
               "adapter_lock_sha256": sha(locked_bytes), "source_sha256": sha(source_path.read_bytes()),
               "adapter_sources": adapter_sources, "abis": artifacts, "source_crates": len(selected),
               "device_execution_verified": False}
    (assets / "distribution.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    items = sorted((stage / "package").rglob("*"), key=lambda f: f.name == "distribution.json")
    for item in items:
        if item.is_file():
            dest = owned(PACKAGE / item.relative_to(stage / "package"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(item, dest)
    print(json.dumps(receipt, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-zip", type=Path)
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--crates", type=Path)
    parser.add_argument("--fetch-missing", action="store_true", help="fetch only checksum-locked public crates")
    parser.add_argument("--fetch-only", action="store_true", help="prepare pinned archives without compiling")
    parser.add_argument("--toolchain", type=Path, help="installed Windows Rust toolchain root")
    parser.add_argument("--ndk", type=Path, help="installed Android NDK r27c root")
    parser.add_argument("--sysroot", type=Path, default=ROOT / ".cache/native-deps/rust-sysroot")
    args = parser.parse_args()
    if not args.fetch_only and (args.toolchain is None or args.ndk is None):
        parser.error("--toolchain and --ndk are required when building")
    build(args)
