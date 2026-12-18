# Local mobile screenshot review

Build an offline HTML comparison with full-size original PNGs, white pixels
marking changed RGBA values, and a manifest of source revisions and image
digests. Keep captures and output outside Git. The packet is for human
inspection and grants no approval.

Start with the `before/` and `after/` directories from a two-revision
[`visual_audit.sh`](../../app/scripts/visual_audit.sh) run. The script records
the revision in each `source.json`. Supply the missing capture settings in a
separate file using values verified for each run. For example, if both runs
used the same dark English configuration, save the following as `settings.json`.

```json
{
  "before": {"width": 390, "height": 844, "dpr": 2, "theme": "dark", "locale": "en"},
  "after":  {"width": 390, "height": 844, "dpr": 2, "theme": "dark", "locale": "en"}
}
```

From the repository root, with Pillow installed and the candidate checked out,
choose an output directory that does not exist yet.

```sh
python3 tools/ui_review/packet.py /path/to/audit /path/to/packet \
  --candidate-sha "$(git rev-parse HEAD)" --settings /path/to/settings.json
python3 -B -m unittest discover -s tools/ui_review
```

For mobile `evidence.json` v1, use local copies of the two evidence directories
and add a `source.json` containing the full lowercase `sha` of each capture.
Pair images using identical, unique descriptions of the screen and state per
platform. Supply one configuration per side. You can omit `--settings` when
each `source.json` already includes all five settings. Width and height are
logical pixels. The tool checks PNG dimensions at the stated scale and any
provided frame `sha256`. It cannot verify the capture's origin independently.

Open `index.html` locally. Exit 0 means all supplied frames paired, including
changed frames. Exit 1 means incomplete evidence, with details in the HTML
and `manifest.json`. Exit 2 indicates an invocation error.
