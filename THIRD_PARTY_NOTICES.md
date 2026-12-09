# Third-party notices

Raypage code is licensed under AGPL-3.0-only. This does not relicense third-party software, model weights, or the user's documents. Versions and package integrity hashes are recorded in `uv.lock` and `frontend/package-lock.json`.

## Code shipped in the browser

| Component | License text included here |
| --- | --- |
| React | [MIT](LICENSES/react.txt) |
| React DOM | [MIT](LICENSES/react-dom.txt) |
| React Scheduler | [MIT](LICENSES/scheduler.txt) |
| Lucide React icons | [ISC / upstream notices](LICENSES/lucide-react.txt) |

These texts are copied from the installed packages without editing. Preserve them in source and binary distributions.

## Python runtime and PDF processing

- **PyMuPDF / MuPDF:** AGPL-3.0 or a separate commercial license from Artifex. Raypage uses the open-source option. [Upstream licensing](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright). PyMuPDF 2.2 bundles its layout and PyMuPDF4LLM code; the similarly named dependency packages are compatibility placeholders. Raypage uses the PDF API and its separate RapidOCR pipeline. The main wheel includes COPYING and licenses/GNU_AFFERO_GPL_3.0.txt; these files and all distribution metadata are preserved. The empty compatibility packages contain no separate license texts. Raypage is not affiliated with Artifex.
- **FastAPI, Uvicorn, HTTPX, Argon2-CFFI, ONNX Runtime:** upstream permissive licenses; full license/copyright notices remain in their installed distributions.
- **PyOTP, qrcode and cryptography:** TOTP validation, local enrollment QR codes and authenticated encryption of MFA seeds. Their upstream license and copyright notices remain in the installed distributions.
- **RapidOCR:** Apache-2.0. Its packaged detection and orientation models are installed with the Python distribution; notices remain with that distribution.
- **Psycopg 3 and psycopg-binary:** the PostgreSQL adapter and its bundled native libraries retain their license and copyright notices in the installed distributions. The optional PostgreSQL server runs as a separate official container image with its own notices.
- **OpenCV, NumPy, Pillow and their native libraries:** their upstream license texts and third-party notices remain in the installed wheels. These include licenses other than Raypage's AGPL.
- **NetworkX, psutil, tabulate, PyYAML, Shapely, pyclipper, OmegaConf, Requests, tqdm, colorlog and six:** transitive dependencies used by PDF processing or OCR. Their individual license and copyright notices remain in the installed distributions.

The Docker image installs the locked Python packages without stripping their metadata or license files. Debian system libraries retain their notices under `/usr/share/doc`. Build tools (Node.js, npm, uv, Vite, TypeScript) have their own licenses and are not relicensed by this project. This list is a guide, not a replacement for the complete upstream notices.

## Bundled OCR recognition model

`assets/ocr/latin_PP-OCRv5_rec_mobile.onnx` is an unmodified RapidOCR conversion of a PaddleOCR Latin recognition model, distributed under Apache-2.0. Its exact source URL and SHA-256 are in [NOTICE.txt](assets/ocr/NOTICE.txt); the [Apache license](assets/ocr/LICENSE) accompanies it. The detector `PP-OCRv6_det_small.onnx` and orientation model `ch_ppocr_mobile_v2.0_cls_mobile.onnx` are supplied by the pinned RapidOCR 3.10 wheel. No model is downloaded during application startup.

## Provider services and model licenses

Hetzner API access is a separate service. Its terms and the terms of the selected hosted models are not covered by Raypage's license. Raypage does not redistribute the hosted chat or embedding model weights.
