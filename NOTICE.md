# Field Label / 影像标注台

Field Label is distributed under the GNU General Public License, version 3. See [LICENSE](LICENSE).

This project is a modified manual desktop annotation profile. It includes source files from [CVHub520/X-AnyLabeling v4.3.4](https://github.com/CVHub520/X-AnyLabeling/tree/52017c623014d5c8f23bce90761d9f1df9a8a9e1), commit `52017c623014d5c8f23bce90761d9f1df9a8a9e1`. Credit and copyright in the original components belong to the X-AnyLabeling authors and contributors. This is an independent adaptation.

- The included subset under `anylabeling/` provides the Qt Canvas, Shape and their utilities. The top-level package, labeling utility and widget initializers were reduced to manual-only imports on 2026-12-26. The original full launcher, model manager, inference engines and weights are not distributed here.
- On 2026-12-14 the GF-2 review profile added synchronized manual review and polygon-ring editing on top of the upstream canvas. On 2026-12-26 Field Label adapted that profile in `labeler/canvas.py` and `labeler/ui.py` and replaced the fixed review workflow with independent binary annotations for each date, generic folder matching, local raster display, paired XOR masks, editing and export tests.
- Runtime packages in `requirements.txt` are installed separately under their own licenses. No field data, model weights or external basemap are needed for the tests.
