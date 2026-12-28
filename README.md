# OpenWrt Builder

Reusable OpenWrt firmware builder powered by Docker and GitHub Actions.

The canonical explanation of build modes lives under [`docs/`](docs/). Public build profiles live under [`profiles/`](profiles/) and are selected by versioned profile ID.

## Profile IDs

A profile records a device, OpenWrt version, build strategy and optional package variants. Its folder name is the public profile ID. A single profile can produce multiple firmware images. Names follow:

```text
<vendor>-<model>-<X.Y.Z|X.Y|snapshot>
```

Examples:

```text
tplink-archer_a9_v6-25.12.5   # exact OpenWrt release
tplink-archer_a9_v6-25.12     # moving OpenWrt 25.12 stable branch
generic-x86_64-snapshot        # OpenWrt main/snapshot
```

The vendor and model are lowercase; separate words within the model with underscores (for example `tplink-archer_a9_v6-25.12.7`). Use `generic` when hardware has no vendor. Build implementation is not part of the public profile name. `imagebuilder`, `release-patched`, `selective-source`, and `full-source` remain settings inside each profile.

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

## Firmware variants

A profile defines how to build firmware. A variant defines which packages to add or remove from the base. These are independent concepts: any supported build mode can produce variants.

The base contains the OpenWrt target and device defaults, plus extras resolved dynamically from the official Firmware Selector. Hardware patches declared by the profile also apply to the base. Each optional `<name>.pkg` file describes an independent package delta; variants do not inherit from each other.

```ini
# settings: generate Base and CCC
BUILD_BASE=true
VARIANTS=ccc
```

```text
# example mesh.pkg
-wpad-basic-mbedtls
wpad-mbedtls
batctl-full
kmod-batman-adv
luci-proto-batman-adv
```

Omit both settings to build only the base. Set `BUILD_BASE=false` to skip the base, or `VARIANTS=all` to select every named variant. Each output has its own firmware files and BUILD_INFO. Successful builds on `main` publish a separate GitHub Release per output. Base IDs have no variant suffix; custom IDs end in the file name (without `.pkg`). Base firmware filenames retain the OpenWrt convention, while named variants also include `-<variant>` after the device image prefix (for example, `...-tplink_archer-a9-v6-ccc-squashfs-sysupgrade.bin`).

The builder shares preparation and explicit patched compilation across release-patched variants, and shares the ImageBuilder for ImageBuilder variants. Other source modes isolate their compilation configurations. See [variant configuration](docs/profiles.md#firmware-variants), [usage examples](docs/usage.md#select-firmware-variants) and the [profile catalog](profiles/README.md).

## Reference profiles

| Profile | Build mode | Default outputs |
| --- | --- | --- |
| [`tplink-archer_a9_v6-25.12.5`](profiles/tplink-archer_a9_v6-25.12.5/) | release-patched | Base |
| [`tplink-archer_a9_v6-25.12.6`](profiles/tplink-archer_a9_v6-25.12.6/) | release-patched | Base, CCC |
| [`tplink-archer_a9_v6-25.12.7`](profiles/tplink-archer_a9_v6-25.12.7/) | release-patched | Base, CCC |
| [`tplink-archer_a9_v6-25.12`](profiles/tplink-archer_a9_v6-25.12/) | selective-source | Base, Mesh, Extended |
| [`linksys-velop_whw03_v2-25.12.5`](profiles/linksys-velop_whw03_v2-25.12.5/) | ImageBuilder | Base |
| [`linksys-velop_whw03_v2-25.12.6`](profiles/linksys-velop_whw03_v2-25.12.6/) | ImageBuilder | CCC |
| [`linksys-velop_whw03_v2-25.12.7`](profiles/linksys-velop_whw03_v2-25.12.7/) | ImageBuilder | CCC |
| [`generic-x86_64-24.10.5`](profiles/generic-x86_64-24.10.5/) | ImageBuilder | Base, Mesh, Extended |
| [`generic-x86_64-25.12.5`](profiles/generic-x86_64-25.12.5/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-25.12.6`](profiles/generic-x86_64-25.12.6/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-25.12.7`](profiles/generic-x86_64-25.12.7/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-snapshot`](profiles/generic-x86_64-snapshot/) | full-source | Base, Mesh, Extended |

## Docker execution

OpenWrt Builder always runs inside Docker, locally and in GitHub Actions. Running `scripts/build.py` directly on the host is not a supported firmware-build path. Docker is the portable execution boundary so Windows, macOS, Linux and CI use the same Linux build environment and builder implementation.

The upstream image is:

```text
docker.io/demonccc/openwrt-builder:latest
```

The repository checkout is mounted into `/workspace`; builder code and profiles are not baked into the image.

For commands, see [`docs/usage.md`](docs/usage.md). For image architecture and Docker Hub publishing, see [`docs/docker.md`](docs/docker.md).

## GitHub Actions profile selector

The build workflow runs inside the selected builder Docker image and invokes `python3 scripts/build.py` directly; it does not start Docker inside the job. The generated `artifact/` directory remains in the Actions workspace and is uploaded for every successful build (14-day retention). Only builds from `main` create GitHub Releases and tags, pointing to the exact build commit; builds from other refs are downloadable from the workflow run's **Artifacts** section.

Leave the optional `variant` input empty to use profile settings, or specify `base`, `all`, or a single variant name. The default profile is `tplink-archer_a9_v6-25.12.7`.

The build workflow has a manually maintained `profile` choice dropdown. When adding, removing, or renaming a profile, update the options in `.github/workflows/build.yml` in the same pull request. Profile catalog validation remains independent of the dropdown.

## License

MIT
