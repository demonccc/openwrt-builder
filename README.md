# OpenWrt Builder

Reusable OpenWrt firmware builder powered by Docker and GitHub Actions.

The canonical explanation of build modes lives under [`docs/`](docs/). Public build profiles live under [`profiles/`](profiles/) and are selected by versioned profile ID.

## Profile IDs

A profile records an OpenWrt version, selected packages, source repositories and image build settings. Its folder name is the public build ID. Names follow:

```text
<vendor>-<model>-<X.Y.Z|X.Y|snapshot>
```

Examples:

```text
tplink-archer_a9_v6-25.12.5   # exact OpenWrt release
tplink-archer_a9_v6-25.12     # moving OpenWrt 25.12 stable branch
generic-x86_64-snapshot        # OpenWrt main/snapshot
```

The vendor and model are lowercase; separate words within the model with underscores (for example `tplink-archer_a9_v6-25.12.6`). Use `generic` when hardware has no vendor. Build implementation is not part of the public profile name. `imagebuilder`, `release-patched`, `selective-source`, and `full-source` remain settings inside each profile.

The profile catalog is validated in CI. The validator checks required files, settings/package/feed syntax, and consistency between the version encoded in the profile ID and `REF`, `BASE_REF`, SDK/ImageBuilder release URLs. See [`profiles/README.md`](profiles/README.md).

## Build modes

| Mode | What it compiles |
| --- | --- |
| **ImageBuilder** | Nothing from source; assembles firmware from prebuilt OpenWrt artifacts |
| **`release-patched`** | Patched device image and explicitly affected package roots built with the official SDK; the kernel and unchanged userspace come from the exact base release |
| **`selective-source`** | Only packages selected for the firmware plus their dependencies |
| **`full-source`** | The broad package universe from source, optionally limited by selected feeds |

`release-patched` enforces that boundary: the SDK may resolve and build the dependency closure needed to compile an explicitly patched root, but only the explicit local APK allowlist is injected into the official ImageBuilder matching `BASE_REF`. The device artifact reuses the official kernel with the patched DTS. `BUILD_INFO` records the injected package set and device artifact. See [`docs/usage.md`](docs/usage.md#dependency-expansion-and-troubleshooting) when a build appears to compile more than expected.

`SDK` controls build tooling, not package scope. `release-patched` requires the exact-release SDK. See [`docs/profiles.md`](docs/profiles.md).

## Reference profiles

| Profile | Mode | Purpose |
| --- | --- | --- |
| [`tplink-archer_a9_v6-25.12.5`](profiles/tplink-archer_a9_v6-25.12.5/) | `release-patched` | Archer A9 v6 on exact `v25.12.5 + QCN5502` |
| [`tplink-archer_a9_v6-25.12`](profiles/tplink-archer_a9_v6-25.12/) | `selective-source` | Archer A9 v6 following the custom OpenWrt 25.12 stable-derived branch |
| [`linksys-velop_whw03_v2-25.12.5`](profiles/linksys-velop_whw03_v2-25.12.5/) | ImageBuilder | Linksys Velop WHW03 v2 on OpenWrt 25.12.5 |
| [`generic-x86_64-24.10.5`](profiles/generic-x86_64-24.10.5/) | ImageBuilder | Generic x86/64 on OpenWrt 24.10.5 |
| [`generic-x86_64-25.12.5`](profiles/generic-x86_64-25.12.5/) | `selective-source` | Generic x86/64 on exact OpenWrt 25.12.5 source |
| [`generic-x86_64-snapshot`](profiles/generic-x86_64-snapshot/) | `full-source` | Generic x86/64 following OpenWrt main |

## Docker execution

OpenWrt Builder always runs inside Docker, locally and in GitHub Actions. Running `scripts/build.py` directly on the host is not a supported firmware-build path. Docker is the portable execution boundary so Windows, macOS, Linux and CI use the same Linux build environment and builder implementation.

The upstream image is:

```text
docker.io/demonccc/openwrt-builder:latest
```

The repository checkout is mounted into `/workspace`; builder code and profiles are not baked into the image.

For commands, see [`docs/usage.md`](docs/usage.md). For image architecture and Docker Hub publishing, see [`docs/docker.md`](docs/docker.md).

## GitHub Actions profile selector

The build workflow runs inside the selected builder Docker image and invokes `python3 scripts/build.py` directly; it does not start Docker inside the job. The generated `artifact/` directory therefore remains in the Actions workspace for upload and release creation.

The build workflow has a manually maintained `profile` choice dropdown. When adding, removing, or renaming a profile, update the options in `.github/workflows/build.yml` in the same pull request. Profile catalog validation remains independent of the dropdown.

## License

MIT


## Base and variant builds

The legacy `packages` file is no longer supported. The base uses OpenWrt defaults and dynamically resolved Firmware Selector extras; optional named `.pkg` files independently describe additions and exclusions. Set `BUILD_BASE=false` to suppress the base output and `VARIANTS=ccc`, `VARIANTS=mesh,extended`, or `VARIANTS=all` to select additional images. Both settings are optional; the default is base only. At least one image must be enabled. The CLI and workflow accept an optional variant override (`base`, `all`, or a single name). Explicit `all` overrides the profile selection and includes the base. Outputs are isolated under `artifact/<build-id>/` (or the chosen output root), with a separate BUILD_INFO and GitHub Release per image. Base IDs use the profile name; additional builds append the variant name. Release tags retain the timestamp/run number and append the variant suffix. For `release-patched`, the builder prepares one source checkout, feed set, official SDK and ImageBuilder per invocation. Each selected firmware receives an independent OpenWrt configuration; metadata resolves its explicit source-target outputs. The SDK compiles the union of those explicit outputs once, not the union of all runtime packages. The kernel source download is restricted to the device DTS pipeline. The patched device kernel is prepared once. Each image receives only its own custom APK selection; the original ImageBuilder package contents are restored between images. Other runtime packages remain official binary packages. The standalone ImageBuilder method also shares its extracted ImageBuilder between variants. Full-source and selective-source still isolate build configurations. The workflow enables the download cache across runs; moving snapshot archives bypass persistent URL caching.


## Firmware Selector package defaults

The base includes OpenWrt target/device defaults plus Firmware Selector ASU extras. At build time the builder reads the deployed `config.js` (with the official GitHub source and last validated global cache as fallbacks), parses `asu_extra_packages` as data without executing JavaScript, and queries the optional `device_packages.json` map (HTTP 404 means no device extras). A variant's exclusions override these extras and duplicate inclusions are removed. The same resolved selection is passed to all four build modes; `BUILD_INFO` records `SELECTOR_EXTRA_PACKAGES`, `SELECTOR_DEVICE_PACKAGES`, `SELECTOR_CONFIG_SOURCE`, `SELECTOR_DEVICE_SOURCE` and effective inclusions/exclusions. Missing or invalid configuration fails explicitly rather than silently dropping packages. The device map is not replaced with example data. Source targets and shared build preparation are unchanged.
