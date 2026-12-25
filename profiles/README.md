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

## Profile catalog

| Profile | Build mode | Default outputs |
| --- | --- | --- |
| [`tplink-archer_a9_v6-25.12.5`](tplink-archer_a9_v6-25.12.5/) | release-patched | Base |
| [`tplink-archer_a9_v6-25.12.6`](tplink-archer_a9_v6-25.12.6/) | release-patched | Base, CCC |
| [`tplink-archer_a9_v6-25.12.7`](tplink-archer_a9_v6-25.12.7/) | release-patched | Base, CCC |
| [`tplink-archer_a9_v6-25.12`](tplink-archer_a9_v6-25.12/) | selective-source | Base, Mesh, Extended |
| [`linksys-velop_whw03_v2-25.12.5`](linksys-velop_whw03_v2-25.12.5/) | ImageBuilder | Base |
| [`linksys-velop_whw03_v2-25.12.6`](linksys-velop_whw03_v2-25.12.6/) | ImageBuilder | CCC |
| [`linksys-velop_whw03_v2-25.12.7`](linksys-velop_whw03_v2-25.12.7/) | ImageBuilder | CCC |
| [`generic-x86_64-24.10.5`](generic-x86_64-24.10.5/) | ImageBuilder | Base, Mesh, Extended |
| [`generic-x86_64-25.12.5`](generic-x86_64-25.12.5/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-25.12.6`](generic-x86_64-25.12.6/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-25.12.7`](generic-x86_64-25.12.7/) | selective-source | Base, Mesh, Extended |
| [`generic-x86_64-snapshot`](generic-x86_64-snapshot/) | full-source | Base, Mesh, Extended |

These are the default outputs selected by each profile's settings, not a list of historical releases.

## Variant purposes

| Name | Purpose |
| --- | --- |
| Base | OpenWrt target/device defaults plus dynamically resolved Firmware Selector extras; hardware patches apply when the profile declares them |
| CCC | Device-specific custom package selection; Archer and Velop have different lists |
| Mesh | Full WPAD and BATMAN-adv |
| Extended | Networking, USB storage, MQTT and utilities; no Mesh additions |

## Create a variant

Create a file such as `mesh.pkg` in the desired profile, list package additions and exclusions (one per line), and select its name using `VARIANTS=mesh` in settings. Set `BUILD_BASE=false` only if the default build should omit the base. No global presets, inheritance or legacy packages file are supported. Repeated package names across separate variants are fine.

See [the profile reference](../docs/profiles.md#firmware-variants) for the complete settings contract and [usage](../docs/usage.md#select-firmware-variants) for build commands and release naming.
