# TP-Link Archer A9 v6 — OpenWrt 25.12 stable

This profile follows the moving OpenWrt `openwrt-25.12` stable line through the custom `openwrt-25.12-archerA9v6` branch.

The public ID ends in `25.12` to make that rolling stable-line behavior explicit without calling it a snapshot. The catalog validator requires an `openwrt-25.12...` source ref for this form and rejects a pinned point-release SDK URL.

Internally the builder uses `selective-source`, compiling the selected firmware packages and their dependencies from that source tree. The build mode is intentionally not part of the public profile name.

For the exact OpenWrt 25.12.5 base, use [`tplink-archer_a9_v6-25.12.5`](../tplink-archer_a9_v6-25.12.5/README.md).


## Firmware outputs

- Base: OpenWrt target/device defaults plus dynamically resolved Firmware Selector extras, with hardware patches when applicable.
- [`mesh.pkg`](mesh.pkg): BATMAN-adv and full WPAD.
- [`extended.pkg`](extended.pkg): networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. The outputs listed above are selected by `settings` when no override is supplied. See [variant configuration](../../docs/profiles.md#firmware-variants) and [build commands](../../docs/usage.md#select-firmware-variants).
