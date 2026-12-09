# Profile reference

A profile is a directory under `profiles/` that describes one OpenWrt firmware build. The directory name is the public profile ID used locally and by GitHub Actions.

## Profile naming

Every profile ID specifies the vendor, model and OpenWrt version:

```text
<vendor>-<model>-<X.Y.Z|X.Y|snapshot>
```

Use lowercase letters and digits for the vendor and model; separate model parts with underscores. For vendorless targets, use `generic` (for example `generic-x86_64-snapshot`). The version suffix has one meaning only:

- `X.Y.Z`: exact OpenWrt point release, such as `25.12.5`.
- `X.Y`: moving stable branch for that release line, such as `openwrt-25.12`.
- `snapshot`: OpenWrt development snapshot / `main`.

Examples:

```text
tplink-archer_a9_v6-25.12.5
tplink-archer_a9_v6-25.12
generic-x86_64-snapshot
```

Build mode is deliberately not encoded in the profile ID. A profile can use `imagebuilder`, `release-patched`, `selective-source`, or `full-source` internally without exposing that implementation detail in its public name.

## Profile structure

Profiles are independent build definitions:

```text
profiles/
└── <vendor>-<model>-<openwrt_version>/
    ├── README.md
    ├── settings
    ├── <variant>.pkg   # optional, repeatable
    ├── feeds
    ├── git-packages
    └── source-build-targets  # release-patched only
```

`source-build-targets` is mandatory only for `release-patched`. `files/` is optional and mirrors files into the generated root filesystem.

For example, the TP-Link Archer A9 v6 on OpenWrt 25.12.6 lives in `profiles/tplink-archer_a9_v6-25.12.6/`. The folder name is also the `--profile` value and the build workflow choice. Existing GitHub Releases keep their historical tags; new releases use the new profile names.

The catalog validator rejects unknown top-level entries, symlinks, malformed settings, duplicate packages, invalid feed declarations and invalid Git-package declarations.

## Version contract validation

The version encoded in the directory name is checked against `settings`.

For exact `X.Y.Z` profiles:

- ImageBuilder profiles must use a `/releases/X.Y.Z/` ImageBuilder URL.
- `release-patched` profiles must have matching `BASE_REF=vX.Y.Z`.
- other source modes must use an exact matching `REF=vX.Y.Z`.
- an explicit `SDK_URL` must point to the same release.

For moving `X.Y` profiles:

- the profile must build from source;
- `REF` must match `openwrt-X.Y...`;
- `release-patched` is not allowed because that mode requires an exact release base;
- a point-release `SDK_URL` is not allowed.

For `snapshot` profiles:

- source builds must use `REF=main`;
- ImageBuilder builds must use a `/snapshots/` URL.

## 1. ImageBuilder

ImageBuilder downloads an already-built OpenWrt ImageBuilder and assembles firmware from binary packages:

```text
METHOD=imagebuilder
IMAGEBUILDER_URL=https://downloads.openwrt.org/releases/25.12.5/targets/...
DEVICE=vendor_device
```

No OpenWrt source packages compile. the selected `.pkg` file controls final firmware contents.

Examples:

- [`linksys-velop_whw03_v2-25.12.5`](../profiles/linksys-velop_whw03_v2-25.12.5/)
- [`generic-x86_64-24.10.5`](../profiles/generic-x86_64-24.10.5/)

## 2. `release-patched`

Use this when a custom source tree is based on one exact OpenWrt release and only affected components should be rebuilt:

```text
METHOD=source
BUILD_MODE=release-patched
REPOSITORY=https://github.com/example/openwrt.git
REF=my-patched-branch
BASE_REF=v25.12.5
SDK=auto
TARGET=ath79
SUBTARGET=generic
DEVICE=vendor_device
```

The builder first verifies that the exact official `BASE_REF` is an ancestor of the custom source. It updates the feeds declared by OpenWrt (and any additional feeds from the profile), then registers only the selected feed packages from the selected `.pkg` file and their dependencies so `defconfig` can resolve the final firmware and custom-kernel dependency closure; it does not register every package in each feed. That resolution can mention or build dependencies inside the SDK, but it does not turn the whole selected userspace into local final APKs.

The local build boundary is:

- prepare the patched target state and build the device artifact from the official kernel and patched DTS;
- compile package roots explicitly listed in `source-build-targets` only when the patch requires them;
- use the exact-release official SDK to compile those roots with their genuine build dependencies;
- assemble with the official ImageBuilder matching `BASE_REF`, injecting the patched device artifact and only the declared custom APKs.

Only an explicit local APK allowlist is injected into that ImageBuilder:

```text
selected outputs belonging to source-build-targets
```

`base-files`, `libc` and the kernel package already belong to the official ImageBuilder. Everything else in userspace is resolved from repositories pinned to `BASE_REF`. Unchanged packages such as `hostapd`, `netifd`, `uci`, `ubus`, `libubox`, libraries and utilities remain official release binaries unless they are explicitly part of the patched build boundary.

This distinction is what separates `release-patched` from `selective-source`: selecting a package for the final firmware does not automatically make it a source-build target.

### Dependency expansion

A larger dependency closure in the SDK log is not by itself a bug. OpenWrt may need build-time or ABI dependencies to compile one explicit root. The important question is what reaches the final ImageBuilder:

- expected: extra SDK build targets and official packages resolved by the exact-release repositories;
- suspicious: unrelated userspace APKs copied as custom outputs, `CONFIG_ALL*` expansion, or a full kernel compile when the profile only changes a device/kernel-module boundary;
- corrective action: inspect `source-build-targets`, the package's `DEPENDS`/`PKG_BUILD_DEPENDS`, and the generated `BUILD_INFO`; keep runtime-only dependencies in selected `.pkg` file, and add a source root only when that dependency itself is patched or required for the custom ABI.

The builder intentionally does not guess a universal source boundary from the package graph. The package graph describes what must be available to compile and install; the profile declares which roots are allowed to be rebuilt locally.

`BUILD_INFO` records the boundary after every build, including:

```text
SOURCE_BUILD_TARGETS
SOURCE_BUILD_PACKAGES
SDK_REGISTERED_SOURCE_ROOTS
SDK_BUILD_TARGETS
PACKAGE_BUILD_ENV
KMOD_POLICY
CUSTOM_APK_PACKAGES
IMAGE_ASSEMBLY_ENV=official-imagebuilder
DEVICE_KERNEL_BASE=official-exact-release-vmlinux
DEVICE_KERNEL_ARTIFACT
DEVICE_KERNEL_IN_IMAGEBUILDER
INCLUDE_PACKAGES
EXCLUDE_PACKAGES
FEED_NAMES
UNCHANGED_PACKAGES=official-base-release
```

If an APK required by the local allowlist was not produced, the builder fails instead of silently falling back to an unrelated local package set.

Example: [`tplink-archer_a9_v6-25.12.5`](../profiles/tplink-archer_a9_v6-25.12.5/).

## 3. `selective-source`

```text
METHOD=source
BUILD_MODE=selective-source
REPOSITORY=https://github.com/openwrt/openwrt.git
REF=v25.12.5
TARGET=x86
SUBTARGET=64
DEVICE=generic
```

Only packages selected for the firmware plus their dependencies compile from the chosen source tree. This mode does not enable the broad `CONFIG_ALL*` package universe.

It may be used with an exact release, as in [`generic-x86_64-25.12.5`](../profiles/generic-x86_64-25.12.5/), or a moving stable branch, as in [`tplink-archer_a9_v6-25.12`](../profiles/tplink-archer_a9_v6-25.12/).

## 4. `full-source`

`full-source` accepts the same source machinery but enables the broad package universe with `CONFIG_ALL=y`, `CONFIG_ALL_KMODS=y`, and `CONFIG_ALL_NONSHARED=y`.

Example: [`generic-x86_64-snapshot`](../profiles/generic-x86_64-snapshot/), which follows OpenWrt `main`.

## SDK selection

SDK selection does not expand the final package scope. `release-patched` requires an exact-release SDK; other source modes can build without one.

`SDK=auto` resolves an official SDK when compatibility can be proven from an exact release (`BASE_REF` for `release-patched`, or exact `REF` for other source modes). For arbitrary refs it safely falls back to building the target toolchain from source.

`SDK=none` explicitly disables SDK reuse for source modes that support building their own toolchain. `release-patched` requires an exact-release SDK.

`SDK_URL=...` pins an exact SDK and is mutually exclusive with `SDK`. Catalog validation additionally requires a release URL to match an exact `X.Y.Z` profile and rejects point-release SDK URLs for moving `X.Y` profiles.

## Firmware variants

The base build uses OpenWrt defaults and dynamically resolved Firmware Selector extras. Each optional `<name>.pkg` file independently adds packages or excludes them with a leading `-`. No inheritance or references between variants are supported. Names use lowercase letters, digits, hyphens or underscores; `all`, `base` and `vanilla` are reserved. Duplicate or conflicting entries in one file are rejected; repetition across files is allowed.

```text
# mesh.pkg
batctl-full
kmod-batman-adv
luci-proto-batman-adv
-wpad-basic-mbedtls
wpad-mbedtls
```


## `feeds`

The `feeds` file is required in every profile, but its contents may be empty or comments only. Source profiles use it for additional OpenWrt feed declarations (`src-git`, `src-git-full`, `src-link`, or `src-cpy`); OpenWrt's default feeds come from the source tree and need no declaration. ImageBuilder profiles keep the file for the common layout but do not use it.

For `release-patched` and `selective-source` profiles without `git-packages`, the builder updates configured feeds and asks OpenWrt to install the packages selected by name in the selected `.pkg` file; OpenWrt handles their feed dependencies. The author need not map each selected package to a feed. Feed indexing still scans the whole feed, so an unselected package such as `telegraf` can appear under `Collecting package info` without being installed in the source tree or included in the firmware. `full-source` registers all packages from its configured feeds; profiles with `git-packages` also register all feeds before importing those packages.

`FEED_NAMES` is an optional **setting** in `settings`, not a replacement for the required `feeds` file. If present, it limits feed updates (and `full-source` feed registration); omit it to update all configured feeds and let OpenWrt find selected packages by name. In non-full builds with `git-packages`, the builder ignores `FEED_NAMES` and updates all feeds.

## `git-packages`

Source profiles may import package directories directly from Git using:

```text
REPOSITORY [REF] [PATH]
```

The package must still be selected through the selected `.pkg` file to enter the firmware.

## Embedded files

Optional `files/` content is copied into the generated filesystem. Symlinks are rejected by the catalog validator so profile content remains explicit and portable.

## Catalog validation and GitHub Actions

Run:

```bash
python3 scripts/validate-profile-catalog.py
python3 tests/test_profile_catalog.py
```

The normal validation workflow runs these checks automatically. The build workflow has a manually maintained `profile` choice list in `.github/workflows/build.yml`. Add, remove, or rename the corresponding option in the same pull request as a profile change; update the workflow default if needed. Catalog validation checks profile contents and names, but does not enforce which options are exposed in the build workflow.

See [`profiles/README.md`](../profiles/README.md) for the contribution contract and [`docs/usage.md`](usage.md) for Docker commands.


## Base and variant builds

The legacy `packages` file is no longer supported. The base uses OpenWrt defaults and dynamically resolved Firmware Selector extras; optional named `.pkg` files independently describe additions and exclusions. Set `BUILD_BASE=false` to suppress the base output and `VARIANTS=ccc`, `VARIANTS=mesh,extended`, or `VARIANTS=all` to select additional images. Both settings are optional; the default is base only. At least one image must be enabled. The CLI and workflow accept an optional variant override (`base`, `all`, or a single name). Explicit `all` overrides the profile selection and includes the base. Outputs are isolated under `artifact/<build-id>/` (or the chosen output root), with a separate BUILD_INFO and GitHub Release per image. Base IDs use the profile name; additional builds append the variant name. Release tags retain the timestamp/run number and append the variant suffix. For `release-patched`, the builder prepares one source checkout, feed set, official SDK and ImageBuilder per invocation. Each selected firmware receives an independent OpenWrt configuration; metadata resolves its explicit source-target outputs. The SDK compiles the union of those explicit outputs once, not the union of all runtime packages. The kernel source download is restricted to the device DTS pipeline. The patched device kernel is prepared once. Each image receives only its own custom APK selection; the original ImageBuilder package contents are restored between images. Other runtime packages remain official binary packages. The standalone ImageBuilder method also shares its extracted ImageBuilder between variants. Full-source and selective-source still isolate build configurations. The workflow enables the download cache across runs; moving snapshot archives bypass persistent URL caching.


## Firmware Selector package defaults

The base includes OpenWrt target/device defaults plus Firmware Selector ASU extras. At build time the builder reads the deployed `config.js` (with the official GitHub source and last validated global cache as fallbacks), parses `asu_extra_packages` as data without executing JavaScript, and queries the optional `device_packages.json` map (HTTP 404 means no device extras). A variant's exclusions override these extras and duplicate inclusions are removed. The same resolved selection is passed to all four build modes; `BUILD_INFO` records `SELECTOR_EXTRA_PACKAGES`, `SELECTOR_DEVICE_PACKAGES`, `SELECTOR_CONFIG_SOURCE`, `SELECTOR_DEVICE_SOURCE` and effective inclusions/exclusions. Missing or invalid configuration fails explicitly rather than silently dropping packages. The device map is not replaced with example data. Source targets and shared build preparation are unchanged.
