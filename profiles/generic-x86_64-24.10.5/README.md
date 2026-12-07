# Generic x86/64 — OpenWrt 24.10.5

This profile assembles a generic x86/64 firmware from the official OpenWrt 24.10.5 ImageBuilder.

The exact release is part of the public profile ID. The catalog validator checks that the ImageBuilder URL points to the same 24.10.5 release.


## Firmware outputs

- Base: OpenWrt device defaults, with hardware patches when applicable.
- `mesh.pkg`: BATMAN-adv and full WPAD.
- `extended.pkg`: networking, USB storage, MQTT and utilities, without mesh.

Variants are independent. See [profile reference](../../docs/profiles.md) for selection and release naming.
