"""Stable on-paper scan protocol, independent of application branding.

This exact payload has been printed on separators since protocol version 1.
Its historical prefix is an identifier, not the current product name. Never
rename it as part of branding; old sheets must remain readable indefinitely.
Generator and detector share the constant. The legacy PDF fixture pins the
original printed protocol independently of this module.
"""

SEPARATOR_MARKER = "FUNDSTELLE:SEPARATOR:V1"
