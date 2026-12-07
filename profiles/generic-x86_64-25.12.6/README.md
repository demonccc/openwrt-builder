# Generic x86/64 — OpenWrt 25.12.6

This profile builds a generic x86/64 firmware from the exact OpenWrt `v25.12.6` source using the `selective-source` mode and an explicit matching 25.12.6 SDK.

The public profile ID exposes the device family and OpenWrt version; the build strategy stays in `settings`.


## Firmware outputs

- Base: OpenWrt device defaults, with hardware patches when applicable.
- `mesh.pkg`: BATMAN-adv and full WPAD.
- `extended.pkg`: networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. See [profile reference](../../docs/profiles.md) for selection and release naming.
