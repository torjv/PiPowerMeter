"""Build script for cs5463_isr C extension.

Usage:
    python setup.py build_ext --inplace
"""

from setuptools import setup, Extension

module = Extension(
    "cs5463_isr",
    sources=["cs5463_isr.c"],
    extra_compile_args=["-O2", "-Wall"],
)

setup(
    name="cs5463_isr",
    version="1.0",
    description="CS5463 ISR waveform capture via sysfs GPIO + SPI ioctl",
    ext_modules=[module],
)
