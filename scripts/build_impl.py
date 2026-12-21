#!/usr/bin/env python3
"""Reusable OpenWrt profile builder used locally and by GitHub Actions."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
from html import unescape
from pathlib import Path
from urllib.parse import urljoin, urlparse

ROOT = Path(__file__).resolve().parents[1]
PROFILES_DIR = ROOT / "profiles"
WORK_DIR = ROOT / ".work"
PROFILE_FILES = ("settings", "feeds", "git-packages")
VARIANT_RE = re.compile(r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
RESERVED_VARIANTS = {"all", "base", "vanilla"}
SOURCE_KEYS = ("METHOD", "BUILD_MODE", "REPOSITORY", "REF", "TARGET", "SUBTARGET", "DEVICE")
SOURCE_OPTIONAL_KEYS = ("BASE_REF", "SDK", "SDK_URL", "FEED_NAMES")
IMAGEBUILDER_KEYS = ("METHOD", "IMAGEBUILDER_URL", "DEVICE")
BUILD_MODES = ("release-patched", "selective-source", "full-source")
SDK_MODES = ("auto", "none")
VERBOSITY_MAP = {"normal": None, "verbose": "s", "debug": "sc"}
LOG_CHILD_ENV = "OPENWRT_BUILDER_LOG_CHILD"
RELEASE_REF_RE = re.compile(r"^v?(\d+\.\d+\.\d+)$")
STABLE_BRANCH_RE = re.compile(r"^openwrt-(\d+\.\d+)(?:$|[-.].*)")
OPENWRT_DOWNLOADS = "https://downloads.openwrt.org/releases"
OPENWRT_GIT = "https://github.com/openwrt/openwrt.git"
OPENWRT_TOOLS_IMAGE = "ghcr.io/openwrt/tools"
HOST_TOOLS_COMPAT_PATHS = (
    "tools",
    "toolchain",
    "include/version.mk",
    "include/cmake.mk",
    "include/subdir.mk",
    "scripts/ext-tools.sh",
    "scripts/timestamp.pl",
)
MAKE_VERBOSITY = None
CACHE_DIR = None


class BuilderError(RuntimeError):
    pass


def run(command, *, cwd=None, check=True):
    command = list(command)
    if command and Path(command[0]).name == "make" and MAKE_VERBOSITY:
        command.append(f"V={MAKE_VERBOSITY}")
    print("+", shlex.join(command), flush=True)
    return subprocess.run(command, cwd=cwd, check=check)


def workspace_path(value):
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def run_with_log(log_file):
    log_path = workspace_path(log_file).resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env[LOG_CHILD_ENV] = "1"
    command = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]]
    header = f"Logging build output to: {log_path}\n"
    sys.stdout.write(header)
    sys.stdout.flush()
    with log_path.open("w", encoding="utf-8", buffering=1) as handle:
        handle.write(header)
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            errors="replace",
            env=env,
        )
        try:
            assert process.stdout is not None
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                handle.write(line)
        except KeyboardInterrupt:
            process.terminate()
            process.wait()
            return 130
        return process.wait()


def strip_comment(line):
    return line.split("#", 1)[0].strip()


def resolve_profile(name):
    path = PROFILES_DIR / name
    if not path.is_dir():
        raise BuilderError(f"Profile '{name}' does not exist: {path}")
    return path


def parse_settings(path):
    values = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw)
        if not line:
            continue
        if "=" not in line:
            raise BuilderError(f"{path}:{number}: expected KEY=value")
        key, value = (part.strip() for part in line.split("=", 1))
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key) or not value:
            raise BuilderError(f"{path}:{number}: invalid setting")
        if key in values:
            raise BuilderError(f"{path}:{number}: duplicate key '{key}'")
        values[key] = value

    method = values.get("METHOD")
    if method not in ("source", "imagebuilder"):
        raise BuilderError(f"{path}: METHOD must be source or imagebuilder")

    required = SOURCE_KEYS if method == "source" else IMAGEBUILDER_KEYS
    allowed = set(required) | {"BUILD_BASE", "VARIANTS"}
    if method == "source":
        allowed.update(SOURCE_OPTIONAL_KEYS)
    unknown = set(values) - allowed
    missing = [key for key in required if key not in values]
    if unknown:
        raise BuilderError(f"{path}: unsupported keys: {', '.join(sorted(unknown))}")
    if missing:
        raise BuilderError(f"{path}: missing required keys: {', '.join(missing)}")

    if values.get("BUILD_BASE", "true") not in ("true", "false"):
        raise BuilderError(f"{path}: BUILD_BASE must be true or false")
    if method == "source":
        mode = values["BUILD_MODE"]
        if mode not in BUILD_MODES:
            raise BuilderError(f"{path}: BUILD_MODE must be one of {', '.join(BUILD_MODES)}")
        sdk = values.get("SDK")
        if sdk and sdk not in SDK_MODES:
            raise BuilderError(f"{path}: SDK must be auto or none")
        if sdk and values.get("SDK_URL"):
            raise BuilderError(f"{path}: SDK and SDK_URL are mutually exclusive")
        if mode == "release-patched":
            base_ref = values.get("BASE_REF")
            if not base_ref:
                raise BuilderError(f"{path}: release-patched requires BASE_REF")
            if not RELEASE_REF_RE.fullmatch(base_ref):
                raise BuilderError(f"{path}: BASE_REF must be an exact release tag such as v25.12.5")
        elif values.get("BASE_REF"):
            raise BuilderError(f"{path}: BASE_REF is only valid for release-patched")
    return values


def parse_feed_names(value):
    names = [name for name in re.split(r"[\s,]+", value or "") if name]
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise BuilderError(f"Invalid feed name: {name}")
    return list(dict.fromkeys(names))


def parse_packages(path):
    include, exclude, seen = [], [], set()
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw)
        if not line:
            continue
        excluded = line.startswith("-")
        package = line[1:].strip() if excluded else line
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", package) or package in seen:
            raise BuilderError(f"{path}:{number}: invalid or duplicate package '{line}'")
        seen.add(package)
        (exclude if excluded else include).append(package)
    return include, exclude


def variant_files(profile_dir):
    variants = {}
    if (profile_dir / "packages").exists():
        raise BuilderError(f"{profile_dir}: legacy packages file is not supported; use named .pkg files")
    for path in sorted(profile_dir.glob("*.pkg")):
        name = path.stem
        if path.is_symlink() or not path.is_file() or not VARIANT_RE.fullmatch(name) or name in RESERVED_VARIANTS:
            raise BuilderError(f"{path}: invalid variant file")
        variants[name] = parse_packages(path)
    return variants


def build_plan(profile_dir, settings, override=None):
    available = variant_files(profile_dir)
    value = settings.get("VARIANTS", "")
    names = [name.strip() for name in value.split(",")] if value else []
    if names == ["all"]:
        names = list(available)
        if not names:
            raise BuilderError(f"{profile_dir}: VARIANTS=all but no .pkg files exist")
    if len(names) != len(set(names)) or any(name not in available for name in names):
        raise BuilderError(f"{profile_dir}: invalid or duplicate VARIANTS: {value}")
    plan = ([("base", [], [])] if settings.get("BUILD_BASE", "true") == "true" else [])
    plan.extend((name, *available[name]) for name in names)
    if not plan:
        raise BuilderError(f"{profile_dir}: no builds enabled")
    if override is not None:
        if override == "all":
            return [("base", [], [])] + [(name, *packages) for name, packages in available.items()]
        if override == "base":
            return [("base", [], [])]
        if override not in available:
            raise BuilderError(f"{profile_dir}: unknown variant {override}")
        return [(override, *available[override])]
    return plan


def parse_simple_list(path):
    if not path.is_file():
        return []
    result = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw)
        if not line:
            continue
        if any(char.isspace() for char in line):
            raise BuilderError(f"{path}:{number}: expected one make target per line")
        result.append(line)
    return list(dict.fromkeys(result))


def parse_feeds(path):
    result = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw)
        if not line:
            continue
        if not line.startswith(("src-git ", "src-git-full ", "src-link ", "src-cpy ")):
            raise BuilderError(f"{path}:{number}: unsupported feed line")
        result.append(line)
    return result


def parse_git_packages(path):
    result = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = strip_comment(raw)
        if not line:
            continue
        parts = shlex.split(line)
        if not 1 <= len(parts) <= 3:
            raise BuilderError(f"{path}:{number}: expected REPOSITORY [REF] [PATH]")
        repo = parts[0]
        ref = None if len(parts) < 2 or parts[1] == "-" else parts[1]
        subpath = "." if len(parts) < 3 else parts[2]
        if "://" not in repo and not repo.startswith("git@"):
            raise BuilderError(f"{path}:{number}: invalid Git repository '{repo}'")
        if subpath.startswith("/") or ".." in Path(subpath).parts:
            raise BuilderError(f"{path}:{number}: PATH must stay inside the repository")
        result.append((repo, ref, subpath))
    return result


def validate_profile_dir(profile_dir):
    missing = [name for name in PROFILE_FILES if not (profile_dir / name).is_file()]
    if missing:
        raise BuilderError(f"{profile_dir}: missing files: {', '.join(missing)}")
    settings = parse_settings(profile_dir / "settings")
    build_plan(profile_dir, settings)
    if settings["METHOD"] == "source":
        parse_feed_names(settings.get("FEED_NAMES"))
        parse_feeds(profile_dir / "feeds")
        parse_git_packages(profile_dir / "git-packages")
        if settings["BUILD_MODE"] == "release-patched" and not parse_simple_list(profile_dir / "source-build-targets"):
            raise BuilderError(f"{profile_dir}: release-patched requires source-build-targets")


def validate_all():
    profiles = sorted(path for path in PROFILES_DIR.iterdir() if path.is_dir())
    if not profiles:
        raise BuilderError("No profiles found")
    for profile in profiles:
        validate_profile_dir(profile)
        print(f"OK: {profile.name}")


def clone_ref(repository, ref, destination, *, preserve_history=False):
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    run(["git", "clone", "--filter=blob:none", "--no-checkout", repository, str(destination)])
    fetch = ["git", "fetch"]
    if not preserve_history:
        fetch += ["--depth", "1"]
    fetch += ["origin", ref]
    run(fetch, cwd=destination)
    run(["git", "checkout", "--detach", "FETCH_HEAD"], cwd=destination)


def validate_release_base(source_dir, base_ref):
    run(["git", "fetch", "--filter=blob:none", OPENWRT_GIT, base_ref], cwd=source_dir)
    base_commit = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], cwd=source_dir, text=True).strip()
    result = run(["git", "merge-base", "--is-ancestor", base_commit, "HEAD"], cwd=source_dir, check=False)
    if result.returncode:
        raise BuilderError(f"Custom REF is not based on official OpenWrt BASE_REF={base_ref}")
    return base_commit


def add_feeds(source_dir, feeds):
    if feeds:
        with (source_dir / "feeds.conf.default").open("a", encoding="utf-8") as handle:
            handle.write("\n# Added by openwrt-builder\n" + "\n".join(feeds) + "\n")


def update_feeds(source_dir, names):
    run(["./scripts/feeds", "update", *(names or ["-a"])], cwd=source_dir)


def install_feed_packages(source_dir, include, git_packages, *, full, feed_names):
    if full:
        if feed_names:
            for feed in feed_names:
                run(["./scripts/feeds", "install", "-a", "-p", feed], cwd=source_dir)
        else:
            run(["./scripts/feeds", "install", "-a"], cwd=source_dir)
    elif git_packages:
        run(["./scripts/feeds", "install", "-a"], cwd=source_dir)
    elif include:
        run(["./scripts/feeds", "install", *include], cwd=source_dir)


def repository_name(repository):
    path = urlparse(repository).path if "://" in repository else repository
    name = Path(path.rstrip("/")).name
    return name[:-4] if name.endswith(".git") else name


def install_git_packages(source_dir, entries):
    if not entries:
        return
    root = source_dir / "package" / "openwrt-builder"
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="openwrt-builder-") as temp_dir:
        for index, (repo, ref, subpath) in enumerate(entries):
            checkout = Path(temp_dir) / str(index)
            clone_ref(repo, ref or "HEAD", checkout)
            source = (checkout / subpath).resolve()
            if not source.is_dir():
                raise BuilderError(f"Git package directory does not exist: {repo} {subpath}")
            name = source.name if subpath != "." else repository_name(repo)
            shutil.copytree(source, root / name, ignore=shutil.ignore_patterns(".git"))


def cache_archive_path(url):
    if not CACHE_DIR:
        return None
    basename = Path(urlparse(url).path).name or "download.tar.zst"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]
    return CACHE_DIR / "archives" / digest / basename


def download_archive(url, destination, filename, label):
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    cached = cache_archive_path(url) if "/snapshots/" not in urlparse(url).path else None
    archive = cached or (destination / filename)
    archive.parent.mkdir(parents=True, exist_ok=True)
    extracted = destination / "extract"
    for attempt in range(1, 4):
        temporary = None
        try:
            if cached and cached.is_file() and cached.stat().st_size:
                candidate = cached
                print(f"Cache hit for {label}: {archive}", flush=True)
            else:
                fd, name = tempfile.mkstemp(prefix=archive.name + ".", suffix=".part", dir=archive.parent)
                os.close(fd)
                temporary = Path(name)
                print(f"Downloading {label} (attempt {attempt}/3): {url}", flush=True)
                with urllib.request.urlopen(url, timeout=120) as response, temporary.open("wb") as handle:
                    shutil.copyfileobj(response, handle)
                    expected = response.headers.get("Content-Length")
                if not temporary.stat().st_size or (expected is not None and temporary.stat().st_size != int(expected)):
                    raise BuilderError(f"Incomplete download for {label}")
                candidate = temporary
            extracted.mkdir()
            # Successful extraction validates the archive before publishing it.
            run(["tar", "--zstd", "-xf", str(candidate), "-C", str(extracted)])
            if temporary is not None:
                temporary.replace(archive)
                if cached:
                    print(f"Cached validated {label}: {archive}", flush=True)
            return extracted
        except (OSError, ValueError, BuilderError, subprocess.CalledProcessError, http.client.HTTPException) as exc:
            if temporary is None and cached:
                cached.unlink(missing_ok=True)
            shutil.rmtree(extracted, ignore_errors=True)
            print(f"{label} attempt {attempt}/3 failed: {exc}", flush=True)
            if attempt == 3:
                raise BuilderError(f"Unable to download and extract {label} after 3 attempts") from exc
            time.sleep(2 ** attempt)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def exact_release(ref):
    match = RELEASE_REF_RE.fullmatch(ref)
    return match.group(1) if match else None


def openwrt_tools_tag(ref):
    release = exact_release(ref)
    if release:
        major_minor = ".".join(release.split(".")[:2])
        return f"openwrt-{major_minor}"
    match = STABLE_BRANCH_RE.fullmatch(ref)
    if match:
        return f"openwrt-{match.group(1)}"
    if ref in ("main", "master", "HEAD"):
        return "latest"
    return None


def is_official_openwrt_repository(repository):
    path = urlparse(repository).path if "://" in repository else repository
    normalized = path.rstrip("/")
    if normalized.endswith(".git"):
        normalized = normalized[:-4]
    return normalized.lower().endswith("/openwrt/openwrt")


def changed_host_tools_inputs(source_dir, base_commit):
    output = subprocess.check_output(
        ["git", "diff", "--name-only", f"{base_commit}..HEAD", "--", *HOST_TOOLS_COMPAT_PATHS],
        cwd=source_dir,
        text=True,
    )
    return [line for line in output.splitlines() if line]


def resolve_prebuilt_tools(settings, source_dir, ref, base_commit):
    if settings["BUILD_MODE"] == "release-patched":
        tag = openwrt_tools_tag(settings["BASE_REF"])
        if not tag:
            return None, "base-ref-has-no-official-tools-family"
        changed = changed_host_tools_inputs(source_dir, base_commit)
        if changed:
            print(
                "OpenWrt prebuilt host tools disabled because the custom source changes "
                + ", ".join(changed),
                flush=True,
            )
            return None, "custom-source-modifies-host-tools"
        return f"{OPENWRT_TOOLS_IMAGE}:{tag}", "compatible-with-base-ref"

    if not is_official_openwrt_repository(settings["REPOSITORY"]):
        return None, "custom-repository-without-base-ref"
    tag = openwrt_tools_tag(ref)
    if not tag:
        return None, "ref-has-no-official-tools-family"
    return f"{OPENWRT_TOOLS_IMAGE}:{tag}", "official-ref"


def unpack_prebuilt_tools(profile_name, image):
    destination = WORK_DIR / profile_name / "prebuilt-tools"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    oci_dir = destination / "oci"
    bundle_dir = destination / "bundle"

    copy_result = run(
        [
            "skopeo",
            "copy",
            "--override-os",
            "linux",
            "--override-arch",
            "amd64",
            f"docker://{image}",
            f"oci:{oci_dir}:tools",
        ],
        check=False,
    )
    if copy_result.returncode:
        print(f"NOTE: could not pull {image}; OpenWrt will build host tools from source.", flush=True)
        shutil.rmtree(destination, ignore_errors=True)
        return None

    unpack_result = run(
        ["umoci", "unpack", "--rootless", "--image", f"{oci_dir}:tools", str(bundle_dir)],
        check=False,
    )
    if unpack_result.returncode:
        print(f"NOTE: could not unpack {image}; OpenWrt will build host tools from source.", flush=True)
        shutil.rmtree(destination, ignore_errors=True)
        return None

    prebuilt = bundle_dir / "rootfs" / "prebuilt_tools"
    if not (prebuilt / "staging_dir" / "host").is_dir() or not (prebuilt / "build_dir" / "host").is_dir():
        print(f"NOTE: {image} does not contain the expected /prebuilt_tools tree; using source host tools.", flush=True)
        shutil.rmtree(destination, ignore_errors=True)
        return None
    return prebuilt


def install_prebuilt_tools(source_dir, prebuilt_root):
    staging_dir = source_dir / "staging_dir"
    build_dir = source_dir / "build_dir"
    staging_dir.mkdir(exist_ok=True)
    build_dir.mkdir(exist_ok=True)
    for destination, target in (
        (staging_dir / "host", prebuilt_root / "staging_dir" / "host"),
        (build_dir / "host", prebuilt_root / "build_dir" / "host"),
    ):
        if destination.is_symlink() or destination.is_file():
            destination.unlink()
        elif destination.exists():
            shutil.rmtree(destination)
        destination.symlink_to(target, target_is_directory=True)
    run(["./scripts/ext-tools.sh", "--refresh"], cwd=source_dir)


def prepare_prebuilt_tools(profile_name, settings, source_dir, ref, base_commit):
    image, reason = resolve_prebuilt_tools(settings, source_dir, ref, base_commit)
    if not image:
        print(f"OpenWrt prebuilt host tools: unavailable ({reason}); using source host tools.", flush=True)
        return None, reason
    print(f"OpenWrt prebuilt host tools: {image} ({reason})", flush=True)
    prebuilt = unpack_prebuilt_tools(profile_name, image)
    if not prebuilt:
        return None, "image-unavailable"
    install_prebuilt_tools(source_dir, prebuilt)
    return image, reason


def resolve_official_artifact(release, target, subtarget, artifact):
    base_url = f"{OPENWRT_DOWNLOADS}/{release}/targets/{target}/{subtarget}/"
    print(f"Resolving official OpenWrt {artifact}: {base_url}", flush=True)
    try:
        with urllib.request.urlopen(base_url) as response:
            listing = response.read().decode("utf-8")
    except OSError as exc:
        raise BuilderError(f"Could not read OpenWrt downloads directory: {base_url}") from exc

    release_re, target_re, subtarget_re = map(re.escape, (release, target, subtarget))
    if artifact == "sdk":
        pattern = rf'href="([^"]*openwrt-sdk-{release_re}-{target_re}-{subtarget_re}_[^"]+\.Linux-x86_64\.tar\.zst)"'
    elif artifact == "imagebuilder":
        pattern = rf'href="([^"]*openwrt-imagebuilder-{release_re}-{target_re}-{subtarget_re}\.Linux-x86_64\.tar\.zst)"'
    else:
        raise BuilderError(f"Unsupported official artifact: {artifact}")
    matches = list(dict.fromkeys(unescape(value) for value in re.findall(pattern, listing)))
    if len(matches) != 1:
        raise BuilderError(f"Expected one {artifact} for {release}/{target}/{subtarget}, found {len(matches)}")
    return urljoin(base_url, matches[0])


def resolve_sdk(settings):
    if settings.get("SDK_URL"):
        return settings["SDK_URL"], "url"
    sdk_mode = settings.get("SDK", "auto")
    if sdk_mode == "none":
        return None, "none"
    release_ref = settings["BASE_REF"] if settings["BUILD_MODE"] == "release-patched" else settings["REF"]
    release = exact_release(release_ref)
    if not release:
        print(f"SDK=auto: '{release_ref}' is not an exact release tag; using source toolchain.", flush=True)
        return None, "auto-unavailable"
    return resolve_official_artifact(release, settings["TARGET"], settings["SUBTARGET"], "sdk"), "auto"


def download_sdk(url, destination):
    extracted = download_archive(url, destination, "sdk.tar.zst", "OpenWrt SDK")
    roots = [path for path in extracted.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise BuilderError("Could not determine SDK directory")
    return roots[0]


def build_state(source_dir):
    helper = source_dir / ".owb.mk"
    helper.write_text("owb:\n\t@printf 'HOST=%s\\n' '$(STAGING_DIR_HOST)'\n\t@printf 'TOOLCHAIN=%s\\n' '$(TOOLCHAIN_DIR)'\n\t@printf 'TOOLS_STAMP=%s\\n' '$(tools/stamp-compile)'\n\t@printf 'TOOLCHAIN_STAMP=%s\\n' '$(toolchain/stamp-compile)'\n", encoding="utf-8")
    try:
        output = subprocess.check_output(["make", "-s", "OPENWRT_BUILD=1", "-f", "Makefile", "-f", helper.name, "owb"], cwd=source_dir, text=True)
    finally:
        helper.unlink(missing_ok=True)
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    return tuple(Path(values[key]).resolve() for key in ("HOST", "TOOLCHAIN", "TOOLS_STAMP", "TOOLCHAIN_STAMP"))


def replace_tree(source, destination):
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination, symlinks=True)


def install_sdk_state(source_dir, sdk_root, *, include_host_tools=True):
    host, toolchain, tools_stamp, toolchain_stamp = build_state(source_dir)
    sdk_toolchains = list((sdk_root / "staging_dir").glob("toolchain-*"))
    if len(sdk_toolchains) != 1 or sdk_toolchains[0].name != toolchain.name:
        raise BuilderError("SDK toolchain does not match the source build")
    if include_host_tools:
        replace_tree(sdk_root / "staging_dir" / "host", host)
    replace_tree(sdk_toolchains[0], toolchain)
    (toolchain / "stamp").mkdir(parents=True, exist_ok=True)
    (toolchain / "stamp" / ".gcc_final_installed").touch()
    if include_host_tools:
        tools_stamp.parent.mkdir(parents=True, exist_ok=True)
        tools_stamp.touch()
    toolchain_stamp.parent.mkdir(parents=True, exist_ok=True)
    toolchain_stamp.touch()


def write_config(source_dir, settings, include, exclude, *, full=False, imagebuilder=False):
    target, subtarget, device = settings["TARGET"], settings["SUBTARGET"], settings["DEVICE"]
    lines = [f"CONFIG_TARGET_{target}=y", f"CONFIG_TARGET_{target}_{subtarget}=y", f"CONFIG_TARGET_{target}_{subtarget}_DEVICE_{device}=y"]
    if full:
        lines += ["CONFIG_ALL=y", "CONFIG_ALL_KMODS=y", "CONFIG_ALL_NONSHARED=y"]
    if imagebuilder:
        lines.append("CONFIG_IB=y")
    lines += [f"CONFIG_PACKAGE_{package}=y" for package in include]
    lines += [f"CONFIG_PACKAGE_{package}=n" for package in exclude]
    (source_dir / ".config").write_text("\n".join(lines) + "\n", encoding="utf-8")


def selected_package_names(source_dir):
    packages = []
    for raw in (source_dir / ".config").read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"CONFIG_PACKAGE_([^=]+)=y", raw.strip())
        if match:
            packages.append(match.group(1))
    return list(dict.fromkeys(packages))


def package_metadata(source_dir):
    metadata = source_dir / "tmp" / ".packageinfo"
    if not metadata.is_file():
        run(["make", "prepare-tmpinfo"], cwd=source_dir)
    if not metadata.is_file():
        raise BuilderError("OpenWrt package metadata is missing after defconfig")
    return metadata


def resolve_selected_packages_for_targets(source_dir, targets):
    wanted_targets = set(targets)
    selected = set(selected_package_names(source_dir))
    packages = []
    current_target = None
    for raw in package_metadata(source_dir).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("Source-Makefile:"):
            makefile = line.split(":", 1)[1].strip()
            current_target = f"{makefile[:-len('/Makefile')]}/compile" if makefile.endswith("/Makefile") else None
        elif line.startswith("Package:") and current_target in wanted_targets:
            package = line.split(":", 1)[1].strip()
            if package in selected and package not in packages:
                packages.append(package)
    return packages


def normalize_package_dependency(token):
    token = token.strip()
    if not token or token.startswith("@"):
        return None
    token = token.lstrip("+")
    if ":" in token:
        token = token.rsplit(":", 1)[1]
    token = token.split("(", 1)[0].strip()
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", token):
        return token
    return None


def package_build_metadata(source_dir):
    records = {}
    current_target = None
    current_package = None
    for raw in package_metadata(source_dir).read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("Source-Makefile:"):
            makefile = line.split(":", 1)[1].strip()
            current_target = (
                f"{makefile[:-len('/Makefile')]}/compile"
                if makefile.endswith("/Makefile")
                else None
            )
            current_package = None
        elif line.startswith("Package:"):
            current_package = line.split(":", 1)[1].strip()
            records[current_package] = {"target": current_target, "depends": []}
        elif line.startswith("Depends:") and current_package:
            dependencies = []
            for token in line.split(":", 1)[1].split():
                package = normalize_package_dependency(token)
                if package and package not in dependencies:
                    dependencies.append(package)
            records[current_package]["depends"] = dependencies
    return records


def resolve_external_kmod_prerequisites(source_dir, root_packages, explicit_targets):
    records = package_build_metadata(source_dir)
    explicit_targets = set(explicit_targets)
    queue = list(root_packages)
    seen = set(queue)
    prerequisites = {}

    while queue:
        package = queue.pop(0)
        record = records.get(package)
        if not record:
            continue
        for dependency in record["depends"]:
            if not dependency.startswith("kmod-") or dependency in seen:
                continue
            seen.add(dependency)
            queue.append(dependency)
            dependency_record = records.get(dependency)
            if not dependency_record:
                continue
            target = dependency_record["target"]
            if target and target not in explicit_targets:
                packages = prerequisites.setdefault(target, [])
                if dependency not in packages:
                    packages.append(dependency)
    return prerequisites


def compile_package_prerequisites(source_dir, prerequisites, jobs):
    if not prerequisites:
        return
    records = package_build_metadata(source_dir)
    selected = set(selected_package_names(source_dir))
    for target, required_packages in prerequisites.items():
        required = set(required_packages)
        selected_from_target = [
            package
            for package, record in records.items()
            if record["target"] == target and package in selected
        ]
        overrides = [
            f"CONFIG_PACKAGE_{package}=n"
            for package in selected_from_target
            if package not in required
        ]
        overrides.extend(
            f"CONFIG_PACKAGE_{package}=y" for package in required_packages
        )
        print(
            f"Preparing kernel package prerequisites from {target}: "
            + ", ".join(required_packages),
            flush=True,
        )
        run(
            ["make", target, *overrides, "NO_DEPS=1", f"-j{jobs}"],
            cwd=source_dir,
        )


def target_image_directory(source_dir, settings):
    target = settings["TARGET"]
    candidates = (
        source_dir / "target" / "linux" / "feeds" / target / "image",
        source_dir / "target" / "linux" / target / "image",
    )
    for candidate in candidates:
        if (candidate / "Makefile").is_file():
            return candidate
    raise BuilderError(f"Could not find OpenWrt image Makefile for target {target}")


def target_linux_directory(source_dir, settings):
    return target_image_directory(source_dir, settings).parent


def resolve_linux_source_directory(source_dir, settings):
    build_name = f"linux-{settings['TARGET']}_{settings['SUBTARGET']}"
    candidates = [
        path
        for path in source_dir.glob(f"build_dir/target-*/{build_name}/linux-*")
        if path.is_dir()
    ]
    if len(candidates) != 1:
        raise BuilderError(
            f"Expected one Linux source directory under build_dir/*/{build_name}, found {len(candidates)}"
        )
    return candidates[0]


def resolve_official_imagebuilder_kernel_config(official_ib, settings):
    build_name = f"linux-{settings['TARGET']}_{settings['SUBTARGET']}"
    candidates = [
        path
        for path in official_ib.glob(f"build_dir/target-*/{build_name}/linux-*/.config")
        if path.is_file()
    ]
    if len(candidates) != 1:
        raise BuilderError(
            f"Expected one official kernel config under build_dir/*/{build_name}, found {len(candidates)}"
        )
    return candidates[0]


def resolve_official_imagebuilder_kernel_vermagic(official_ib):
    version_mk = official_ib / "include" / "version.mk"
    if not version_mk.is_file():
        raise BuilderError("Official ImageBuilder does not contain include/version.mk")
    for raw in version_mk.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"KERNEL_VERSION:=.+~([0-9a-f]+)-r\d+", raw.strip())
        if match:
            return match.group(1)
    raise BuilderError("Official ImageBuilder is missing a usable KERNEL_VERSION vermagic")


def seed_official_kernel_abi(official_ib, source_dir, settings):
    linux_dir = resolve_linux_source_directory(source_dir, settings)
    official_config = resolve_official_imagebuilder_kernel_config(official_ib, settings)
    config_text = official_config.read_text(encoding="utf-8")
    vermagic = resolve_official_imagebuilder_kernel_vermagic(official_ib)
    (linux_dir / ".config").write_text(config_text, encoding="utf-8")
    (linux_dir / ".vermagic").write_text(vermagic + "\n", encoding="utf-8")
    print(f"Seeded official kernel ABI: {vermagic}", flush=True)
    return vermagic


def compile_kernel_modules(source_dir, settings, jobs, official_ib=None):
    run(["make", "target/linux/prepare", "NO_DEPS=1", f"-j{jobs}"], cwd=source_dir)
    linux_dir = resolve_linux_source_directory(source_dir, settings)
    modules_stamp = linux_dir / ".modules"
    configured_stamp = linux_dir / ".configured"
    target_dir = target_linux_directory(source_dir, settings)
    make_base = [
        "make",
        "-C",
        str(target_dir.relative_to(source_dir)),
        f"TOPDIR={source_dir.resolve()}",
        "TARGET_BUILD=1",
    ]
    run([*make_base, str(configured_stamp), f"-j{jobs}"], cwd=source_dir)
    if official_ib is not None:
        seed_official_kernel_abi(official_ib, source_dir, settings)
    kernel_sync = "Kernel/Configure=$(KERNEL_MAKE) olddefconfig"
    modules_prepare = "Kernel/CompileModules=$(KERNEL_MAKE) modules_prepare"
    run([*make_base, kernel_sync, modules_prepare, str(modules_stamp), f"-j{jobs}"], cwd=source_dir)
    if not modules_stamp.is_file():
        raise BuilderError(f"Kernel modules stamp was not generated: {modules_stamp}")
    return modules_stamp


def compile_without_dependencies(source_dir, targets, jobs):
    targets = list(targets)
    if not targets:
        return
    run(["make", *targets, "NO_DEPS=1", f"-j{jobs}"], cwd=source_dir)


def source_target_root(target):
    suffix = "/compile"
    if not target.endswith(suffix):
        raise BuilderError(f"Source build target must end in /compile: {target}")
    root = Path(target[:-len(suffix)])
    if root.is_absolute() or ".." in root.parts:
        raise BuilderError(f"Source build target must stay inside the OpenWrt tree: {target}")
    return root


def prepare_sdk_source_targets(source_dir, sdk_dir, targets, packages):
    """Register explicit patched source roots inside the exact-release SDK."""
    if not sdk_dir:
        raise BuilderError("SDK source-target preparation requires an SDK")

    registration_root = sdk_dir / "package" / "feeds" / "openwrt-builder"
    registration_root.mkdir(parents=True, exist_ok=True)

    registered = []
    for target in targets:
        relative = source_target_root(target)
        source = source_dir / relative
        if not source.is_dir() or not (source / "Makefile").is_file():
            raise BuilderError(f"Explicit source target directory is missing or invalid: {source}")

        # SDKs do not preserve the source checkout's package path topology.
        # Register the custom source explicitly under package/feeds, the same
        # mechanism AudioWRT uses for SDK-owned source directories. Keep a
        # stable, collision-resistant leaf derived from the original path.
        leaf = "__".join(relative.parts)
        installed = registration_root / leaf
        if installed.is_symlink() or installed.is_file():
            installed.unlink()
        elif installed.exists():
            shutil.rmtree(installed)
        installed.symlink_to(source.resolve(), target_is_directory=True)
        registered.append(f"{relative}->{installed.relative_to(sdk_dir)}")

    config = sdk_dir / ".config"
    existing = config.read_text(encoding="utf-8") if config.is_file() else ""
    package_set = set(packages)
    kept = []
    for raw in existing.splitlines():
        match = re.match(r"(?:# )?CONFIG_PACKAGE_([^= ]+)(?:=| is not set)", raw)
        if match and match.group(1) in package_set:
            continue
        kept.append(raw)
    kept.extend(f"CONFIG_PACKAGE_{package}=m" for package in packages)
    config.write_text("\n".join(kept) + "\n", encoding="utf-8")
    run(["make", "defconfig"], cwd=sdk_dir)

    records = package_build_metadata(sdk_dir)
    sdk_targets = []
    missing = []
    for package in packages:
        record = records.get(package)
        sdk_target = record.get("target") if record else None
        if not sdk_target:
            missing.append(package)
            continue
        if sdk_target not in sdk_targets:
            sdk_targets.append(sdk_target)
    if missing:
        raise BuilderError(
            "SDK metadata did not expose build targets for: " + ", ".join(missing)
        )
    if not sdk_targets:
        raise BuilderError("SDK source registration resolved no build targets")

    print("SDK source targets: " + ", ".join(sdk_targets), flush=True)
    return registered, sdk_targets


def compile_sdk_source_targets(sdk_dir, targets, jobs):
    """Compile SDK-native source targets with their genuine build dependencies."""
    download_targets = [f"{source_target_root(target)}/download" for target in targets]
    if download_targets:
        run(["make", *download_targets, f"-j{jobs}"], cwd=sdk_dir)
    if targets:
        run(["make", *targets, f"-j{jobs}"], cwd=sdk_dir)


def parse_device_kernel_target(make_database, device):
    candidates = []
    prefix = f"{device}-"
    for raw in make_database.splitlines():
        if not raw.startswith("install:"):
            continue
        for token in raw.split(":", 1)[1].split():
            path = Path(token)
            if path.name.startswith(prefix) and "build_dir" in path.parts:
                candidates.append(path)
    candidates = list(dict.fromkeys(candidates))
    if len(candidates) != 1:
        raise BuilderError(f"Expected one device kernel target for {device}, found {len(candidates)}")
    return candidates[0]


def resolve_kernel_image_stamp(kernel_target):
    candidates = [
        path / ".image"
        for path in kernel_target.parent.glob("linux-*")
        if path.is_dir() and (path / ".config").is_file()
    ]
    if len(candidates) != 1:
        raise BuilderError(
            f"Expected one configured Linux source directory beside {kernel_target}, found {len(candidates)}"
        )
    return candidates[0]


def _relative_to_build_dir(path, tree_root):
    build_dir = Path(tree_root) / "build_dir"
    try:
        return Path(path).resolve().relative_to(build_dir.resolve())
    except ValueError as exc:
        raise BuilderError(f"Path is outside OpenWrt build_dir: {path}") from exc


def _official_build_dir_peer(official_ib, source_path, source_dir, marker):
    """Resolve the exact-release ImageBuilder peer for an OpenWrt build_dir path."""
    relative = _relative_to_build_dir(source_path, source_dir)
    exact = Path(official_ib) / "build_dir" / relative
    if (exact / marker).is_file():
        return exact

    # Normally exact release source and ImageBuilder use the same target triplet.
    # Keep one deterministic fallback for extracted archives whose target prefix
    # differs while the remaining build_dir layout is identical.
    relative_parts = relative.parts
    suffix = Path(*relative_parts[1:]) if len(relative_parts) > 1 else Path(source_path).name
    candidates = [
        path
        for path in (Path(official_ib) / "build_dir").glob(f"target-*/{suffix}")
        if (path / marker).is_file()
    ]
    if len(candidates) != 1:
        raise BuilderError(
            "Could not resolve one official ImageBuilder peer for "
            f"{source_path} containing {marker}; found {len(candidates)}"
        )
    return candidates[0]


def prepare_device_kernel_artifact(source_dir, settings, jobs, official_ib=None):
    """Build only the patched device image artifact using the official kernel.

    AudioWRT deliberately does not rebuild the release kernel. release-patched
    follows the same rule. OpenWrt's ath79 per-device kernel image is the
    official generic kernel plus the device DTB/image pipeline, so seed the
    exact-release vmlinux from the official ImageBuilder and build only that
    device artifact from the custom checkout.
    """
    if official_ib is None:
        raise BuilderError("release-patched device artifacts require the official ImageBuilder")

    # Prepare source/DTS state, not a kernel image. This must never request the
    # linux .image target: doing so recompiles the whole kernel and defeats the
    # exact-release ABI boundary.
    run(["make", "target/linux/prepare", "NO_DEPS=1", f"-j{jobs}"], cwd=source_dir)

    image_dir = target_image_directory(source_dir, settings)
    topdir = Path(source_dir).resolve()
    relative_image_dir = str(image_dir.relative_to(source_dir))
    make_base = [
        "make", "-s", "-C", relative_image_dir, "--no-print-directory",
        f"TOPDIR={topdir}", "TARGET_BUILD=",
    ]
    database = subprocess.run(
        [*make_base, "-pn", "install"],
        cwd=source_dir,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if database.returncode:
        detail = database.stderr.strip().splitlines()
        suffix = f": {detail[-1]}" if detail else ""
        raise BuilderError(f"Could not inspect OpenWrt image make database{suffix}")

    kernel_target = parse_device_kernel_target(database.stdout, settings["DEVICE"])

    # OpenWrt deliberately keeps these as two different directories:
    # KERNEL_BUILD_DIR (e.g. linux-ath79_generic) contains vmlinux and device
    # artifacts, while LINUX_DIR (e.g. linux-ath79_generic/linux-6.12.94)
    # contains the prepared kernel source tree and scripts/dtc/dtc. ImageBuilder
    # preserves the same split, so resolve each peer independently.
    source_kernel_dir = kernel_target.parent
    source_linux_dir = resolve_linux_source_directory(source_dir, settings)

    official_kernel_dir = _official_build_dir_peer(
        official_ib, source_kernel_dir, source_dir, "vmlinux"
    )
    official_linux_dir = _official_build_dir_peer(
        official_ib, source_linux_dir, source_dir, "scripts/dtc/dtc"
    )

    official_vmlinux = official_kernel_dir / "vmlinux"
    seeded_vmlinux = source_kernel_dir / "vmlinux"
    seeded_vmlinux.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(official_vmlinux, seeded_vmlinux)

    # target/linux/prepare lays out the source tree but does not build dtc.
    # ImageBuilder ships dtc as a bundled host-tool wrapper: "dtc" executes a
    # sibling ".dtc.bin" through libraries under staging_dir/host/lib. Copy the
    # complete bundled tool and its exact-release runtime instead of copying only
    # the wrapper script.
    official_dtc_dir = official_linux_dir / "scripts" / "dtc"
    seeded_dtc_dir = source_linux_dir / "scripts" / "dtc"
    if not (official_dtc_dir / "dtc").is_file():
        raise BuilderError(
            f"Official ImageBuilder kernel tree is missing dtc: {official_dtc_dir / 'dtc'}"
        )
    shutil.copytree(
        official_dtc_dir,
        seeded_dtc_dir,
        dirs_exist_ok=True,
        symlinks=True,
    )

    official_host_lib = Path(official_ib) / "staging_dir" / "host" / "lib"
    seeded_host_lib = Path(source_dir) / "staging_dir" / "host" / "lib"
    if not official_host_lib.is_dir():
        raise BuilderError(
            f"Official ImageBuilder is missing bundled host libraries: {official_host_lib}"
        )
    seeded_host_lib.mkdir(parents=True, exist_ok=True)

    # merge the ImageBuilder host runtime into the prepared source tree.
    # shutil.copytree(..., symlinks=True, dirs_exist_ok=True) still fails when
    # a destination symlink already exists (for example libfakeroot.so), so
    # replace conflicting non-directory entries first and then merge.
    for source_entry in official_host_lib.rglob("*"):
        relative_entry = source_entry.relative_to(official_host_lib)
        destination_entry = seeded_host_lib / relative_entry

        if source_entry.is_dir() and not source_entry.is_symlink():
            destination_entry.mkdir(parents=True, exist_ok=True)
            continue

        destination_entry.parent.mkdir(parents=True, exist_ok=True)
        if destination_entry.is_symlink() or destination_entry.is_file():
            destination_entry.unlink()
        elif destination_entry.exists():
            shutil.rmtree(destination_entry)

        if source_entry.is_symlink():
            destination_entry.symlink_to(source_entry.readlink())
        else:
            shutil.copy2(source_entry, destination_entry)

    print(
        f"Seeded exact-release vmlinux from official ImageBuilder: {official_vmlinux}",
        flush=True,
    )
    print(
        f"Seeded exact-release bundled dtc from official ImageBuilder: {official_dtc_dir}",
        flush=True,
    )

    # Build the custom DTB/per-device kernel wrapper only. The generic kernel
    # itself is the prebuilt official release kernel copied above.
    run(
        [
            "make", "-C", relative_image_dir,
            f"TOPDIR={topdir}", "TARGET_BUILD=", "kernel_prepare", f"-j{jobs}",
        ],
        cwd=source_dir,
    )
    run(
        [
            "make", "-C", relative_image_dir,
            f"TOPDIR={topdir}", "TARGET_BUILD=", str(kernel_target), f"-j{jobs}",
        ],
        cwd=source_dir,
    )
    if not kernel_target.is_file():
        raise BuilderError(f"Device kernel artifact was not generated: {kernel_target}")

    print(
        f"Device kernel artifact built from official kernel + patched DTS: {kernel_target}",
        flush=True,
    )
    return kernel_target


def inject_device_kernel_into_official_imagebuilder(
    device_kernel, source_dir, official_ib
):
    """Replace only the device kernel artifact inside the official ImageBuilder."""
    relative = _relative_to_build_dir(device_kernel, source_dir)
    destination = Path(official_ib) / "build_dir" / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(device_kernel, destination)
    print(
        f"Injected patched device kernel artifact into official ImageBuilder: {destination}",
        flush=True,
    )
    return destination


def configure_download_cache(source_dir):
    if not CACHE_DIR:
        return
    cache_dl = CACHE_DIR / "dl"
    cache_dl.mkdir(parents=True, exist_ok=True)
    source_dl = source_dir / "dl"
    if source_dl.is_symlink() or source_dl.is_file():
        source_dl.unlink()
    elif source_dl.exists():
        shutil.rmtree(source_dl)
    source_dl.symlink_to(cache_dl, target_is_directory=True)
    print(f"OpenWrt download cache: {cache_dl}", flush=True)


def prepare_source(profile_name, profile_dir, settings, source_ref, include, *, full):
    ref = source_ref or settings["REF"]
    source_dir = WORK_DIR / profile_name / "openwrt"
    clone_ref(settings["REPOSITORY"], ref, source_dir, preserve_history=settings["BUILD_MODE"] == "release-patched")
    configure_download_cache(source_dir)
    base_commit = None
    if settings["BUILD_MODE"] == "release-patched":
        base_commit = validate_release_base(source_dir, settings["BASE_REF"])
    add_feeds(source_dir, parse_feeds(profile_dir / "feeds"))
    feed_names = parse_feed_names(settings.get("FEED_NAMES"))
    git_packages = parse_git_packages(profile_dir / "git-packages")
    if git_packages and feed_names and not full:
        print("NOTE: FEED_NAMES ignored because git-packages requires all feeds.", flush=True)
        feed_names = []
    update_feeds(source_dir, feed_names)
    install_feed_packages(source_dir, include, git_packages, full=full, feed_names=feed_names)
    install_git_packages(source_dir, git_packages)
    return source_dir, ref, feed_names, base_commit


def prepare_sdk(profile_name, settings):
    url, mode = resolve_sdk(settings)
    return (download_sdk(url, WORK_DIR / profile_name / "sdk") if url else None), url, mode


def copy_files(profile_dir, destination):
    source = profile_dir / "files"
    if not source.is_dir():
        return False
    shutil.copytree(source, destination, dirs_exist_ok=True)
    return True


def download_sources(source_dir, jobs, sdk):
    if sdk:
        run(["make", "package/download", "target/download", f"-j{jobs}"], cwd=source_dir)
    else:
        run(["make", "download", f"-j{jobs}"], cwd=source_dir)


def prepare_output(output):
    output = output.resolve()
    if output.exists():
        shutil.rmtree(output)
    output.mkdir(parents=True)
    return output


def copy_firmware(source_dir, settings, output):
    source = source_dir / "bin" / "targets" / settings["TARGET"] / settings["SUBTARGET"]
    if not source.is_dir():
        raise BuilderError(f"Expected firmware directory missing: {source}")
    prepare_output(output)
    for item in source.iterdir():
        if item.name == "packages":
            continue
        destination = output / item.name
        shutil.copytree(item, destination) if item.is_dir() else shutil.copy2(item, destination)


def write_info(output, lines):
    (output / "BUILD_INFO").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_source(profile_name, profile_dir, settings, source_ref, output, jobs, include, exclude):
    full = settings["BUILD_MODE"] == "full-source"
    source_dir, ref, feeds, base_commit = prepare_source(profile_name, profile_dir, settings, source_ref, include, full=full)
    sdk, sdk_url, sdk_mode = prepare_sdk(profile_name, settings)
    tools_image, tools_reason = (None, "sdk-provides-host-tools")
    if not sdk:
        tools_image, tools_reason = prepare_prebuilt_tools(profile_name, settings, source_dir, ref, base_commit)
    files = copy_files(profile_dir, source_dir / "files")
    write_config(source_dir, settings, include, exclude, full=full)
    run(["make", "defconfig"], cwd=source_dir)
    if sdk:
        install_sdk_state(source_dir, sdk)
    download_sources(source_dir, jobs, sdk)
    run(["make", f"-j{jobs}"], cwd=source_dir)
    copy_firmware(source_dir, settings, output)
    host_tools_mode = "sdk" if sdk else ("official-prebuilt" if tools_image else "source")
    write_info(output, [f"PROFILE={profile_name}", "METHOD=source", f"BUILD_MODE={settings['BUILD_MODE']}", f"REF={ref}", f"SDK_MODE={sdk_mode}", f"SDK_URL={sdk_url or 'none'}", f"HOST_TOOLS_MODE={host_tools_mode}", f"HOST_TOOLS_IMAGE={tools_image or 'none'}", f"HOST_TOOLS_REASON={tools_reason}", f"FEED_NAMES={' '.join(feeds) if feeds else 'all'}", f"INCLUDE_PACKAGES={' '.join(include)}", f"EXCLUDE_PACKAGES={' '.join(exclude)}", f"FILES={'included' if files else 'none'}"])


def generated_imagebuilder(source_dir, settings):
    target_dir = source_dir / "bin" / "targets" / settings["TARGET"] / settings["SUBTARGET"]
    archives = list(target_dir.glob("*imagebuilder*.tar.zst"))
    if len(archives) != 1:
        raise BuilderError(f"Expected one generated ImageBuilder, found {len(archives)}")
    destination = WORK_DIR / "generated-imagebuilder"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    run(["tar", "--zstd", "-xf", str(archives[0]), "-C", str(destination)])
    roots = [path for path in destination.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise BuilderError("Could not identify generated ImageBuilder")
    return roots[0]


def download_imagebuilder(url, destination):
    extracted = download_archive(url, destination, "imagebuilder.tar.zst", "ImageBuilder")
    roots = [path for path in extracted.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise BuilderError("Could not determine ImageBuilder directory")
    return roots[0]


def prepare_official_base_imagebuilder(settings, profile_name):
    release = exact_release(settings["BASE_REF"])
    url = resolve_official_artifact(release, settings["TARGET"], settings["SUBTARGET"], "imagebuilder")
    return download_imagebuilder(url, WORK_DIR / profile_name / "base-imagebuilder")


def pin_release_repositories(settings, custom_ib, profile_name, official_ib=None):
    official_ib = official_ib or prepare_official_base_imagebuilder(settings, profile_name)
    copied = []
    for name in ("repositories", "repositories.conf"):
        source = official_ib / name
        if source.is_file():
            shutil.copy2(source, custom_ib / name)
            copied.append(name)
    if not copied:
        raise BuilderError("Could not find repository configuration in the official base ImageBuilder")
    official_host = official_ib / "staging_dir" / "host"
    if not official_host.is_dir():
        raise BuilderError("Official base ImageBuilder does not contain staging_dir/host")
    replace_tree(official_host, custom_ib / "staging_dir" / "host")
    print(f"Pinned custom ImageBuilder repositories and host tools to {settings['BASE_REF']}: {', '.join(copied)}", flush=True)


def apk_matches_package(filename, package):
    prefix = f"{package}-"
    if not filename.startswith(prefix) or not filename.endswith(".apk"):
        return False
    version = filename[len(prefix):]
    return bool(version) and version[0].isdigit()


def seed_official_imagebuilder_package(official_ib, source_dir, settings, package):
    matches = [path for path in (official_ib / "packages").glob(f"{package}-*.apk") if apk_matches_package(path.name, package)]
    if len(matches) != 1:
        raise BuilderError(f"Expected one official {package} APK in base ImageBuilder, found {len(matches)}")
    destination = source_dir / "bin" / "targets" / settings["TARGET"] / settings["SUBTARGET"] / "packages"
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(matches[0], destination / matches[0].name)
    return destination / matches[0].name


def seed_official_imagebuilder_keys(official_ib, source_dir, settings):
    source = official_ib / "keys"
    if not source.is_dir():
        raise BuilderError("Official base ImageBuilder does not contain APK signing keys")
    target_roots = [root for root in source_dir.glob("staging_dir/target-*/root-*") if root.name == f"root-{settings['TARGET']}"]
    if len(target_roots) != 1:
        raise BuilderError(f"Expected one staging root for target {settings['TARGET']}, found {len(target_roots)}")
    destination = target_roots[0] / "etc" / "apk" / "keys"
    destination.mkdir(parents=True, exist_ok=True)
    copied = 0
    for key in source.iterdir():
        if key.is_file():
            shutil.copy2(key, destination / key.name)
            copied += 1
    if copied == 0:
        raise BuilderError("Official base ImageBuilder APK signing keys are empty")
    return destination


def seed_official_imagebuilder_versions(official_ib, source_dir, settings):
    version_mk = official_ib / "include" / "version.mk"
    if not version_mk.is_file():
        raise BuilderError("Official base ImageBuilder does not contain include/version.mk")
    wanted = {"BASE_FILES_VERSION": "base-files.version", "LIBC_VERSION": "libc.version", "KERNEL_VERSION": "kernel.version"}
    values = {}
    for raw in version_mk.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"(BASE_FILES_VERSION|LIBC_VERSION|KERNEL_VERSION):=(.+)", raw.strip())
        if match:
            values[match.group(1)] = match.group(2).strip()
    missing = [name for name in wanted if not values.get(name)]
    if missing:
        raise BuilderError("Official base ImageBuilder is missing version metadata: " + ", ".join(missing))
    target_roots = [root for root in source_dir.glob("staging_dir/target-*/root-*") if root.name == f"root-{settings['TARGET']}"]
    if len(target_roots) != 1:
        raise BuilderError(f"Expected one staging root for target {settings['TARGET']}, found {len(target_roots)}")
    staging_dir = target_roots[0].parent
    written = {}
    for variable, filename in wanted.items():
        destination = staging_dir / filename
        destination.write_text(values[variable] + "\n", encoding="utf-8")
        written[variable] = values[variable]
    return written


def copy_local_apks(source_dir, imagebuilder_dir, allowed_packages):
    destination = imagebuilder_dir / "packages"
    destination.mkdir(exist_ok=True)
    roots = (source_dir / "bin" / "packages", source_dir / "bin" / "targets")
    copied = []
    for package in list(dict.fromkeys(allowed_packages)):
        matches_by_name = {}
        for root in roots:
            if not root.exists():
                continue
            for apk in root.rglob(f"{package}-*.apk"):
                if apk_matches_package(apk.name, package):
                    matches_by_name.setdefault(apk.name, apk)
        matches = list(matches_by_name.values())
        if len(matches) != 1:
            raise BuilderError(f"Expected one local APK for {package}, found {len(matches)}")
        shutil.copy2(matches[0], destination / matches[0].name)
        copied.append(package)
    return copied


def build_release_patched_variants(profile_name, profile_dir, settings, source_ref, builds, jobs):
    """Resolve each firmware separately, then compile the explicit APK union once."""
    targets = parse_simple_list(profile_dir / "source-build-targets")
    source_dir, ref, feeds, base_commit = prepare_source(
        profile_name, profile_dir, settings, source_ref, [], full=False
    )
    includes = list(dict.fromkeys(p for _, inc, _, _ in builds for p in inc))
    install_feed_packages(source_dir, includes, [], full=False, feed_names=feeds)
    sdk, sdk_url, sdk_mode = prepare_sdk(profile_name, settings)
    if not sdk:
        raise BuilderError("release-patched requires an official SDK; use SDK=auto or SDK_URL")
    files = copy_files(profile_dir, source_dir / "files")
    selections = []
    for build_id, include, exclude, output in builds:
        write_config(source_dir, settings, include, exclude, imagebuilder=True)
        run(["make", "defconfig"], cwd=source_dir)
        explicit = resolve_selected_packages_for_targets(source_dir, targets)
        if not explicit:
            raise BuilderError("release-patched source-build-targets selected no packages")
        selections.append(explicit)
    explicit_union = list(dict.fromkeys(p for selected in selections for p in selected))
    install_sdk_state(source_dir, sdk)
    # DTS preparation needs the kernel source; SDK targets manage their own
    # source downloads and genuine build dependencies. No blanket package/download.
    run(["make", "target/linux/download", "NO_DEPS=1", f"-j{jobs}"], cwd=source_dir)
    sdk_registered_targets, sdk_build_targets = prepare_sdk_source_targets(
        source_dir, sdk, targets, explicit_union
    )
    compile_sdk_source_targets(sdk, sdk_build_targets, jobs)
    official_ib = prepare_official_base_imagebuilder(settings, profile_name)
    device_kernel = prepare_device_kernel_artifact(source_dir, settings, jobs, official_ib=official_ib)
    injected_device_kernel = inject_device_kernel_into_official_imagebuilder(
        device_kernel, source_dir, official_ib
    )
    local_dir = official_ib / "packages"
    local_dir.mkdir(parents=True, exist_ok=True)
    for (build_id, include, exclude, output), explicit_packages in zip(builds, selections):
        # Preserve the original ImageBuilder APKs and prevent a variant's custom
        # APKs leaking into the next image. Do not remove cached official downloads.
        before = {p.name for p in local_dir.glob("*.apk")}
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp)
            for path in local_dir.glob("*.apk"):
                if any(apk_matches_package(path.name, p) for p in explicit_packages):
                    shutil.copy2(path, saved / path.name)
            try:
                copied_custom_packages = copy_local_apks(sdk, official_ib, explicit_packages)
                prepare_output(output)
                package_args = include + [f"-{p}" for p in exclude]
                command = ["make", "image", f"PROFILE={settings['DEVICE']}",
                           f"PACKAGES={' '.join(package_args)}", f"BIN_DIR={output}"]
                if files:
                    command.append(f"FILES={(source_dir / 'files').resolve()}")
                run(command, cwd=official_ib)
            finally:
                for path in local_dir.glob("*.apk"):
                    if any(apk_matches_package(path.name, p) for p in explicit_packages):
                        if path.name not in before or (saved / path.name).exists():
                            path.unlink()
                for path in saved.iterdir():
                    shutil.copy2(path, local_dir / path.name)
        write_info(output, [
            f"PROFILE={build_id}",
            "METHOD=source",
            "BUILD_MODE=release-patched",
            f"REF={ref}",
            f"BASE_REF={settings['BASE_REF']}",
            f"SDK_MODE={sdk_mode}",
            f"SDK_URL={sdk_url or 'none'}",
            "PACKAGE_BUILD_ENV=official-sdk",
            "IMAGE_ASSEMBLY_ENV=official-imagebuilder",
            f"SOURCE_BUILD_TARGETS={' '.join(targets)}",
            f"SOURCE_BUILD_PACKAGES={' '.join(explicit_packages)}",
            f"SDK_REGISTERED_SOURCE_ROOTS={' '.join(sdk_registered_targets) if sdk_registered_targets else 'none'}",
            f"SDK_BUILD_TARGETS={' '.join(sdk_build_targets) if sdk_build_targets else 'none'}",
            "KMOD_POLICY=official-base-unless-explicit-source-target",
            f"CUSTOM_APK_PACKAGES={' '.join(copied_custom_packages)}",
            "DEVICE_KERNEL_BASE=official-exact-release-vmlinux",
            f"DEVICE_KERNEL_ARTIFACT={device_kernel.name}",
            f"DEVICE_KERNEL_IN_IMAGEBUILDER={injected_device_kernel}",
            f"INCLUDE_PACKAGES={' '.join(include)}",
            f"EXCLUDE_PACKAGES={' '.join(exclude)}",
            f"FEED_NAMES={' '.join(feeds) if feeds else 'all'}",
            "UNCHANGED_PACKAGES=official-base-release",
        ])


def build_release_patched(profile_name, profile_dir, settings, source_ref, output, jobs, include, exclude):
    build_release_patched_variants(profile_name, profile_dir, settings, source_ref,
                                   [(profile_name, include, exclude, output)], jobs)


def build_imagebuilder(profile_name, profile_dir, settings, output, include, exclude, imagebuilder_dir=None):
    if imagebuilder_dir is None:
        imagebuilder_dir = download_imagebuilder(settings["IMAGEBUILDER_URL"], WORK_DIR / profile_name / "imagebuilder")
    prepare_output(output)
    package_args = include + [f"-{package}" for package in exclude]
    command = ["make", "image", f"PROFILE={settings['DEVICE']}", f"PACKAGES={' '.join(package_args)}", f"BIN_DIR={output}"]
    if (profile_dir / "files").is_dir():
        command.append(f"FILES={(profile_dir / 'files').resolve()}")
    run(command, cwd=imagebuilder_dir)
    write_info(output, [f"PROFILE={profile_name}", "METHOD=imagebuilder", "BUILD_MODE=imagebuilder", f"IMAGEBUILDER_URL={settings['IMAGEBUILDER_URL']}", f"DEVICE={settings['DEVICE']}"])


SELECTOR_URL = "https://firmware-selector.openwrt.org/"
SELECTOR_FALLBACK = "https://raw.githubusercontent.com/openwrt/firmware-selector-openwrt-org/main/www/"


def selector_read(url):
    with urllib.request.urlopen(url, timeout=15) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise BuilderError(f"Firmware Selector response too large: {url}")
    return data.decode("utf-8")


def validate_selector_packages(value):
    if not isinstance(value, list) or any(
        not isinstance(p, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.-]*", p)
        for p in value
    ):
        raise BuilderError("Invalid Firmware Selector package list")
    return list(dict.fromkeys(value))


def parse_selector_config(raw):
    # Remove comments without modifying quoted strings (including URLs).
    tokens = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|/\*.*?\*/|//[^\n]*', re.S)
    clean = tokens.sub(lambda m: " " if m.group().startswith("/") else m.group(), raw)
    match = re.search(r"\basu_extra_packages\s*:\s*(\[[^\]]*\])", clean)
    if not match:
        raise BuilderError("Firmware Selector config lacks asu_extra_packages")
    return validate_selector_packages(json.loads(match.group(1)))


def selector_extras(device):
    cache = CACHE_DIR / "selector-extras.json" if CACHE_DIR else None
    errors = []
    for base in (SELECTOR_URL, SELECTOR_FALLBACK):
        try:
            extras = parse_selector_config(selector_read(base + "config.js"))
            source = base + "config.js"
            break
        except (OSError, ValueError, BuilderError, http.client.HTTPException) as exc:
            errors.append(str(exc))
    else:
        if not cache or not cache.is_file():
            raise BuilderError("Cannot resolve Firmware Selector extras: " + "; ".join(errors))
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            extras = validate_selector_packages(saved["packages"])
            source = "cache:" + saved["source"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise BuilderError("Invalid cached Firmware Selector extras") from exc
    if cache and not source.startswith("cache:"):
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent, delete=False) as f:
            json.dump({"packages": extras, "source": source}, f)
            temp = Path(f.name)
        temp.replace(cache)
    device_url = SELECTOR_URL + "device_packages.json"
    try:
        mapping = json.loads(selector_read(device_url))
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise BuilderError(f"Cannot read optional device package map: {exc}") from exc
        mapping = {}
        device_url += " (404)"
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise BuilderError(f"Cannot read optional device package map: {exc}") from exc
    if not isinstance(mapping, dict):
        raise BuilderError("Invalid Firmware Selector device package map")
    candidates = [device, device.replace("_", ",", 1), device.replace(",", "_", 1)]
    device_packages = []
    for candidate in candidates:
        if candidate in mapping:
            device_packages = validate_selector_packages(mapping[candidate])
            break
    print(f"Firmware Selector extras: {' '.join(extras + device_packages)} ({source})", flush=True)
    return extras, device_packages, source, device_url


def apply_selector_extras(plan, extras):
    return [(name, list(dict.fromkeys(p for p in extras + include if p not in exclude)), exclude)
            for name, include, exclude in plan]


def name_variant_artifacts(output, variant):
    """Rename published files, not the firmware or its embedded metadata."""
    if variant == "base":
        return
    if not VARIANT_RE.fullmatch(variant) or variant in RESERVED_VARIANTS:
        raise BuilderError(f"Invalid artifact variant: {variant}")

    files = sorted(path for path in output.iterdir() if path.is_file())
    profiles_path = output / "profiles.json"
    profiles = json.loads(profiles_path.read_text(encoding="utf-8")) if profiles_path.is_file() else {}
    prefixes = sorted({
        profile["image_prefix"] for profile in profiles.get("profiles", {}).values()
        if profile.get("image_prefix")
    }, key=len, reverse=True)
    renames = {}
    prefix_names = {}
    for path in files:
        name = path.name
        prefix = next((prefix for prefix in prefixes
                       if name.startswith((prefix + "-", prefix + "."))), None)
        if prefix:
            new_prefix = f"{prefix}-{variant}"
            new_name = new_prefix + name[len(prefix):]
            prefix_names[prefix] = new_prefix
        elif name.startswith("openwrt-"):
            # Some outputs lack a device prefix in profiles.json (e.g. generic
            # rootfs archives). Keep the standard image type and extension.
            match = re.search(r"-(?:squashfs|ext4|initramfs|rootfs|kernel|combined|factory|sysupgrade)(?=[-.])", name)
            if not match:
                match = re.search(r"\.(?:bom\.cdx\.json|tar\.(?:gz|xz|zst|bz2)|img\.gz|bin|img|itb|iso|manifest|json|elf|uImage|ubi|ubifs|vdi|vmdk|qcow2)(?:\.gz)?$", name)
            if not match:
                continue
            prefix = name[:match.start()]
            new_prefix = f"{prefix}-{variant}"
            prefix_names[prefix] = new_prefix
            new_name = new_prefix + name[match.start():]
        else:
            continue
        if new_name in renames.values() or (output / new_name).exists():
            raise BuilderError(f"Variant artifact filename collision: {new_name}")
        renames[name] = new_name

    if not renames:
        return
    # Changing a signed checksum list would invalidate its signature. The
    # builder produces unsigned local images; refuse to publish stale signatures.
    if any((output / f"sha256sums{ext}").exists() for ext in (".asc", ".sig")):
        raise BuilderError("Cannot rename variant artifacts with signed sha256sums")

    references = {**prefix_names, **renames}

    def rename_references(value):
        if isinstance(value, str):
            return references.get(value, value)
        if isinstance(value, list):
            return [rename_references(item) for item in value]
        if isinstance(value, dict):
            return {key: rename_references(item) for key, item in value.items()}
        return value

    changed_hashes = {}
    for path in files:
        if path.suffix != ".json":
            continue
        original = json.loads(path.read_text(encoding="utf-8"))
        updated = rename_references(original)
        if updated != original:
            content = (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
            path.write_bytes(content)
            changed_hashes[path.name] = hashlib.sha256(content).hexdigest()

    # Preserve existing checksums for unchanged bytes (including large disk
    # images), and update hashes only for metadata whose contents changed.
    sums = output / "sha256sums"
    if sums.is_file():
        lines = []
        for line in sums.read_text(encoding="utf-8").splitlines(keepends=True):
            match = re.fullmatch(r"([0-9a-fA-F]{64})([ \t]+\*?)([^\r\n]+)(\r?\n)?", line)
            if match:
                digest, separator, filename, ending = match.groups()
                relative = "./" if filename.startswith("./") else ""
                basename = filename[len(relative):]
                line = (changed_hashes.get(basename, digest) + separator + relative
                        + renames.get(basename, basename) + (ending or ""))
            lines.append(line)
        sums.write_text("".join(lines), encoding="utf-8")

    for old, new in renames.items():
        (output / old).rename(output / new)
    print(f"Named {len(renames)} artifacts for variant {variant}", flush=True)


def build(profile_name, source_ref, output, jobs, variant=None):
    output = workspace_path(output).resolve()
    profile_dir = resolve_profile(profile_name)
    validate_profile_dir(profile_dir)
    settings = parse_settings(profile_dir / "settings")
    plan = build_plan(profile_dir, settings, variant)
    global_extras, device_extras, selector_source, device_source = selector_extras(settings['DEVICE'])
    plan = apply_selector_extras(plan, global_extras + device_extras)
    prepare_output(output)
    builds = [(profile_name if name == "base" else f"{profile_name}-{name}", include, exclude) for name, include, exclude in plan]
    shared_ib = None
    if settings["METHOD"] == "imagebuilder" and len(builds) > 1:
        shared_ib = download_imagebuilder(settings["IMAGEBUILDER_URL"], WORK_DIR / profile_name / "imagebuilder")
    patched_batch = settings.get("BUILD_MODE") == "release-patched" and len(builds) > 1
    if patched_batch:
        build_release_patched_variants(profile_name, profile_dir, settings, source_ref, [(bid, inc, exc, output / bid) for bid, inc, exc in builds], jobs)
    for (name, include, exclude), (build_id, _, _) in zip(plan, builds):
        destination = output / build_id
        print(f"Building {build_id}", flush=True)
        if patched_batch:
            pass
        elif settings["METHOD"] == "imagebuilder":
            if shared_ib is None:
                build_imagebuilder(build_id, profile_dir, settings, destination, include, exclude)
            else:
                build_imagebuilder(build_id, profile_dir, settings, destination, include, exclude, shared_ib)
        elif settings["BUILD_MODE"] == "release-patched":
            build_release_patched(build_id, profile_dir, settings, source_ref, destination, jobs, include, exclude)
        else:
            build_source(build_id, profile_dir, settings, source_ref, destination, jobs, include, exclude)
        name_variant_artifacts(destination, name)
        info = destination / "BUILD_INFO"
        previous = info.read_text(encoding="utf-8").splitlines()
        previous = [line for line in previous if not line.startswith(("PROFILE=", "INCLUDE_PACKAGES=", "EXCLUDE_PACKAGES="))]
        write_info(destination, [f"PROFILE={profile_name}", f"BUILD_ID={build_id}", f"VARIANT={name}", f"SELECTOR_EXTRA_PACKAGES={' '.join(global_extras)}", f"SELECTOR_DEVICE_PACKAGES={' '.join(device_extras)}", f"SELECTOR_CONFIG_SOURCE={selector_source}", f"SELECTOR_DEVICE_SOURCE={device_source}", f"INCLUDE_PACKAGES={' '.join(include)}", f"EXCLUDE_PACKAGES={' '.join(exclude)}", *previous])


def main():
    global MAKE_VERBOSITY, CACHE_DIR
    parser = argparse.ArgumentParser(description="Build OpenWrt firmware from reusable profiles.")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--profile")
    build_cmd = commands.add_parser("build")
    build_cmd.add_argument("--profile", required=True)
    build_cmd.add_argument("--source-ref")
    build_cmd.add_argument("--variant", help="Override settings: base, all, or one .pkg name")
    build_cmd.add_argument("--output", default="artifact")
    build_cmd.add_argument("--jobs", type=int, default=max(os.cpu_count() or 1, 1))
    build_cmd.add_argument("--verbosity", choices=VERBOSITY_MAP, default="normal")
    build_cmd.add_argument("--log-file")
    build_cmd.add_argument("--cache-dir")
    args = parser.parse_args()
    try:
        if args.command == "validate":
            if args.profile:
                validate_profile_dir(resolve_profile(args.profile))
                print(f"OK: {args.profile}")
            else:
                validate_all()
        else:
            if args.jobs < 1:
                raise BuilderError("--jobs must be at least 1")
            if args.log_file:
                log_path = workspace_path(args.log_file).resolve()
                output_path = workspace_path(args.output).resolve()
                if log_path == output_path or output_path in log_path.parents:
                    raise BuilderError("--log-file must be outside --output because the output directory is recreated")
                if os.environ.get(LOG_CHILD_ENV) != "1":
                    return run_with_log(args.log_file)
            if args.cache_dir:
                CACHE_DIR = workspace_path(args.cache_dir).resolve()
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                print(f"Persistent local cache: {CACHE_DIR}", flush=True)
            MAKE_VERBOSITY = VERBOSITY_MAP[args.verbosity]
            build(args.profile, args.source_ref, Path(args.output), args.jobs, args.variant)
    except (BuilderError, subprocess.CalledProcessError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
