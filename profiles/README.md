# OpenWrt Builder profiles

Each directory under `profiles/` is one public build profile. The directory name is the profile ID passed to `scripts/build.py` and selected from the GitHub Actions build dropdown.

## Naming contract

Profile IDs are mandatory and versioned:

```text
<vendor>-<model>-<X.Y.Z|X.Y|snapshot>
```

The vendor and model are lowercase; separate parts of the model with underscores. For vendorless targets, use `generic` (for example `generic-x86_64-snapshot`). The suffix is semantic:

- `X.Y.Z` means an exact OpenWrt release, for example `tplink-archer_a9_v6-25.12.5`.
- `X.Y` means the moving stable branch for that release line, for example `tplink-archer_a9_v6-25.12` using an `openwrt-25.12...` ref.
- `snapshot` means the OpenWrt development snapshot (`REF=main`) or a `/snapshots/` ImageBuilder.

Build implementation is deliberately not part of the public profile ID. `imagebuilder`, `release-patched`, `selective-source`, and `full-source` belong in `settings` because they describe how the firmware is produced, not which firmware profile the user selected.

## Required profile files

A profile directory has this layout:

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

`source-build-targets` is allowed only for `release-patched` profiles and is mandatory there. `files/` is optional for embedded root filesystem files. The `feeds` file is required even when no extra feeds are needed: leave it empty or with comments only. Default OpenWrt feeds are read from the source tree. `FEED_NAMES` is an optional entry in `settings` that limits feed updates, not a substitute for the `feeds` file. See [the feed behavior by build mode](../docs/profiles.md#feeds).

The catalog validator reuses the builder's normal settings/package/feed parsers and also checks the profile name against the configured OpenWrt source:

- exact release IDs must match `BASE_REF`, exact `REF`, or the ImageBuilder release URL;
- stable `X.Y` IDs must match an `openwrt-X.Y...` source ref and cannot pin a point-release SDK URL;
- `snapshot` source profiles must use `REF=main`, while snapshot ImageBuilder profiles must use `/snapshots/` URLs;
- unknown profile files, symlinks, malformed settings, duplicate packages, invalid feeds and invalid Git package declarations fail validation.

Run:

```bash
python3 scripts/validate-profile-catalog.py
python3 tests/test_profile_catalog.py
```

The normal Docker validation workflow runs these checks automatically.

## GitHub Actions dropdown

When adding, removing, or renaming a profile, edit the `profile` choices in `.github/workflows/build.yml` and commit that change with the profile. The option must match the profile directory name. If you remove the default profile, choose a new `default`. CI validates the profile catalog; workflow choices are maintained manually.

## Current examples

```text
tplink-archer_a9_v6-25.12.5
tplink-archer_a9_v6-25.12
linksys-velop_whw03_v2-25.12.5
generic-x86_64-24.10.5
generic-x86_64-25.12.5
generic-x86_64-snapshot
```


## Base and variant builds

The legacy `packages` file is no longer supported. The base uses OpenWrt defaults and dynamically resolved Firmware Selector extras; optional named `.pkg` files independently describe additions and exclusions. Set `BUILD_BASE=false` to suppress the base output and `VARIANTS=ccc`, `VARIANTS=mesh,extended`, or `VARIANTS=all` to select additional images. Both settings are optional; the default is base only. At least one image must be enabled. The CLI and workflow accept an optional variant override (`base`, `all`, or a single name). Explicit `all` overrides the profile selection and includes the base. Outputs are isolated under `artifact/<build-id>/` (or the chosen output root), with a separate BUILD_INFO and GitHub Release per image. Base IDs use the profile name; additional builds append the variant name. Release tags retain the timestamp/run number and append the variant suffix. For `release-patched`, the builder prepares one source checkout, feed set, official SDK and ImageBuilder per invocation. Each selected firmware receives an independent OpenWrt configuration; metadata resolves its explicit source-target outputs. The SDK compiles the union of those explicit outputs once, not the union of all runtime packages. The kernel source download is restricted to the device DTS pipeline. The patched device kernel is prepared once. Each image receives only its own custom APK selection; the original ImageBuilder package contents are restored between images. Other runtime packages remain official binary packages. The standalone ImageBuilder method also shares its extracted ImageBuilder between variants. Full-source and selective-source still isolate build configurations. The workflow enables the download cache across runs; moving snapshot archives bypass persistent URL caching.


## Firmware Selector package defaults

The base includes OpenWrt target/device defaults plus Firmware Selector ASU extras. At build time the builder reads the deployed `config.js` (with the official GitHub source and last validated global cache as fallbacks), parses `asu_extra_packages` as data without executing JavaScript, and queries the optional `device_packages.json` map (HTTP 404 means no device extras). A variant's exclusions override these extras and duplicate inclusions are removed. The same resolved selection is passed to all four build modes; `BUILD_INFO` records `SELECTOR_EXTRA_PACKAGES`, `SELECTOR_DEVICE_PACKAGES`, `SELECTOR_CONFIG_SOURCE`, `SELECTOR_DEVICE_SOURCE` and effective inclusions/exclusions. Missing or invalid configuration fails explicitly rather than silently dropping packages. The device map is not replaced with example data. Source targets and shared build preparation are unchanged.
