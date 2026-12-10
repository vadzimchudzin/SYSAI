# TM3AI4 and TM3AI4G: native kit prerequisite

Neither SKU is supplied by this offline kit. The local project inventory yielded
only these TM3 devices on `IO_Bus`: TM3DI16K, TM3DI32K, TM3DQ16TK, and TM3DQ32TK.
No analog native project device object was recovered. References to
`MSD.TM2-3.ExpansionBus.TM3AI4_G` in the XML exports appear in the bus
interface list, not as installed module instances.

The local Machine Expert V2.2 vendor repository supplied `Devices/51418/101a
0431/1.0.2.2/device.xml` (SHA-256
`4c99f4c8f96ce51f6b270a0b9d3652f7bc0b3dd79c52a6d5e56a6d8d897ee54f`). Its type,
ID, version, and order label are `51418`, `101a 0431`, `1.0.2.2`, and `TM3AI4/G`.
The description explicitly distinguishes screw (`TM3AI4`) and spring
(`TM3AI4G`) terminals. The four data inputs are `IW0` through `IW3`, typed
`std:INT`, with parameter IDs 4096–4099. Separate per-channel configuration
parameters 1000–1003 include range mode, unit, minimum, maximum, input filter,
and sampling. This is descriptor evidence, not a readback of project settings.

Before enabling native composition, obtain a genuine `.project` saved with the
module installed on the target controller's `IO_Bus`. Also obtain independent
BOM or nameplate evidence of the physical SKU: the common IDE order label does
not establish it. Record bus position and approved settings for every channel.
Verify identity, position, channel IDs/types/direction, and settings after
saving and reopening the composed project. Do not infer settings from vendor
defaults, rename digital objects, or substitute one physical SKU for the other.
The offline contract packager currently accepts only BOOL bindings. Analog
bindings and a separate Machine Expert open/compile remain unverified.
