# Generic x86/64 — OpenWrt 25.12.5

This profile builds a generic x86/64 firmware from the exact OpenWrt `v25.12.5` source using the `selective-source` mode and an explicit matching 25.12.5 SDK.

The public profile ID exposes the device family and OpenWrt version; the build strategy stays in `settings`.


## Firmware outputs

- Base: OpenWrt target/device defaults plus dynamically resolved Firmware Selector extras, with hardware patches when applicable.
- [`mesh.pkg`](mesh.pkg): BATMAN-adv and full WPAD.
- [`extended.pkg`](extended.pkg): networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. The outputs listed above are selected by `settings` when no override is supplied. See [variant configuration](../../docs/profiles.md#firmware-variants) and [build commands](../../docs/usage.md#select-firmware-variants).
