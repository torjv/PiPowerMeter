#!/bin/bash
# Build and install the cs5463_isr C extension in-place.
# Run as the pi user (not root) from this directory.
# The .so file is placed here and picked up by cs5463.py via sys.path.

set -e
cd "$(dirname "$0")"

echo "Building cs5463_isr..."
python3 setup.py build_ext --inplace 2>&1

# Rename the versioned .so to a plain name so imports work regardless of
# CPython version (e.g. cs5463_isr.cpython-311-arm-linux-gnueabihf.so -> cs5463_isr.so)
SO=$(ls cs5463_isr.cpython-*.so 2>/dev/null | head -1)
if [ -n "$SO" ] && [ "$SO" != "cs5463_isr.so" ]; then
    ln -sf "$SO" cs5463_isr.so
    echo "Linked $SO -> cs5463_isr.so"
fi

echo "Done. Restart powermeter.service to pick up the new extension."
echo "  sudo systemctl restart powermeter"
