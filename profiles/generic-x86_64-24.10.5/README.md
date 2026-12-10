# Generic x86/64 — OpenWrt 24.10.5

This profile assembles a generic x86/64 firmware from the official OpenWrt 24.10.5 ImageBuilder.

The exact release is part of the public profile ID. The catalog validator checks that the ImageBuilder URL points to the same 24.10.5 release.


## Firmware outputs

- Base: OpenWrt target/device defaults plus dynamically resolved Firmware Selector extras, with hardware patches when applicable.
- [`mesh.pkg`](mesh.pkg): BATMAN-adv and full WPAD.
- [`extended.pkg`](extended.pkg): networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. The outputs listed above are selected by `settings` when no override is supplied. See [variant configuration](../../docs/profiles.md#firmware-variants) and [build commands](../../docs/usage.md#select-firmware-variants).
