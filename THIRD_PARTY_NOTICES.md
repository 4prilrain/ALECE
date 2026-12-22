# ALECE Windows preview — third-party inventory

ALECE itself is AGPL-3.0-only (LICENSE). This inventory accompanies the ZIP;
it does not replace the license texts in it. See BUILD.txt for runtime versions
and Gerbonara attribution, and the adjacent CycloneDX file for resolved versions.

| Component / origin | Use and redistribution notes |
| --- | --- |
| CPython (python.org), including OpenSSL | Embedded runtime; see LICENSE-Python.txt and its incorporated software notices. OpenSSL 3 uses Apache-2.0. |
| PyInstaller 6.22.3 | Freezer and bootloader; GPL with bootloader exception, see LICENSE-PyInstaller.txt. |
| pywebview 6.2.1 | Windows desktop host, BSD-3-Clause, see LICENSE-pywebview.txt. Review its packaged WebView2 bridge and native redistributables separately. |
| Gerbonara 1.6.3 | Gerber/Excellon readers only, Apache-2.0. Copyright 2014 Hamilton Kibbe, 2019 Hiroshi Murayama, 2022–2023 Jan Sebastian Götte; adapted from parser.py by Paulo Henrique Silva. LICENSE-Gerbonara.txt is the Apache text copied from packaging, not upstream attribution. |
| zhoushoujianwork/easyeda-agent Skills 1.27.0 | Adapted data index, MIT, © 2026 zhoushoujianwork and contributors. See LICENSE-easyeda-agent.txt and third_party/easyeda-agent/README.md in source for scope and revision. |

Build environment inventory also includes Python dependencies such as pythonnet,
clr_loader, cffi, pycparser, bottle, proxy_tools and typing_extensions, and
packaging tools such as setuptools, altgraph, pefile, pywin32-ctypes and
pyinstaller-hooks-contrib. Installation does not imply inclusion in the EXE.
Check the actual frozen payload and preserve any additional required notices
before publication. The builder excludes `serial` (optional pyserial 3.5).
LCEDA, model weights, external tools and the system WebView2 runtime are not
supplied by this release process.
