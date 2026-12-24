"""The old path of src/minni_code/install/winicon.py, kept on purpose.

A MinniCode installed before the move (0.21.0 and older) ends an update by running
`python -m minni_code.winicon <launchers>` with the NEW install's Python, to stamp the icon
on its launchers (winuv.icon_command). Without this file that step fails for everyone who
updates across the move. It stays for good: such an install may skip versions and update
straight to any later one, so no release is "late enough" to drop it
(tests/install/test_winicon.py pins it).
"""

import sys

from minni_code.install.winicon import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
