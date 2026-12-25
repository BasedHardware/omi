# Temporary: pictures for one approval

Every screen the phone change set alters, before and after, in light, dark, large text and on a small
phone. Invented data. Delete this folder after the approval; nothing reads it.

To draw them again, copy `visible_changes_render_test.dart.txt` to
`app/test/visual_changes/visible_changes_render_test.dart` and, in `app/`, run
`flutter test --dart-define=OMI_RENDER_OUTPUT=<dir> test/visual_changes`. For the "before" half, do the
same on the older revision with `--dart-define=OMI_RENDER_BEFORE=true` as well.

"Message placed on the page" means the picture test shows the message itself; the action that causes it
is covered by a unit or widget test. Black blocks and striped boxes are letters and emoji that the test
machine has no font for. The yellow and black stripes at large text are rows that were already too wide.
