// Account-scoped UI approval. All inputs are API data, never executable PR code.
const {setTimeout: delay} = require('node:timers/promises');
const ACTOR_ID = 9387252; // Git-on-my-level, stable across login renames.
const NIK_ID = 43514161; // kodjima33
const PETER_ID = 20745917; // Nizarius
const ARYAN_ID = 106255197; // aryanorastar
const EXEMPT_PR_AUTHOR_IDS = new Set([PETER_ID, NIK_ID, ARYAN_ID]);
const APPROVER_IDS = new Set([NIK_ID, ACTOR_ID, ARYAN_ID]);
const APPROVER_NAMES = new Map([[NIK_ID, 'Nik'], [ACTOR_ID, 'David'], [ARYAN_ID, 'Aryan']]);
// Path rules shared with check_ui_evidence.py.
const UI_PATHS = require('./ui-paths.json');
const APPROVAL_GATE_FILES = new Set([
  '.github/scripts/ui-author-approval.cjs',
  '.github/scripts/ui-paths.json',
  '.github/workflows/ui-author-approval.yml',
]);
// Exact default outputs of backend/scripts/generate_{ts,swift}_openapi_types.py.
// Keep this bounded: other generated files can still contain UI.
const GENERATED_API_FILES = new Set(UI_PATHS.generated_api_files);
const STATUS = 'UI author approval';
const READY = 'Checking account-scoped UI approval';
const REQUESTING = 'Requesting UI approval evaluation';
const BOT_LOGIN = 'github-actions[bot]';
const MARKER_PREFIX = '<!-- ui-author-approval:git-on-my-level';
const isActor = user => user?.id === ACTOR_ID;
// Test sources never ship, so a change to one cannot change what a user sees.
const TEST_SOURCE = new RegExp(UI_PATHS.test_source);
// Internal tools (admin.omi.me) are not customer UI.
const isInternalUI = path => UI_PATHS.internal_ui_prefixes.some(prefix => path.startsWith(prefix));
// Desktop surfaces (macOS, Windows) are currently exempt from human UI review.
const isExemptUI = path => (UI_PATHS.exempt_ui_prefixes || []).some(prefix => path.startsWith(prefix));
// Deleting a file that never ships (demo projects, build scripts) changes nothing a user sees.
const NON_SHIPPED_PREFIXES = UI_PATHS.non_shipped_removal_prefixes;
const nonShippedRemoval = f => f.status === 'removed' && !f.previous_filename
  && NON_SHIPPED_PREFIXES.some(prefix => f.filename.startsWith(prefix));
// String tables: app_en.arb is the source; every other locale is a translation of it.
const L10N_EN_SOURCE = UI_PATHS.l10n.english_source;
const L10N_LOCALE_FILE = new RegExp(UI_PATHS.l10n.locale_file);
const nonEnglishLocale = path => {
  const locale = path.match(L10N_LOCALE_FILE)?.[1];
  return !!locale && locale !== 'en' && !locale.startsWith('en_');
};
// Strip Swift line (//) and nested block (/* ... */) comments outside string
// literals so doc comments naming views do not trigger UI gating. Returns the
// original source on any unclosed comment or literal (fail closed).
const stripSwiftComments = source => scanSwift(source, false) ?? source;
// The same scan with every string-literal character (delimiters included) masked
// as STRING_MASK, newlines kept, so line N of the result is line N of the source.
// Null on any unclosed comment or literal.
const STRING_MASK = '\u0001';
const swiftCodeLines = source => scanSwift(source, true)?.split('\n') ?? null;
function scanSwift(source, mask) {
  let out = '';
  const n = source.length;
  const str = text => { out += mask ? text.replace(/[^\n]/g, STRING_MASK) : text; };
  // Stack of active string-interpolation contexts: {hashes, multi, parens}.
  const interp = [];
  const scanString = (i, hashes, multi) => {
    const close = (multi ? '"""' : '"') + '#'.repeat(hashes);
    const interpPrefix = '\\' + '#'.repeat(hashes) + '(';
    while (i < n) {
      if (source.startsWith(close, i)) {
        str(close);
        return i + close.length;
      }
      if (source.startsWith(interpPrefix, i)) {
        str(interpPrefix);
        interp.push({hashes, multi, parens: 1});
        return i + interpPrefix.length;
      }
      if (!multi && source[i] === '\n') return -1;
      if (hashes === 0 && source[i] === '\\') {
        if (i + 1 >= n) return -1;
        str(source[i] + source[i + 1]);
        i += 2;
        continue;
      }
      str(source[i]);
      i++;
    }
    return -1;
  };
  for (let i = 0; i < n;) {
    const ch = source[i];
    // Closing parenthesis that ends an active string interpolation resumes the outer string.
    if (interp.length > 0) {
      if (ch === '(') {
        interp[interp.length - 1].parens++;
        out += ch;
        i++;
        continue;
      }
      if (ch === ')') {
        const top = interp[interp.length - 1];
        top.parens--;
        out += ch;
        i++;
        if (top.parens === 0) {
          interp.pop();
          i = scanString(i, top.hashes, top.multi);
          if (i < 0) return null;
        }
        continue;
      }
    }
    // Raw string literals: #"..."#, #"""..."""#, ##"..."##, etc.
    if (ch === '#') {
      let hashes = 0;
      while (i + hashes < n && source[i + hashes] === '#') hashes++;
      if (source[i + hashes] === '"') {
        const multi = source.startsWith('"""', i + hashes);
        const openLen = hashes + (multi ? 3 : 1);
        str(source.slice(i, i + openLen));
        i = scanString(i + openLen, hashes, multi);
        if (i < 0) return null;
        continue;
      }
    }
    // Standard single-line and multi-line string literals.
    if (ch === '"') {
      const multi = source.startsWith('"""', i);
      const openLen = multi ? 3 : 1;
      str(source.slice(i, i + openLen));
      i = scanString(i + openLen, 0, multi);
      if (i < 0) return null;
      continue;
    }
    // Line comment.
    if (ch === '/' && source[i + 1] === '/') {
      i += 2;
      while (i < n && source[i] !== '\n') i++;
      out += ' ';
      continue;
    }
    // Nested block comment.
    if (ch === '/' && source[i + 1] === '*') {
      let depth = 1;
      i += 2;
      while (i < n && depth > 0) {
        if (source[i] === '/' && source[i + 1] === '*') { depth++; i += 2; }
        else if (source[i] === '*' && source[i + 1] === '/') { depth--; i += 2; }
        else { if (source[i] === '\n') out += '\n'; i++; }
      }
      if (depth !== 0) return null;
      out += ' ';
      continue;
    }
    out += ch;
    i++;
  }
  return interp.length === 0 ? out : null;
}
// A macOS Swift file is UI when it declares an AppKit or UIKit view type, or
// imports a UI framework and uses anything from it that can draw. Importing
// AppKit for NSWorkspace or SwiftUI for ObservableObject alone is not UI.
// Comments are stripped first so doc comments referencing views stay out, while
// arbitrary data structs (e.g. CallAudioBrowserWindow, ChatSystemPromptStyle)
// no longer match by name suffix alone.
const SWIFT_UI_TYPE = /:\s*(?:[\w.]+\s*,\s*)*(?:NSView|NSViewController|NSPanel|NSWindow|UIView|UIViewController)\b/;
const SWIFT_UI_IMPORT = /\bimport\s+(?:SwiftUI|AppKit|Cocoa|UIKit)\b/;
const SWIFT_UI_USE = new RegExp([
  // SwiftUI protocol conformances, return types, and view/window extensions.
  '(?::|->)\\s*(?:some\\s+|any\\s+)?(?:[\\w.]+\\s*,\\s*)*(?:View|ViewModifier|Shape|InsettableShape|ShapeStyle|ButtonStyle|PrimitiveButtonStyle|ToggleStyle|LabelStyle|TextFieldStyle|PickerStyle|ProgressViewStyle|MenuStyle|Scene|App|NSViewRepresentable|NSViewControllerRepresentable|UIViewRepresentable|UIViewControllerRepresentable)\\b',
  '\\bextension\\s+(?:View|Scene|Shape|ViewModifier|[A-Z]\\w*(?:View|Window|Panel|ViewController|WindowController|Sheet|Popover|Toolbar|HostingController|HostingView))\\b',
  '\\b(?:AnyView|ForEach|TupleView|ModifiedContent|EquatableView|SubscriptionView|TimelineView|AsyncImage|ContentUnavailableView|LabeledContent|Gauge|ViewModifier|ButtonStyle|PrimitiveButtonStyle|ToggleStyle|LabelStyle|TextFieldStyle|PickerStyle|ProgressViewStyle|MenuStyle|NSViewRepresentable|NSViewControllerRepresentable|UIViewRepresentable|UIViewControllerRepresentable|NSHostingView|NSHostingController|UIHostingController|WindowGroup|MenuBarExtra|ProgressView|ScrollView|TabView|EmptyView|NavigationView|NavigationSplitView|DisclosureGroup|ColorPicker|DatePicker|ShareLink|PhotosPicker)\\b',
  // SwiftUI value types, used as a call, a member access or a type.
  '\\b(?:Text|Image|Color|Font|Label|Button|Toggle|Menu|Picker|Slider|Stepper|TextField|SecureField|TextEditor|Alert|NavigationStack|NavigationLink|Animation|AnyTransition|Canvas|Path|LinearGradient|RadialGradient|Material|Divider|Spacer|Group|Form|List|LazyVStack|LazyHStack|VStack|HStack|ZStack|Grid|Table|Section|Link|GeometryReader|GeometryProxy|ScrollViewReader)\\s*[(.<{]',
  '(?::|->)\\s*(?:some\\s+|any\\s+)?(?:\\[?)(?:(?:AnyView|Text|Image|Color|Font|Label|Animation|App|Shape|InsettableShape|ShapeStyle)\\b|Binding<)',
  // AppKit and UIKit drawing/control types.
  '\\bNS(?:App|Application|View|ViewController|Window|WindowController|Panel|OpenPanel|SavePanel|Alert|Menu|MenuItem|Popover|Toolbar|Button|SegmentedControl|ComboBox|PopUpButton|Slider|Stepper|ProgressIndicator|TabView|SplitView|CollectionView|Box|ClipView|Color|Font|Image|Cursor|Screen|Event|Responder|Text\\w*|Control|Table\\w*|Outline\\w*|Scroll\\w*|Stack\\w*|Visual\\w*|Hosting\\w*|Animation\\w*|Appearance|StatusBar|StatusItem|Graphics\\w*|Bezier\\w*|Attributed\\w*|Dock\\w*|Drag\\w*)\\b',
  '\\bUI(?:Application|View|ViewController|Window|Button|Label|Image|Color|Font|Control|AlertController|HostingController|HostingView|Screen|Event|Responder|NavigationController|TabBarController|Sheet\\w*)\\b',
  '@(?:ViewBuilder|State|StateObject|Binding|Environment|EnvironmentObject|ObservedObject|FocusState|SceneStorage|Namespace|main)\\b',
  '#Preview|\\bPreviewProvider\\b|\\bwithAnimation\\b',
  // Geometry: a file that computes sizes, positions or radii decides what is drawn even when a view elsewhere draws it.
  '\\b(?:CGFloat|CGSize|CGPoint|CGRect|CGVector|CGAffineTransform|CGColor|CGPath|CGContext|NSRect|NSSize|NSPoint|NSEdgeInsets|EdgeInsets|Angle|UnitPoint|Alignment)\\b',
  '\\.(?:font|padding|frame|foregroundColor|foregroundStyle|background|overlay|opacity|sheet|alert|popover|toolbar|onTapGesture|onAppear|animation|cornerRadius|shadow|offset)\\(',
].join('|'));
function swiftUI(source) {
  const code = stripSwiftComments(source);
  return SWIFT_UI_TYPE.test(code) || (SWIFT_UI_IMPORT.test(code) && SWIFT_UI_USE.test(code));
}
// AppState and capture/service/store files hold state that views observe, so the
// whole-file scan sees SwiftUI in them (#28489: three non-UI lines in
// AppState.swift). Such a file is released when it declares no view type and its
// patch, checked line by line against both immutable sides, changes no line that
// uses a drawing API, a @Published property or a string literal. Any unreadable
// source, malformed or truncated patch, or rename fails closed.
const SWIFT_STATE_FILE = /^desktop\/macos\/Desktop\/Sources\/(?:.*\/)?(?:AppState|AppState\+[^/]+|[^/]*(?:Service|Manager|Store|Monitor)|[^/]*Capture[^/]*)\.swift$/;
const SWIFT_VIEW_CONFORMANCE = /(?::|->)\s*(?:some\s+|any\s+)?(?:[\w.]+\s*,\s*)*(?:View|ViewModifier|Shape|InsettableShape|ShapeStyle|ButtonStyle|PrimitiveButtonStyle|ToggleStyle|LabelStyle|TextFieldStyle|PickerStyle|ProgressViewStyle|MenuStyle|Scene|App|NSViewRepresentable|NSViewControllerRepresentable|UIViewRepresentable|UIViewControllerRepresentable)\b|\b(?:var|func)\s+body\s*[:(]|@ViewBuilder\b/;
const SWIFT_STATE_LINE_UI = new RegExp(`(?:${SWIFT_UI_USE.source})|(?:${SWIFT_UI_TYPE.source})|@Published\\b|${STRING_MASK}`);
function swiftStateHunksInert(file, baseSource, headSource) {
  if (!SWIFT_STATE_FILE.test(file.filename) || isUI(file.filename) || file.previous_filename
      || !['modified','added','removed'].includes(file.status) || typeof file.patch !== 'string') return false;
  const sides = [file.status === 'added' ? '' : baseSource, file.status === 'removed' ? '' : headSource];
  if (sides.some(source => typeof source !== 'string')) return false;
  const raw = sides.map(source => source.split('\n'));
  const code = sides.map(swiftCodeLines);
  if (code.some(lines => lines === null
      || SWIFT_UI_TYPE.test(lines.join('\n')) || SWIFT_VIEW_CONFORMANCE.test(lines.join('\n')))) return false;
  let oldLine = 0, newLine = 0, oldLeft = 0, newLeft = 0, changed = 0;
  for (const line of file.patch.split('\n')) {
    const header = line.match(/^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/);
    if (header) {
      if (oldLeft || newLeft) return false;
      oldLine = Number(header[1]) - 1; oldLeft = header[2] === undefined ? 1 : Number(header[2]);
      newLine = Number(header[3]) - 1; newLeft = header[4] === undefined ? 1 : Number(header[4]);
      continue;
    }
    if (line.startsWith('\\')) continue;
    const sign = line[0], text = line.slice(1);
    if (sign === ' ' && oldLeft > 0 && newLeft > 0
        && raw[0][oldLine] === text && raw[1][newLine] === text) {
      oldLine++; newLine++; oldLeft--; newLeft--;
    } else if (sign === '-' && oldLeft > 0 && raw[0][oldLine] === text && !SWIFT_STATE_LINE_UI.test(code[0][oldLine])) {
      oldLine++; oldLeft--; changed++;
    } else if (sign === '+' && newLeft > 0 && raw[1][newLine] === text && !SWIFT_STATE_LINE_UI.test(code[1][newLine])) {
      newLine++; newLeft--; changed++;
    } else {
      return false;
    }
  }
  return oldLeft === 0 && newLeft === 0 && changed > 0;
}
// Pure non-UI helpers parked under app/lib/pages/ (analytics, telemetry, mixins,
// services, controllers and helpers, e.g. conversation_action_analytics.dart) are
// released only after reading both sides and proving neither imports Flutter UI
// packages, UI/l10n trees, re-exports, or drawing/widget symbols.
const DART_NON_UI_HELPER_PATH = new RegExp(UI_PATHS.dart_non_ui_helper.path);
const DART_UI_IMPORT = new RegExp(UI_PATHS.dart_non_ui_helper.ui_import, 'm');
const DART_UI_SYMBOL = new RegExp(UI_PATHS.dart_non_ui_helper.ui_symbol);
const dartPureAnalytics = source => !DART_UI_IMPORT.test(source) && !DART_UI_SYMBOL.test(source);
const isUI = path => !GENERATED_API_FILES.has(path) && !TEST_SOURCE.test(path) && !isInternalUI(path)
  && (/\.(figma|sketch)$/.test(path)
    || (!isExemptUI(path) && (/^(app\/lib\/(pages|widgets|ui|l10n)\/|desktop\/macos\/Desktop\/(Sources\/(?:.*\/)?(Views|Components|Theme|UI)\/|Resources\/)|desktop\/windows\/src\/(components|pages|views|styles)\/|web\/[^/]+\/(app|src)\/.*\.(tsx|jsx|vue|css|scss|html|svg|png|jpg|webp)$|frontend\/.*\.(tsx|jsx|vue|css|scss|html|svg|png|jpg|webp)$)/.test(path)
      || /^desktop\/macos\/Desktop\/Sources\/.*(View|ViewController|Window|Panel)\.swift$/.test(path)
      || /^desktop\/windows\/src\/renderer\/.*\.(tsx|jsx|css|scss|html|svg|png|jpg|webp)$/.test(path))));

// The hidden build canaries render one hidden span; adding an env input to their
// list cannot be seen. Removing one narrows the canary, so it stays gated.
const BUILD_CANARIES = new Set([
  'web/app/src/components/public-build-canary.tsx',
  'web/frontend/src/components/public-build-canary.tsx',
  'web/personas-open-source/src/components/public-build-canary.tsx',
]);
const patchChanges = f => typeof f.patch === 'string' && ['modified','added','removed'].includes(f.status)
  ? f.patch.split('\n').filter(line => /^[+-]/.test(line)) : [];
// A Dart or Swift patch whose changed lines are all blank or `//` comments. On its
// own this proves nothing: the lines may sit inside a multi-line string opened
// outside the hunk. evidence() releases it only after reading both sides.
const commentOnlyPatch = f => /\.(dart|swift)$/.test(f.filename)
  && patchChanges(f).length > 0 && patchChanges(f).every(line => !line.slice(1).trim() || /^.\s*\/\//.test(line));
// A single hunk anchored at line one proves a header edit when every line
// through the last change is a line comment or blank on both sides.
function commentHeaderPatch(patch) {
  const [header, ...lines] = patch.split('\n');
  if (!/^@@ -1(?:,\d+)? \+1(?:,\d+)? @@/.test(header) || lines.some(line => line.startsWith('@@'))) return false;
  const lastChange = lines.findLastIndex(line => /^[+-]/.test(line));
  return lines.slice(0, lastChange + 1).every(line => /^[ +\-](?:[ \t]*|[ \t]*\/\/.*)$/.test(line));
}
// Changes nothing a user sees: verified Dart or Swift comment-only edits,
// additions to the canary env inputs, verified non-UI helpers under
// app/lib/pages/, verified pure l10n key deletions, and removals of files that
// never ship. JSX/TSX, renames and patchless files stay UI.
function inertChange(f) {
  if (BUILD_CANARIES.has(f.filename)) {
    const changes = patchChanges(f);
    return changes.length > 0 && changes.every(line => /^\+\s*process\.env\.NEXT_PUBLIC_[A-Z0-9_]+,\s*$/.test(line));
  }
  if (nonShippedRemoval(f)) return true;
  if (f.pureAnalytics === true || f.pureL10nDeletion === true) return true;
  return f.commentsOnly === true && commentOnlyPatch(f);
}
// A translation fill (any locale but English) cannot change the English source
// the approver reviews, so it needs no approval unless the PR also edits app_en.arb.
const touchesEnglishSource = files => files.some(f => f.filename === L10N_EN_SOURCE || f.previous_filename === L10N_EN_SOURCE);
const translationFill = (f, englishTouched) => !englishTouched && !f.previous_filename && nonEnglishLocale(f.filename);
function uiFiles(files) {
  const englishTouched = touchesEnglishSource(files);
  return files.filter(f => (f.ui || isUI(f.filename) || (f.previous_filename && isUI(f.previous_filename)))
    && !inertChange(f) && !translationFill(f, englishTouched));
}
const touchesUI = files => uiFiles(files).length > 0;

// Approver decisions, oldest first: /approve-ui and /reject-ui comments, and
// GitHub reviews (APPROVED approves, CHANGES_REQUESTED rejects; a dismissed review
// counts for nothing). A command names a full SHA or a 7-39 character prefix that
// matches exactly one of the PR head and its commits. An unresolvable prefix still
// counts as the newest decision (so it ends any carry) but names no head, and a
// rejection whose prefix could name the head rejects it (fail closed). The command
// must be the whole first non-empty line; later lines (a rationale) are ignored,
// and a command after other text is not one.
const COMMAND = /^\/(approve|reject)-ui ([a-f0-9]{7,40})\s*$/;
const commandLine = body => body.trim().split(/\r?\n/, 1)[0];
const FULL_SHA = /^[a-f0-9]{40}$/;
function resolveSha(verb, prefix, headSha, commits) {
  if (prefix.length === 40) return prefix;
  const known = new Set([headSha, ...(commits || []).map(c => c?.sha)].filter(sha => typeof sha === 'string' && FULL_SHA.test(sha)));
  const matches = [...known].filter(sha => sha.startsWith(prefix));
  if (matches.length === 1) return matches[0];
  return verb === 'reject' && headSha.startsWith(prefix) ? headSha : null;
}
const approverName = user => user?.login || APPROVER_NAMES.get(user?.id);
function approverDecisions(comments, reviews, headSha, commits) {
  const decisions = [];
  for (const c of comments || []) {
    const [, verb, prefix] = APPROVER_IDS.has(c.user?.id) && typeof c.body === 'string' && commandLine(c.body).match(COMMAND) || [];
    if (!verb) continue;
    decisions.push({verb, sha:resolveSha(verb, prefix, headSha, commits), login:approverName(c.user),
      at:Date.parse(c.updated_at || c.created_at) || 0, kind:0, id:c.id});
  }
  for (const r of reviews || []) {
    const verb = {APPROVED:'approve', CHANGES_REQUESTED:'reject'}[r.state];
    if (!verb || !APPROVER_IDS.has(r.user?.id) || r.user?.type === 'Bot') continue;
    decisions.push({verb, sha:FULL_SHA.test(r.commit_id || '') ? r.commit_id : null, login:approverName(r.user),
      at:Date.parse(r.submitted_at) || 0, kind:1, id:r.id});
  }
  // Comment IDs order comments; a review and a comment in the same second order comment first.
  return decisions.sort((a, b) => a.at - b.at || a.kind - b.kind || a.id - b.id);
}

// An approval carries to a later head only when the newest approver decision on
// the PR approves an earlier head (any later rejection withdraws it) and nothing
// was said about the current head. The caller must still prove the UI did not
// change: either no UI file in approved..head (R29, David 2026-11-20), or the
// PR's own UI hunks are the same at both heads (David 2026-11-28: approvals bind
// to the PR and what changed, so a rebase or merge from main keeps them).
function carryCandidate(comments, headSha, reviews = [], commits = []) {
  const decisions = approverDecisions(comments, reviews, headSha, commits);
  if (decisions.some(d => d.sha === headSha)) return null;
  const latest = decisions.at(-1);
  if (latest?.verb !== 'approve' || !latest.sha) return null;
  return {sha:latest.sha, login:latest.login};
}

function decision(pr, files, commits, comments, reviews = []) {
  const actor = isActor(pr.user) || commits.some(c => isActor(c.author) || isActor(c.committer)
    || (c.authors || []).some(isActor));
  const ui = touchesUI(files);
  // REST caps PR commits at 250 and files at 3000. Never pass incomplete evidence.
  const incomplete = pr.commits >= 250 || pr.changed_files > 3000;
  const required = incomplete || (actor && ui);
  const approved = approverDecisions(comments, reviews, pr.head.sha, commits)
    .filter(d => d.sha === pr.head.sha).at(-1)?.verb === 'approve';
  return {required, allowed: !required || (!incomplete && approved), incomplete};
}

const wellFormedFiles = files => Array.isArray(files) && !files.some(file =>
  typeof file?.filename !== 'string' || !file.filename
  || (file.status === 'renamed' && !file.previous_filename)
  || (file.previous_filename != null && typeof file.previous_filename !== 'string'));

async function compareFiles(github, repo, basehead, per_page) {
  const first = (await github.rest.repos.compareCommitsWithBasehead({
    ...repo, basehead, per_page, page:1,
  })).data;
  // Compare files are capped at 300, even with commit pagination. Fail closed
  // at the boundary rather than treating a truncated snapshot as non-UI.
  if (!wellFormedFiles(first.files) || first.files.length >= 300) {
    throw new Error('Incomplete immutable file evidence');
  }
  return first;
}

async function evidence(github, repo, pr) {
  const basehead = `${pr.base.sha}...${pr.head.sha}`;
  const first = await compareFiles(github, repo, basehead, 100);
  const commits = [...first.commits];
  for (let page = 2; commits.length < first.total_commits; page++) {
    const next = (await github.rest.repos.compareCommitsWithBasehead({
      ...repo, basehead, per_page:100, page,
    })).data;
    if (!next.commits.length || next.total_commits !== first.total_commits) {
      throw new Error('Incomplete immutable commit evidence');
    }
    commits.push(...next.commits);
  }
  if (commits.length !== first.total_commits) throw new Error('Incomplete commit evidence');
  await commitAuthors(github, repo, commits);
  const mergeBase = first.merge_base_commit?.sha || pr.base.sha;
  await classifyUIFiles(github, repo, first.files, pr.base.sha, pr.head.sha, mergeBase);
  return {files:first.files,commits,mergeBase};
}

// Every commit's co-authors, 50 commits per GraphQL query.
const AUTHOR_BATCH = 50;
async function commitAuthors(github, repo, commits) {
  for (let i = 0; i < commits.length; i += AUTHOR_BATCH) {
    const batch = commits.slice(i, i + AUTHOR_BATCH);
    const variables = {owner:repo.owner, name:repo.repo};
    batch.forEach((commit, j) => { variables[`o${j}`] = commit.sha; });
    const data = await github.graphql(`query($owner:String!,$name:String!,${batch.map((_, j) => `$o${j}:GitObjectID!`).join(',')}) {
      repository(owner:$owner,name:$name) {${batch.map((_, j) => `
        c${j}: object(oid:$o${j}) { ... on Commit { oid authors(first:100) { totalCount nodes { user { databaseId } } } } }`).join('')}
      }
    }`, variables);
    batch.forEach((commit, j) => {
      const object = data?.repository?.[`c${j}`];
      if (!object || object.oid !== commit.sha || !object.authors || object.authors.totalCount > 100
        || object.authors.nodes.length !== object.authors.totalCount) {
        throw new Error('Incomplete immutable coauthor evidence');
      }
      commit.authors = object.authors.nodes.map(a => ({id:a.user?.databaseId}));
    });
  }
}

// Runs fn over items, at most `limit` at a time.
async function inBatches(items, limit, fn) {
  for (let i = 0; i < items.length; i += limit) await Promise.all(items.slice(i, i + limit).map(fn));
}
const READ_BATCH = 10;
// The refs a file exists at: none before an addition, none after a removal.
const sidesOf = (file, before, after) => [file.status === 'added' ? null : before, file.status === 'removed' ? null : after];
// Each side's source, or undefined for a side the file does not have.
const readSides = (github, repo, path, refs) =>
  Promise.all(refs.map(ref => ref ? immutableSource(github, repo, path, ref) : undefined));
const presentSides = sources => sources.filter(source => source !== undefined);

async function classifyUIFiles(github, repo, files, baseSha, headSha, mergeBase = baseSha) {
  const englishTouched = touchesEnglishSource(files);
  await inBatches(files, READ_BATCH, file => classifyUIFile(github, repo, file, baseSha, headSha, mergeBase, englishTouched));
}

async function classifyUIFile(github, repo, file, baseSha, headSha, mergeBase, englishTouched) {
  if (nonShippedRemoval(file) || translationFill(file, englishTouched)) return;
  const plain = !file.previous_filename && ['modified','added','removed'].includes(file.status);
  // Inspect immutable Swift source as data, so UI declarations in arbitrarily
  // named files (for example IntegrationNudgeCard.swift) cannot evade the gate.
  // A path that is already UI by name is gated without a read.
  if (!isUI(file.filename) && !(file.previous_filename && isUI(file.previous_filename))) {
    for (const path of new Set([file.filename,file.previous_filename].filter(Boolean))) {
      if (GENERATED_API_FILES.has(path) || TEST_SOURCE.test(path) || isExemptUI(path) || !/^desktop\/macos\/.*\.swift$/.test(path)) continue;
      const sources = await readSides(github, repo, path, [baseSha, headSha]);
      const ui = sources.some(source => source !== null && swiftUI(source));
      if (ui && plain && SWIFT_STATE_FILE.test(path)) {
        // The patch is relative to the merge base, so its lines are checked there.
        const [before, after] = await readSides(github, repo, path, sidesOf(file, mergeBase, headSha));
        if (swiftStateHunksInert(file, before, after)) continue;
      }
      file.ui ||= ui;
    }
  }
  // Pure non-UI helpers under app/lib/pages/: release only after reading both
  // sides and proving neither imports or references UI.
  if (plain && DART_NON_UI_HELPER_PATH.test(file.filename)) {
    const sources = presentSides(await readSides(github, repo, file.filename, sidesOf(file, mergeBase, headSha)));
    file.pureAnalytics = sources.length > 0 && sources.every(source => source !== null && dartPureAnalytics(source));
  }
  // A string table that only loses keys or members, each unchanged until it goes.
  if (file.status === 'modified' && !file.previous_filename && L10N_TABLE.test(file.filename) && deletionOnlyPatch(file)) {
    const [before, after] = await readSides(github, repo, file.filename, [mergeBase, headSha]);
    file.pureL10nDeletion = pureTableDeletion(file.filename, before, after);
  }
  // Read both sides before releasing a comment-only patch. A proven header
  // edit stays outside any later multi-line string.
  if (commentOnlyPatch(file)) {
    const sources = presentSides(await readSides(github, repo, file.filename, sidesOf(file, baseSha, headSha)));
    file.commentsOnly = sources.every(source => source !== null)
      && (commentHeaderPatch(file.patch) || sources.every(source => !/'''|"""/.test(source)));
  }
}

// One file's exact contents at an immutable ref, or null when the path is absent.
async function immutableSource(github, repo, path, ref) {
  try {
    let {data} = await github.rest.repos.getContent({...repo,path,ref});
    // Contents omits the body above 1 MB. Read that exact immutable blob.
    if (data.encoding === 'none' && data.size > 1000000 && data.size <= 10000000
      && /^[a-f0-9]{40}$/.test(data.sha)) {
      const metadata = data;
      try {
        ({data} = await github.rest.git.getBlob({...repo,file_sha:metadata.sha}));
      } catch (error) {
        // Only a missing path at getContent may be treated as a deletion.
        throw new Error('Incomplete source evidence: blob fetch failed',{cause:error});
      }
      if (data.sha !== metadata.sha || data.size !== metadata.size) {
        throw new Error('Incomplete source evidence');
      }
    }
    if (data.encoding !== 'base64' || !data.content || data.size > 10000000
      || Buffer.from(data.content,'base64').length !== data.size) {
      throw new Error('Incomplete source evidence');
    }
    return Buffer.from(data.content,'base64').toString('utf8');
  } catch (error) {
    if (error.status !== 404) throw error;
    return null;
  }
}

const touchesApprovalGate = files => files.some(file =>
  APPROVAL_GATE_FILES.has(file.filename) || APPROVAL_GATE_FILES.has(file.previous_filename));
// For a range GitHub could not list: the gate files' immutable sources at both ends.
async function approvalGateUnchanged(github, repo, fromSha, toSha) {
  for (const path of APPROVAL_GATE_FILES) {
    const [before, after] = await Promise.all([fromSha, toSha].map(ref => immutableSource(github, repo, path, ref)));
    if (before !== after) return false;
  }
  return true;
}

// Range shape (status and commit counts), and whether GitHub listed every file:
// a well-formed list at the 300-file cap is truncated (listed false). Missing or
// malformed file data is not a truncation and refuses the carry.
async function compareRange(github, repo, basehead) {
  const range = (await github.rest.repos.compareCommitsWithBasehead({...repo, basehead, per_page:1, page:1})).data;
  if (!wellFormedFiles(range.files)) throw new Error('Incomplete immutable file evidence');
  return {...range, listed: range.files.length < 300};
}

async function carryApproval(github, repo, baseSha, headSha, candidate) {
  try {
    // Carry reads no commits in this range, only its shape and, when GitHub lists
    // them all, its files. A merge from main usually lists more than the 300-file
    // cap (#27994: 609 commits). Such a range takes no shortcut: it carries only
    // through the PR-own-change proof below, and only when the gate files' sources
    // match at both heads, since its list cannot show a gate edit from main.
    const range = await compareRange(github, repo, `${candidate.sha}...${headSha}`);
    const {status, ahead_by: ahead, behind_by: behind, total_commits: total} = range;
    if (!Number.isSafeInteger(ahead) || ahead < 0 || ahead !== total
        || !Number.isSafeInteger(behind) || behind < 0 || touchesApprovalGate(range.files)) return null;
    if (!range.listed && !await approvalGateUnchanged(github, repo, candidate.sha, headSha)) return null;

    // Only an ancestor comparison gives the net tree change from the approved head.
    const forward = behind === 0 && ((status === 'ahead' && ahead > 0) || (status === 'identical' && ahead === 0));
    if (forward) {
      if (range.listed) {
        await classifyUIFiles(github, repo, range.files, candidate.sha, headSha);
        if (!touchesUI(range.files)) return {...candidate, reason:'no gated UI changes'};
      }
    } else {
      if (status !== 'diverged' || ahead === 0 || behind === 0) return null;
      // A diverged compare lists only the head side of the fork. The reverse
      // compare catches a gate edit present only on the approved side.
      const reverse = await compareRange(github, repo, `${headSha}...${candidate.sha}`);
      if (reverse.status !== 'diverged' || reverse.ahead_by !== behind || reverse.behind_by !== ahead
          || reverse.total_commits !== behind || touchesApprovalGate(reverse.files)) return null;
    }

    // A true rebase or main-side UI changes need a separate proof that the PR's
    // own UI edits are unchanged relative to its base.
    if (await sameUIChange(github, repo, baseSha, candidate.sha, headSha)) {
      return {...candidate, reason:'same PR UI changes'};
    }
  } catch (error) {
    // A failed range comparison must not fall through to another carry proof.
    return null;
  }
  return null;
}

// The PR's own UI change at one head: each UI file's status, rename source and
// patch against the merge base, with hunk line numbers removed (main moving the
// file shifts them). A UI file without a readable patch keys as null.
const HUNK_HEADER = /^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@/gm;
// String tables (.arb and per-locale Dart) are maps from a key or member to its
// text, so they key as member -> that member's changed lines in order. A merge from
// main that appends a key moves context and rewrites the PR's last entry with a
// trailing comma; neither changes a member's text. Each changed line is attributed
// to the member named on that line or above it in the hunk (annotations and doc
// comments to the member below). A line whose member the hunk does not show makes
// the whole file fall back to the exact patch key. Dart lines keep their order
// within a member, so reordering the registry's supportedLocales list is a change.
const L10N_TABLE = new RegExp(UI_PATHS.l10n.table);
const DART_MEMBER = /^\s*(?:static\s+)?(?:const\s+)?(?:[\w<>?,.]+\s+)+(?:get\s+)?(\w+)\s*(?:=>|[=({;])/;
function l10nMembers(f) {
  const arb = f.filename.endsWith('.arb');
  const lines = f.patch.split('\n');
  // Top-level .arb keys sit at the shallowest key indent; deeper keys are @metadata.
  const keyIndent = Math.min(...lines.filter(line => /^[ +-]\s*"[^"]+"\s*:/.test(line)).map(line => line.slice(1).search(/\S/)));
  const members = new Map();
  const add = (member, entry) => members.set(member, [...(members.get(member) || []), entry]);
  let current = null, pending = [];
  for (const line of lines) {
    if (line.startsWith('@@')) { current = null; pending = []; continue; }
    const sign = line[0], body = line.slice(1);
    const name = arb ? (body.search(/\S/) <= keyIndent && body.match(/^\s*"([^"]+)"\s*:/)?.[1]) || null
      // Members sit at class indent; deeper declarations (plural locals) are body lines.
      : body.search(/\S/) <= 2 && !/^\s*(?:return|final|var|late)\b/.test(body) && body.match(DART_MEMBER)?.[1] || null;
    if (name) { current = name; pending.forEach(entry => add(name, entry)); pending = []; }
    if (sign !== '+' && sign !== '-') continue;
    // A bare brace or blank line in .arb holds no text; a comma moves with appends.
    if (arb && /^\s*[{}]?,?\s*$/.test(body)) continue;
    // Blank separator lines in generated Dart string tables shift when main inserts
    // adjacent keys; skipping them preserves exact member bodies and locale ordering.
    if (!arb && !body.trim()) continue;
    const entry = sign + body.trim().replace(arb ? /,$/ : /(?!)/, '');
    if (name) add(name, entry);
    else if (!arb && /^\s*(?:@override|\/\/.*)$/.test(body)) pending.push(entry);
    else if (current) add(current, entry);
    else return null;
  }
  if (pending.length) return null;
  for (const [member, entries] of members) {
    const net = [];
    for (const entry of entries) {
      const opposite = `${entry[0] === '+' ? '-' : '+'}${entry.slice(1)}`;
      const at = net.indexOf(opposite);
      if (arb && at >= 0) net.splice(at, 1); else net.push(entry);
    }
    if (net.length) members.set(member, JSON.stringify(net)); else members.delete(member);
  }
  return members;
}
function stableJSON(value) {
  if (Array.isArray(value)) return `[${value.map(stableJSON).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(k => `${JSON.stringify(k)}:${stableJSON(value[k])}`).join(',')}}`;
  }
  return JSON.stringify(value);
}
function parseArbEntries(source) {
  if (source === null) return new Map();
  let parsed;
  try { parsed = JSON.parse(source); } catch { return null; }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  return new Map(Object.entries(parsed).map(([k, v]) => [k, stableJSON(v)]));
}
function parseDartL10nEntries(source) {
  if (source === null) return new Map();
  const members = new Map();
  const top = [];
  let inClass = false, current = null, pending = [], classCount = 0;
  for (const raw of source.split('\n')) {
    const trimmed = raw.trim();
    if (!trimmed) continue;
    if (!inClass) {
      top.push(trimmed);
      if (/^(?:abstract\s+)?class\s+\w+/.test(raw) && raw.includes('{')) { inClass = true; classCount++; }
      continue;
    }
    if (raw.startsWith('}')) {
      if (pending.length) return null;
      inClass = false;
      current = null;
      top.push(trimmed);
      continue;
    }
    const name = raw.search(/\S/) <= 2 && !/^\s*(?:return|final|var|late)\b/.test(raw) && raw.match(DART_MEMBER)?.[1] || null;
    if (name) {
      const key = `${classCount}:${name}`;
      if (members.has(key)) return null;
      members.set(key, [...pending, trimmed]);
      pending = [];
      current = key;
      continue;
    }
    if (/^\s*(?:@override|\/\/.*)$/.test(raw)) {
      pending.push(trimmed);
      continue;
    }
    if (!current) {
      if (pending.length) return null;
      top.push(trimmed);
      continue;
    }
    if (pending.length) { members.get(current).push(...pending); pending = []; }
    members.get(current).push(trimmed);
  }
  if (inClass || pending.length || classCount === 0) return null;
  members.set('__top__', top);
  return new Map([...members].map(([k, lines]) => [k, JSON.stringify(lines)]));
}
// Compare API omits `patch` on large multi-locale diffs (~90+ files). For
// string tables, reconstruct the exact per-key / per-member diff from immutable
// base and head sources; fail closed on any unreadable or unparseable file.
const parseTable = path => path.endsWith('.arb') ? parseArbEntries : parseDartL10nEntries;
// A patch that could be a pure deletion: it removes lines and adds none, except an
// .arb line that only loses its trailing comma. Without a patch (large diffs), the
// file's line counts must say the same before its sources are read.
function deletionOnlyPatch(f) {
  if (typeof f.patch !== 'string') {
    return Number.isSafeInteger(f.deletions) && f.deletions > 0 && Number.isSafeInteger(f.additions)
      && f.additions <= (f.filename.endsWith('.arb') ? 1 : 0);
  }
  const changes = patchChanges(f);
  const withoutComma = line => line.slice(1).replace(/,?\s*$/, '');
  const removed = new Set(changes.filter(line => line[0] === '-').map(withoutComma));
  return removed.size > 0 && changes.every(line => line[0] === '-' || !line.slice(1).trim()
    || (f.filename.endsWith('.arb') && removed.has(withoutComma(line))));
}
// Both sides parse, the head has fewer entries, and every entry it keeps is unchanged.
function pureTableDeletion(path, before, after) {
  if (typeof before !== 'string' || typeof after !== 'string') return false;
  const parse = parseTable(path);
  const [was, now] = [parse(before), parse(after)];
  return !!was && !!now && now.size < was.size && [...now].every(([key, value]) => was.get(key) === value);
}
async function l10nSourceDiff(github, repo, file, mergeBase, headSha) {
  if (!file || file.previous_filename || !['modified','added','removed'].includes(file.status)
      || !L10N_TABLE.test(file.filename)) return null;
  const baseSrc = file.status === 'added' ? null : await immutableSource(github, repo, file.filename, mergeBase);
  const headSrc = file.status === 'removed' ? null : await immutableSource(github, repo, file.filename, headSha);
  if ((file.status !== 'added' && baseSrc === null) || (file.status !== 'removed' && headSrc === null)) return null;
  const parse = parseTable(file.filename);
  const before = parse(baseSrc);
  const after = parse(headSrc);
  if (!before || !after) return null;
  const diff = new Map();
  for (const key of new Set([...before.keys(), ...after.keys()])) {
    const a = before.get(key) ?? null;
    const b = after.get(key) ?? null;
    if (a !== b) diff.set(key, JSON.stringify([a, b]));
  }
  return diff;
}
const exactKey = f => JSON.stringify([f.status, f.previous_filename || null, f.patch.replace(HUNK_HEADER, '@@')]);
// A string table whose member is out of view keeps its hunk positions: generated
// methods can have byte-identical bodies, so the text alone does not name one.
const tableKey = f => l10nMembers(f) || JSON.stringify([f.status, f.previous_filename || null, f.patch]);
const uiChange = files => new Map(uiFiles(files).map(f => [f.filename, typeof f.patch !== 'string' ? null
  : L10N_TABLE.test(f.filename) && !f.previous_filename ? tableKey(f) : exactKey(f)]));
// Code must match exactly, context included: it pins where a hunk sits. In a string
// table every member the PR changes now must have exactly its approved change;
// members that left the PR's diff because main took them need nothing new.
const covers = (approved, current) => current instanceof Map
  ? approved instanceof Map && [...current].every(([member, change]) => approved.get(member) === change)
  : approved === current;

// Extract contiguous +/- edit ops from a unified patch (0-indexed base line numbers).
// Returns null on EOF-newline markers or malformed hunks (fail closed).
function parsePatchOps(patch) {
  const ops = [];
  let oldLine = -1, cur = null;
  const flush = () => { if (cur) { ops.push(cur); cur = null; } };
  for (const line of patch.split('\n')) {
    const m = line.match(/^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@/);
    if (m) { flush(); oldLine = Number(m[1]) - 1; continue; }
    if (oldLine < 0) continue;
    if (line.startsWith('\\')) return null;
    if (line.startsWith(' ')) { flush(); oldLine++; continue; }
    if (line.startsWith('-')) {
      if (!cur) cur = {oldStart: oldLine, delLines: [], addLines: []};
      cur.delLines.push(line.slice(1));
      oldLine++;
    } else if (line.startsWith('+')) {
      if (!cur) cur = {oldStart: oldLine, delLines: [], addLines: []};
      cur.addLines.push(line.slice(1));
    } else {
      return null;
    }
  }
  flush();
  return ops;
}
// Exact Myers line-index mapping from `a` to `b` (bounded edit distance; fails closed).
function mapUnchangedLines(a, b) {
  let prefix = 0;
  const minLen = Math.min(a.length, b.length);
  while (prefix < minLen && a[prefix] === b[prefix]) prefix++;
  let suffix = 0;
  while (suffix < minLen - prefix && a[a.length - 1 - suffix] === b[b.length - 1 - suffix]) suffix++;
  const map = new Int32Array(a.length).fill(-1);
  for (let i = 0; i < prefix; i++) map[i] = i;
  for (let i = 0; i < suffix; i++) map[a.length - 1 - i] = b.length - 1 - i;
  const aMid = a.slice(prefix, a.length - suffix);
  const bMid = b.slice(prefix, b.length - suffix);
  const N = aMid.length, M = bMid.length;
  if (N === 0 || M === 0) return map;
  const MAX_D = Math.min(N + M, 1000);
  const offset = MAX_D;
  const v = new Int32Array(2 * MAX_D + 1);
  const trace = [];
  for (let d = 0; d <= MAX_D; d++) {
    trace.push(v.subarray(offset - d, offset + d + 1).slice());
    for (let k = -d; k <= d; k += 2) {
      let x;
      if (k === -d || (k !== d && v[offset + k - 1] < v[offset + k + 1])) x = v[offset + k + 1];
      else x = v[offset + k - 1] + 1;
      let y = x - k;
      while (x < N && y < M && aMid[x] === bMid[y]) { x++; y++; }
      v[offset + k] = x;
      if (x >= N && y >= M) {
        let cx = N, cy = M;
        for (let step = d; step > 0; step--) {
          const prev = trace[step];
          const ck = cx - cy;
          const prevK = (ck === -step || (ck !== step && prev[step + ck - 1] < prev[step + ck + 1])) ? ck + 1 : ck - 1;
          const prevX = prev[step + prevK];
          const prevY = prevX - prevK;
          while (cx > prevX && cy > prevY) { cx--; cy--; map[prefix + cx] = prefix + cy; }
          cx = prevX; cy = prevY;
        }
        return map;
      }
    }
  }
  return null;
}
// Prove that a code UI file's context-line drift across a merge/rebase from main
// came strictly from disjoint main edits: every edit op from (mergeBase1 -> approved)
// maps to untouched lines/boundaries in mergeBase2, and applying those exact ops to
// mergeBase2 reproduces head byte-for-byte (e.g. #26700).
function cleanMergeCarry(srcM1, patchBefore, srcM2, srcHead) {
  if (srcM1 === null || srcM2 === null || srcHead === null) return false;
  const ops = parsePatchOps(patchBefore);
  if (!ops || !ops.length) return false;
  const a = srcM1.split('\n'), b = srcM2.split('\n');
  const map = mapUnchangedLines(a, b);
  if (!map) return false;
  const mappedOps = [];
  for (const op of ops) {
    let targetStart;
    if (op.delLines.length > 0) {
      for (let i = 0; i < op.delLines.length; i++) {
        const m1Idx = op.oldStart + i;
        if (m1Idx < 0 || m1Idx >= a.length || a[m1Idx] !== op.delLines[i]) return false;
        const m2Idx = map[m1Idx];
        if (m2Idx < 0) return false;
        if (i === 0) targetStart = m2Idx;
        else if (m2Idx !== targetStart + i) return false;
      }
      // Immediate neighboring boundary lines must also remain unchanged and contiguous,
      // so a replacement cannot carry under a changed guard or surrounding statement (panel F1).
      const prevIdx = op.oldStart - 1;
      const afterIdx = op.oldStart + op.delLines.length;
      if (prevIdx >= 0) {
        if (map[prevIdx] !== targetStart - 1) return false;
      } else if (targetStart !== 0) {
        return false;
      }
      if (afterIdx < a.length) {
        if (map[afterIdx] !== targetStart + op.delLines.length) return false;
      } else if (targetStart + op.delLines.length !== b.length) {
        return false;
      }
    } else {
      const prevIdx = op.oldStart - 1, nextIdx = op.oldStart;
      if (prevIdx >= 0 && nextIdx < a.length) {
        if (map[prevIdx] < 0 || map[nextIdx] < 0 || map[nextIdx] !== map[prevIdx] + 1) return false;
        targetStart = map[nextIdx];
      } else if (prevIdx < 0) {
        if (nextIdx >= a.length || map[nextIdx] !== 0) return false;
        targetStart = 0;
      } else {
        if (prevIdx >= a.length || map[prevIdx] !== b.length - 1) return false;
        targetStart = b.length;
      }
    }
    mappedOps.push({targetStart, delCount: op.delLines.length, addLines: op.addLines});
  }
  mappedOps.sort((x, y) => x.targetStart - y.targetStart);
  for (let i = 1; i < mappedOps.length; i++) {
    if (mappedOps[i - 1].targetStart + mappedOps[i - 1].delCount > mappedOps[i].targetStart) return false;
  }
  const out = [...b];
  for (let i = mappedOps.length - 1; i >= 0; i--) {
    const op = mappedOps[i];
    out.splice(op.targetStart, op.delCount, ...op.addLines);
  }
  return out.join('\n') === srcHead;
}
const patchEditSignature = patch => patch.split('\n').filter(line => /^[+-]/.test(line)).join('\n');

// David 2026-11-28: the approved head's UI change equals the current head's,
// each compared with the base branch from its merge base. Any unreadable
// evidence, a missing patch, or a code UI file on one side only refuses the carry.
async function sameUIChange(github, repo, baseSha, approvedSha, headSha) {
  try {
    const beforeEv = await evidence(github, repo, {base:{sha:baseSha}, head:{sha:approvedSha}});
    const afterEv = await evidence(github, repo, {base:{sha:baseSha}, head:{sha:headSha}});
    // The PR's own gate edit never carries, even when its approved..head range is unlisted.
    if (touchesApprovalGate(beforeEv.files) || touchesApprovalGate(afterEv.files)) return false;
    const before = uiChange(beforeEv.files);
    const after = uiChange(afterEv.files);
    const beforeByPath = new Map(uiFiles(beforeEv.files).map(f => [f.filename, f]));
    const afterByPath = new Map(uiFiles(afterEv.files).map(f => [f.filename, f]));
    const truncatedTables = [...new Set([...before.keys(), ...after.keys()])].filter(path =>
      L10N_TABLE.test(path) && (before.get(path) === null || after.get(path) === null));
    for (let i = 0; i < truncatedTables.length; i += 10) {
      await Promise.all(truncatedTables.slice(i, i + 10).map(async path => {
        if (beforeByPath.has(path)) {
          before.set(path, await l10nSourceDiff(github, repo, beforeByPath.get(path), beforeEv.mergeBase, approvedSha));
        }
        if (afterByPath.has(path)) {
          after.set(path, await l10nSourceDiff(github, repo, afterByPath.get(path), afterEv.mergeBase, headSha));
        }
      }));
    }
    for (const [path, key] of after) {
      if (key === null) return false;
      if (covers(before.get(path), key)) continue;
      // When main moved between approved and head and changed a neighboring context
      // line in a code UI file without touching the PR's own hunks, verify exact
      // 3-way patch replay from immutable blobs before carrying.
      const bf = beforeByPath.get(path), af = afterByPath.get(path);
      if (beforeEv.mergeBase === afterEv.mergeBase || L10N_TABLE.test(path)
          || !bf || !af || bf.status !== 'modified' || af.status !== 'modified'
          || bf.previous_filename || af.previous_filename
          || typeof bf.patch !== 'string' || typeof af.patch !== 'string'
          || patchEditSignature(bf.patch) !== patchEditSignature(af.patch)) {
        return false;
      }
      const [srcM1, srcM2, srcHead] = await Promise.all([
        immutableSource(github, repo, path, beforeEv.mergeBase),
        immutableSource(github, repo, path, afterEv.mergeBase),
        immutableSource(github, repo, path, headSha),
      ]);
      if (!cleanMergeCarry(srcM1, bf.patch, srcM2, srcHead)) return false;
    }
    for (const [path, key] of before) if (!after.has(path) && !(key instanceof Map)) return false;
    return true;
  } catch (error) {
    return false;
  }
}

// SCA-9141 (David 2026-12-16): a PR that is exactly `git revert` of one commit
// already on main only restores code main had before, so it needs no UI
// approval. The commit message only names the candidate; the proof is that the
// PR is one single-parent commit R on P, and for every path the reverted commit
// C changed against its first parent C0, R holds C0's tree entry (mode and blob)
// and P still holds C's, with no other path changed. Any extra edit, conflict
// fix, partial or multi-commit revert, rename, or unreadable evidence fails
// closed to the normal approval.
const REVERT_MARKER = /This reverts (?:merge )?commit ([a-f0-9]{40})\b/g;
const REVERT_MAX_FILES = 100;
const INVERSE_STATUS = {added:'removed', removed:'added', modified:'modified'};
async function cleanRevert(github, repo, pr, files, commits, mergeBase) {
  try {
    const [commit] = commits || [];
    if (pr.base?.ref !== 'main' || pr.commits !== 1 || commits?.length !== 1
        || commit?.sha !== pr.head.sha || commit.parents?.length !== 1) return null;
    const parent = commit.parents[0].sha;
    const named = new Set([...String(commit.commit?.message || '').matchAll(REVERT_MARKER)].map(m => m[1]));
    if (named.size !== 1 || !FULL_SHA.test(parent) || mergeBase !== parent) return null;
    const [reverted] = named;
    const {data: target} = await github.rest.repos.getCommit({...repo, ref:reverted, per_page:1});
    const original = target?.parents?.[0]?.sha;
    if (target?.sha !== reverted || !FULL_SHA.test(original || '')) return null;
    // C is on main: the base branch contains it.
    const onMain = (await github.rest.repos.compareCommitsWithBasehead({
      ...repo, basehead:`${reverted}...${pr.base.sha}`, per_page:1, page:1,
    })).data;
    if (!['ahead','identical'].includes(onMain.status) || onMain.behind_by !== 0) return null;
    const change = (await github.rest.repos.compareCommitsWithBasehead({
      ...repo, basehead:`${original}...${reverted}`, per_page:1, page:1,
    })).data;
    if (change.status !== 'ahead' || change.behind_by !== 0 || change.merge_base_commit?.sha !== original
        || !wellFormedFiles(change.files) || !wellFormedFiles(files)) return null;
    const plain = list => list.length > 0 && list.length <= REVERT_MAX_FILES
      && list.every(f => !f.previous_filename && INVERSE_STATUS[f.status]);
    if (!plain(change.files) || !plain(files) || change.files.length !== files.length) return null;
    const undone = new Map(files.map(f => [f.filename, f.status]));
    if (undone.size !== files.length
        || change.files.some(f => undone.get(f.filename) !== INVERSE_STATUS[f.status])) return null;
    const paths = change.files.map(f => f.filename);
    const [before, after, base, head] = await Promise.all([original, reverted, parent, commit.sha]
      .map(sha => treeEntries(github, repo, sha, paths)));
    const kind = entry => entry?.replace(/:[a-f0-9]{40}$/, '');
    for (const [i, file] of change.files.entries()) {
      if (before[i] === after[i]) return null;
      if (base[i] === after[i]) {
        if (head[i] !== before[i]) return null;
        continue;
      }
      // Main edited the file after C: R must be C's inverse patch replayed onto P,
      // byte for byte, with the same boundary proof a carried merge needs.
      if (file.status !== 'modified' || typeof file.patch !== 'string' || !base[i] || !head[i]
          || kind(base[i]) !== kind(after[i]) || kind(head[i]) !== kind(before[i])) return null;
      const [atC, atP, atR] = await Promise.all([reverted, parent, commit.sha]
        .map(sha => immutableSource(github, repo, file.filename, sha)));
      if (!cleanMergeCarry(atC, invertPatch(file.patch), atP, atR)) return null;
    }
    return {reason:`exact revert of ${reverted.slice(0,7)} on main`};
  } catch (error) {
    return null;
  }
}
// The unified patch that undoes `patch`: sides swapped in every hunk.
const invertPatch = patch => patch.split('\n').map(line => {
  const header = line.match(/^@@ -(\d+(?:,\d+)?) \+(\d+(?:,\d+)?) @@(.*)$/);
  if (header) return `@@ -${header[2]} +${header[1]} @@${header[3]}`;
  return line[0] === '+' ? `-${line.slice(1)}` : line[0] === '-' ? `+${line.slice(1)}` : line;
}).join('\n');
// Each path's tree entry at one commit as "type:mode:oid", or null when the
// commit does not have it. GraphQL answers a missing path with null and a
// NOT_FOUND error naming that field; any other error or shape throws.
async function treeEntries(github, repo, sha, paths) {
  const variables = {owner:repo.owner, name:repo.repo, oid:sha};
  paths.forEach((path, i) => { variables[`p${i}`] = path; });
  const query = `query($owner:String!,$name:String!,$oid:GitObjectID!,${paths.map((_, i) => `$p${i}:String!`).join(',')}) {
    repository(owner:$owner,name:$name) { object(oid:$oid) { ... on Commit { oid${paths.map((_, i) => `
      f${i}: file(path:$p${i}) { type mode oid }`).join('')} } } }
  }`;
  let data;
  const missing = new Set();
  try {
    data = await github.graphql(query, variables);
  } catch (error) {
    const errors = Array.isArray(error?.errors) ? error.errors : [];
    if (!error?.data || !errors.length || !errors.every(e => e?.type === 'NOT_FOUND' && Array.isArray(e.path)
        && e.path.length === 3 && e.path[0] === 'repository' && e.path[1] === 'object' && /^f\d+$/.test(e.path[2]))) throw error;
    errors.forEach(e => missing.add(e.path[2]));
    data = error.data;
  }
  const object = data?.repository?.object;
  if (object?.oid !== sha) throw new Error('Incomplete revert tree evidence');
  return paths.map((_, i) => {
    const entry = object[`f${i}`];
    if (entry === null && missing.has(`f${i}`)) return null;
    if (!entry || !FULL_SHA.test(entry.oid || '') || !Number.isSafeInteger(entry.mode) || typeof entry.type !== 'string') {
      throw new Error('Incomplete revert tree evidence');
    }
    return `${entry.type}:${entry.mode}:${entry.oid}`;
  });
}

// The screenshot waiver alone says nothing about rendering. Require the complete
// immutable diff, an unchanged render section and only request/paging edits.
// Unknown syntax, mixed visual work and omitted patches stay on human review.
const noScreenshots = body => (body?.match(/^UI-Evidence:/gim) || []).length === 1
  && /^UI-Evidence: none(?: -- \S[^\r\n]*)?\r?$/m.test(body);
// Positive vocabulary for paging requests and results. Rendering, copy, styling,
// control callbacks and arbitrary new calls do not qualify.
const SYNTAX = new Set((
  '0 async await bool const false final function get if int late null required return super switch this true typedef var void'
).split(' '));
const PAGING_WORDS = new Set((
  'Future List String _api _cursor _fetch _limit _offset _page api cursor cursorEnabled data end endDate fetch ' +
  'fetchPage fetchConversations headers includeDiscarded items length limit list loadPage nextCursor nextOffset offset ' +
  'onPageHeaders onStorageCount page pageSize request response result start startDate storageCount timeout value'
).split(' '));
function pagingOnly(file, before, after, mobile) {
  if (!before || !after || typeof file.patch !== 'string' || file.previous_filename || file.status !== 'modified'
      || !cleanMergeCarry(before, file.patch, before, after)) return false;
  const render = mobile ? /^\s*Widget\s+\w+\s*\(/m : /^(?:export\s+)?(?:default\s+)?(?:function|const)\s+[A-Z]/m;
  const start = before.search(render), end = after.search(render);
  if (start < 0 || end < 0 || before.slice(start) !== after.slice(end)) return false;
  // A changed flag can show a control without editing the widget or JSX.
  // Keep every identifier consumed in the render section on human review.
  const rendered = new Set(before.slice(start).match(/\w+/g));
  const prefix = before.slice(0,start) + '\n' + after.slice(0,end);
  if (/'''|"""|\/\*|\x60|\b(?:Text|Container|Icon|Scaffold|Row|Column|Padding|SizedBox|Color|TextStyle|Alignment|showDialog|SnackBar|RichText)\s*\(/.test(prefix)
      || (!mobile && /<[A-Za-z]|<>|createElement/.test(prefix))) return false;
  return parsePatchOps(file.patch).every(({delLines,addLines}) => {
    const lines = [...delLines,...addLines].join('\n').replaceAll("''",'');
    return /cursor|offset|fetch|storageCount|headers|page|api\b/i.test(lines)
      && !/[^a-zA-Z0-9_ \t\n.,:;?<>!=+&|(){}\[\]]/.test(lines)
      && (lines.match(/\w+/g) || []).every(word => SYNTAX.has(word) || (PAGING_WORDS.has(word) && !rendered.has(word)));
  });
}

async function reviewedPlumbing(github, repo, pr, files, mergeBase) {
  if (!mergeBase || !noScreenshots(pr.body) || pr.base.ref !== 'main' || pr.head.repo?.id !== 776121034) return false;
  // The candidate cannot change its test harness, test selection or workflows.
  const touched = uiFiles(files);
  if (touched.length !== files.length) return false;
  const mobile = touched.every(f => /^app\/lib\/pages\/.*\.dart$/.test(f.filename));
  if (!touched.length || (!mobile && !touched.every(f => /^web\/frontend\/src\/.*\.[jt]sx$/.test(f.filename)))) return false;
  const sha = pr.head.sha;
  for (const file of touched) {
    const [before,after] = await readSides(github,repo,file.filename,[mergeBase,sha]);
    if (!pagingOnly(file,before,after,mobile)) return false;
  }
  // Read the newest status on the PR head, never the merge-group SHA or PR prose.
  const statuses = await github.paginate(github.rest.repos.listCommitStatusesForRef,{...repo,ref:sha,per_page:100});
  const panel = statuses.find(s => s.context?.toLowerCase() === 'panel review');
  const verdict = /^SHIP(?: \((?:fixed|carried)\))?(?: ([a-f0-9]{40}))? \(review-[\w-]+\)$/.exec(panel?.description || '');
  if (panel?.state !== 'success' || !['omi-panel-bot[bot]','Git-on-my-level'].includes(panel.creator?.login)
      || !verdict || (verdict[1] && verdict[1] !== sha)) return 'waiting';
  // A skipped aggregate is green too. Require the actual test step on the latest matching run.
  const workflow_id = mobile ? 'mobile-pr-checks.yml' : 'web-checks.yml';
  const {data} = await github.rest.actions.listWorkflowRuns({...repo,workflow_id,head_sha:sha,event:'pull_request',per_page:100});
  const run = data.workflow_runs.find(r => r.head_sha === sha && r.pull_requests.some(p => p.number === pr.number));
  if (!run || run.conclusion !== 'success' || run.status !== 'completed') return 'waiting';
  const jobs = await github.paginate(github.rest.actions.listJobsForWorkflowRunAttempt,
    {...repo,run_id:run.id,attempt_number:run.run_attempt,per_page:100});
  return jobs.some(job => job.conclusion === 'success' && job.steps?.some(step =>
    step.name === (mobile ? 'Run Flutter tests' : 'Run Frontend Tests') && step.conclusion === 'success')) ? 'verified' : 'waiting';
}

async function decisionWithCarry(github, repo, pr, baseSha, files, commits, comments, reviews = [], mergeBase = null) {
  const result = decision(pr, files, commits, comments, reviews);
  if (result.allowed || result.incomplete) return result;
  // An approver's /reject-ui or changes-requested review on this head still blocks a revert.
  const rejected = approverDecisions(comments, reviews, pr.head.sha, commits)
    .filter(d => d.sha === pr.head.sha).at(-1)?.verb === 'reject';
  const revert = !rejected && await cleanRevert(github, repo, pr, files, commits, mergeBase);
  if (revert) return {...result, allowed:true, carry:revert};
  const candidate = carryCandidate(comments, pr.head.sha, reviews, commits);
  const carry = candidate && await carryApproval(github, repo, baseSha, pr.head.sha, candidate);
  if (carry) return {...result, allowed:true, carry};
  const proof = !rejected && await reviewedPlumbing(github,repo,pr,files,mergeBase);
  if (proof === 'verified') return {...result, allowed:true, carry:{reason:'non-visual paging, Panel SHIP and tests on this head'}};
  return proof === 'waiting' ? {...result, waitingForProof:true} : result;
}

function carriedDescription(carried, fallback) {
  if (carried.length === 1) {
    const {login, sha, reason} = carried[0];
    return login ? `Approved by ${login} (carried from ${sha.slice(0,7)}; ${reason})` : `UI approval not required (${reason})`;
  }
  if (carried.length > 1) return `UI approval carried or not required for ${carried.length} PRs`;
  return fallback;
}

const publishStatus = (github, repo, sha, state, description) => github.rest.repos.createCommitStatus({
  ...repo,sha,state,context:STATUS,description,
});

async function latestStatus(github, repo, sha) {
  const pages = github.paginate.iterator(github.rest.repos.listCommitStatusesForRef, {
    ...repo,ref:sha,per_page:100,
  });
  for await (const {data} of pages) {
    const latest = data.find(status => status.context.toLowerCase() === STATUS.toLowerCase());
    if (latest) return latest;
  }
}

// Status creation is append-only, with no compare-and-set. Serialize the
// read/write pair with request admission, without putting PR jobs in the
// worker's cancellable queue. GitHub creates a named ref at most once.
//
// A holder's job is killed at its timeout-minutes (5 at most here), and the
// lock is taken within 45 s of its tag being stamped, so a live lock is under
// about 6 minutes old. A lock older than 10 minutes has no live holder. Its
// age comes from the tagger date written into the lock's annotated tag object
// at creation. GitHub exposes no server-side time for ref or tag creation, so
// that stamp is the holder runner's clock, NTP-synced like the waiter's. A lock
// without a readable stamp (for example a legacy commit-target ref) is never
// broken: its age is unknown, so it keeps the 45 s wait and times out.
const LOCK_WAIT_MS = 45_000;
const LOCK_STALE_MS = 10 * 60_000;
const LOCK_TAGGER = {name:'ui-author-approval',email:'ui-author-approval@users.noreply.github.com'};

const createLockTag = async (github, context, sha) => (await github.rest.git.createTag({
  ...context.repo,
  tag:`ui-author-approval-lock-${sha}`,
  message:`UI author approval lock for ${sha}`,
  // A queue commit can contain unmerged workflow edits that GITHUB_TOKEN
  // cannot tag. Only the ref name keys the lock, so anchor its tag on main.
  object:context.eventName === 'merge_group'
    ? (await github.rest.git.getRef({...context.repo,ref:'heads/main'})).data.object.sha
    : context.sha,
  type:'commit',
  tagger:{...LOCK_TAGGER,date:new Date().toISOString()},
})).data.sha;

// Missing ref is a normal outcome: a holder may have released since our create.
const lockRef = async (github, repo, ref) => {
  try {
    return (await github.rest.git.getRef({...repo,ref})).data;
  } catch (error) {
    if (error.status === 404) return null;
    throw error;
  }
};

// Deleting an already released or broken lock is success.
const releaseLockRef = async (github, repo, ref) => {
  try {
    await github.rest.git.deleteRef({...repo,ref});
  } catch (error) {
    if (error.status !== 404) throw error;
  }
};

// Break a lock only if it is a stale annotated tag. GitHub has no compare-and-
// delete, so two waiters that both read the same stale tag could each delete
// the other's fresh lock. Creating a claim ref named after that stale tag object
// is atomic: only one waiter wins it and may delete the lock it inspected. Claim
// refs are kept, one per broken lock, because deleting them could let a late
// waiter claim again and remove a newer lock.
async function breakStaleLock(github, context, sha, held) {
  const repo = context.repo;
  if (held.object?.type !== 'tag') return false;
  const staleTag = held.object.sha;
  const {data: tag} = await github.rest.git.getTag({...repo,tag_sha:staleTag});
  const takenAt = Date.parse(tag.tagger?.date);
  if (!Number.isFinite(takenAt)) return false;
  const age = Date.now() - takenAt;
  if (age <= LOCK_STALE_MS) return false;
  try {
    await github.rest.git.createRef({...repo,ref:`refs/tags/ui-author-approval-break/${staleTag}`,sha:staleTag});
  } catch (error) {
    if (![409,422].includes(error.status)) throw error;
    return false;
  }
  // Another waiter may have broken and re-created the lock since our read.
  if ((await lockRef(github,repo,`tags/ui-author-approval-lock/${sha}`))?.object?.sha !== staleTag) return false;
  await releaseLockRef(github,repo,`tags/ui-author-approval-lock/${sha}`);
  console.warn(`Broke stale UI approval status lock for ${sha}: age ${Math.round(age / 1000)} s, lock tag ${staleTag}`);
  return true;
}

async function withStatusLock(github, context, sha, operation) {
  const ref = `tags/ui-author-approval-lock/${sha}`;
  const args = {...context.repo,ref};
  const deadline = Date.now() + LOCK_WAIT_MS;
  let lock = await createLockTag(github,context,sha);
  for (;;) {
    try {
      await github.rest.git.createRef({...args,ref:`refs/${ref}`,sha:lock});
      break;
    } catch (error) {
      if (![409,422].includes(error.status)) throw error;
      const held = await lockRef(github,context.repo,ref);
      if (held && await breakStaleLock(github,context,sha,held)) {
        lock = await createLockTag(github,context,sha);
        continue;
      }
      if (Date.now() >= deadline) {
        await publishStatus(github,context.repo,sha,'failure','UI approval status lock timed out; see workflow logs');
        throw new Error(`Could not acquire UI approval status lock: ${ref}`,{cause:error});
      }
      await delay(200 + Math.random() * 300);
    }
  }
  try {
    return await operation();
  } finally {
    await releaseLockRef(github,context.repo,ref);
  }
}

async function sameHeadCandidates(github, repo, sha, trigger = null) {
  // A commit status is shared by head SHA. Main-target PRs take precedence.
  // Without one, reconcile every open stack on that SHA. GitHub's commit-to-PR
  // index answers with one call, but it is filled asynchronously after a push.
  // It is trusted only when it already lists the open trigger PR on this head;
  // otherwise (historical heads included) every open PR is listed. The merge
  // queue lists every open main PR itself, so a same-head PR the index has not
  // reached yet is still judged before anything merges.
  let open = null;
  if (trigger?.state === 'open' && trigger.head?.sha === sha) {
    const associated = await github.paginate(github.rest.repos.listPullRequestsAssociatedWithCommit, {
      ...repo,commit_sha:sha,per_page:100,
    });
    if (associated.some(pr => pr.number === trigger.number && pr.state === 'open' && pr.head?.sha === sha)) {
      open = associated.filter(pr => pr.state === 'open');
    }
  }
  open ??= await github.paginate(github.rest.pulls.list, {...repo,state:'open',per_page:100});
  const sameHead = open.filter(pr => pr.head.sha === sha);
  const mainTargets = sameHead.filter(pr => pr.base.ref === 'main');
  return mainTargets.length ? mainTargets : sameHead;
}

function mergeGroupTailPR(headRef) {
  const match = String(headRef || '').match(/(?:^|\/)pr-([1-9][0-9]*)(?:-[a-f0-9]{7,40})?$/);
  if (!match) throw new Error('Unable to identify the tail PR in the merge-group ref');
  const number = Number(match[1]);
  if (!Number.isSafeInteger(number)) throw new Error('Invalid tail PR number in the merge-group ref');
  return number;
}

async function mergeGroupCommits(github, repo, baseSha, headSha) {
  const basehead = `${baseSha}...${headSha}`;
  const first = (await github.rest.repos.compareCommitsWithBasehead({
    ...repo,basehead,per_page:100,page:1,
  })).data;
  if (first.status !== 'ahead' || !Number.isSafeInteger(first.total_commits) || first.total_commits < 1) {
    throw new Error('Merge-group commit range is not a complete forward comparison');
  }
  const commits = [...(first.commits || [])];
  for (let page = 2; commits.length < first.total_commits; page++) {
    const next = (await github.rest.repos.compareCommitsWithBasehead({
      ...repo,basehead,per_page:100,page,
    })).data;
    if (!next.commits?.length || next.total_commits !== first.total_commits) {
      throw new Error('Incomplete merge-group commit evidence');
    }
    commits.push(...next.commits);
  }
  if (commits.length !== first.total_commits
      || commits.some(commit => !/^[a-f0-9]{40}$/.test(commit.sha || ''))) {
    throw new Error('Incomplete merge-group commit evidence');
  }
  return new Set(commits.map(commit => commit.sha));
}

async function mergeGroupCandidates(github, repo, group) {
  const tailNumber = mergeGroupTailPR(group.head_ref);
  const tail = (await github.rest.pulls.get({...repo,pull_number:tailNumber})).data;
  if (tail?.state !== 'open' || tail.base?.ref !== 'main'
      || !/^[a-f0-9]{40}$/.test(tail.head?.sha || '')) {
    throw new Error('Merge-group tail PR is not an open main-target PR');
  }
  const includedCommits = await mergeGroupCommits(github,repo,group.base_sha,group.head_sha);
  if (!includedCommits.has(tail.head.sha)) {
    throw new Error('Merge-group comparison does not contain its tail PR head');
  }
  const openMainPRs = await github.paginate(github.rest.pulls.list, {
    ...repo,state:'open',base:'main',per_page:100,
  });
  const candidates = openMainPRs.filter(pr => includedCommits.has(pr.head?.sha));
  if (!candidates.some(pr => pr.number === tailNumber && pr.head.sha === tail.head.sha)) {
    throw new Error('Unable to resolve every merge-group PR from its commit range');
  }
  return candidates;
}

// Approver comments and reviews on one PR.
async function approvals(github, repo, number) {
  const [comments, reviews] = await Promise.all([
    github.paginate(github.rest.issues.listComments, {...repo,issue_number:number,per_page:100}),
    github.paginate(github.rest.pulls.listReviews, {...repo,pull_number:number,per_page:100}),
  ]);
  return {comments, reviews};
}

// One approval request per PR, edited in place for each new head (an edit sends
// no new notification). Drafts get none: their status still fails, so they cannot
// merge, and the request is posted once the PR is ready for review.
async function requestApproval(github, repo, pr, comments, sha) {
  if (pr.draft) return;
  const marker = `${MARKER_PREFIX}:${sha} -->`;
  const own = comments.filter(c => c.user?.type === 'Bot' && c.user?.login === BOT_LOGIN
    && typeof c.body === 'string' && c.body.includes(MARKER_PREFIX));
  if (own.some(c => c.body.includes(marker))) return;
  const body = `${marker}\n@Git-on-my-level @aryanorastar @kodjima33 UI changes involving Git-on-my-level need UI approval at head \`${sha}\`. `
    + `Review the current diff, then comment \`/approve-ui ${sha}\` (David, Aryan, or Nik; a unique prefix of at least 7 characters also works). `
    + 'A GitHub **Approve** review on this head (David, Aryan, or Nik) also counts, from the next evaluation (a push or an approver comment). '
    + 'A later head keeps the approval while the PR\'s own UI changes stay the same, including after a rebase '
    + 'or a merge from main; a new or edited UI change needs a fresh one. To withdraw it, comment `/reject-ui <head SHA>` '
    + '(a changes-requested review also withdraws it from the next evaluation). This comment is updated for each new head. Non-UI work and unrelated access are unaffected.';
  const latest = own.sort((a, b) => a.id - b.id).at(-1);
  if (latest) await github.rest.issues.updateComment({...repo,comment_id:latest.id,body});
  else await github.rest.issues.createComment({...repo,issue_number:pr.number,body});
}

async function evaluateMergeGroup({github, context}) {
  const group = context.payload.merge_group || {};
  const headSha = group.head_sha;
  const baseSha = group.base_sha;
  if (!/^[a-f0-9]{40}$/.test(headSha || '') || !/^[a-f0-9]{40}$/.test(baseSha || '')
      || !['main','refs/heads/main'].includes(group.base_ref) || context.sha !== headSha) {
    throw new Error('Invalid merge-group UI approval inputs');
  }
  return withStatusLock(github,context,headSha,async () => {
    await publishStatus(github,context.repo,headSha,'pending','Checking UI approval for merge-group PRs');
    try {
      const candidates = await mergeGroupCandidates(github,context.repo,group);
      let allowed = true;
      const carried = [];
      for (const summary of candidates) {
        const pr = (await github.rest.pulls.get({...context.repo,pull_number:summary.number})).data;
        if (pr.state !== 'open' || pr.head.sha !== summary.head.sha || pr.base.ref !== 'main') {
          throw new Error('A merge-group PR changed during UI approval verification');
        }
        if (EXEMPT_PR_AUTHOR_IDS.has(pr.user?.id)) continue;
        const {files,commits,mergeBase} = await evidence(github,context.repo,pr);
        const {comments, reviews} = await approvals(github,context.repo,pr.number);
        const result = await decisionWithCarry(github,context.repo,pr,pr.base.sha,files,commits,comments,reviews,mergeBase);
        if (result.carry) carried.push(result.carry);
        allowed &&= result.allowed;
        if (result.required && !result.allowed && !result.waitingForProof) await requestApproval(github,context.repo,pr,comments,pr.head.sha);
      }
      for (const summary of candidates) {
        const current = (await github.rest.pulls.get({...context.repo,pull_number:summary.number})).data;
        if (current.state !== 'open' || current.head.sha !== summary.head.sha || current.base.ref !== 'main') {
          throw new Error('A merge-group PR changed during UI approval verification');
        }
      }
      await publishStatus(github,context.repo,headSha,allowed ? 'success' : 'failure',allowed
        ? carriedDescription(carried,'UI approval satisfied for every PR in the merge group')
        : 'Waiting for UI approval on one or more merge-group PRs');
    } catch (error) {
      await publishStatus(github,context.repo,headSha,'failure','Unable to verify UI approval; see workflow logs');
      throw error;
    }
  });
}

const WAITING_FOR_PROOF = 'Re-run UI approval after Panel SHIP and passing tests on this head';
const WAITING = 'Waiting for UI approval (David, Nik, or Aryan) on affected same-head PRs';
// Judges every PR on one head. The request job's inline pass stops with null at
// the first PR that needs approval: approvals, carry and the approval request
// comment are the worker's job.
async function judgeHead(github, repo, sha, candidates, trigger, {inline = false} = {}) {
  // A stacked PR is judged on what it adds to its lane, like a main PR. The
  // lane's own UI reaches main only through the lane's main-target PR, which this
  // gate and the merge group judge against main. Comparing a stack with main
  // charged #28081, a backend-only fix on a lane, for the lane's UI.
  const stack = candidates[0].base.ref !== 'main';
  let waitingForProof = false;
  let allowed = true;
  const carried = [];
  for (const summary of candidates) {
    const pr = (await github.rest.pulls.get({...repo,pull_number:summary.number})).data;
    if (pr.state !== 'open' || pr.head.sha !== sha || pr.base.ref !== summary.base.ref
      || pr.base.sha !== summary.base.sha) {
      throw new Error('PR snapshot changed');
    }
    if (EXEMPT_PR_AUTHOR_IDS.has(pr.user?.id)) continue;
    const {files,commits,mergeBase} = await evidence(github,repo,pr);
    if (inline) {
      if (decision(pr,files,commits,[]).required) return null;
      continue;
    }
    const {comments, reviews} = await approvals(github,repo,pr.number);
    const result = await decisionWithCarry(github,repo,pr,pr.base.sha,files,commits,comments,reviews,mergeBase);
    if (result.carry) carried.push(result.carry);
    allowed &&= result.allowed;
    waitingForProof ||= result.waitingForProof;
    if (result.required && !result.allowed && !result.waitingForProof) await requestApproval(github,repo,pr,comments,sha);
  }
  const latest = await sameHeadCandidates(github,repo,sha,trigger);
  const signature = list => list.map(pr => JSON.stringify([pr.number,pr.base.ref,pr.base.sha])).sort().join(',');
  if (signature(latest) !== signature(candidates)) throw new Error('PR set moved during verification');
  if (!allowed) return {allowed, description:waitingForProof ? WAITING_FOR_PROOF : WAITING};
  if (inline) {
    return {allowed, description:stack ? 'UI approval not required for stacked PR compared with its base'
      : 'UI approval not required on any same-head PR'};
  }
  return {allowed, description:carriedDescription(carried, stack
    ? 'UI approval satisfied or not required for stacked PR compared with its base'
    : 'UI approval satisfied or not required on all same-head PRs')};
}

async function evaluateHead({github, context, headSha, requestId}) {
  const repo = context.repo;
  const pull_number = Number(context.payload.inputs?.pull_number
    || context.payload.pull_request?.number || context.payload.issue?.number);
  let sha = headSha;
  let trigger = null;
  if (!sha) {
    trigger = (await github.rest.pulls.get({...repo,pull_number})).data;
    if (trigger.state !== 'open' || trigger.base.ref !== 'main') return;
    sha = trigger.head.sha;
  }
  const status = (state, description) => {
    if (!requestId) return publishStatus(github,repo,sha,state,description);
    return withStatusLock(github,context,sha,async () => {
      const latest = await latestStatus(github,repo,sha);
      if (latest?.node_id === requestId) await publishStatus(github,repo,sha,state,description);
    });
  };
  try {
    // The requesting PR only lets the same-head lookup use GitHub's commit index.
    trigger ??= await github.rest.pulls.get({...repo,pull_number}).then(({data}) => data, () => null);
    const candidates = await sameHeadCandidates(github,repo,sha,trigger);
    // Events can refer to historical heads that no open PR uses anymore.
    if (candidates.length === 0) return;
    if (!requestId) await status('pending','Checking account-scoped UI approval');
    const {allowed, description} = await judgeHead(github,repo,sha,candidates,trigger);
    await status(allowed ? 'success' : 'failure',description);
  } catch (error) {
    await status('failure','Unable to verify UI approval; see workflow logs');
    throw error;
  }
}
async function requestEvaluation({github, context}) {
  const event = context.payload;
  const pr = event.pull_request || await resolveCommentPR(github,context,event.issue.number);
  const heads = new Set([pr.head?.sha]);
  // Synchronize changes membership for both the event head and its predecessor.
  if (event.pull_request && event.action === 'synchronize') heads.add(event.before);
  if ([...heads].some(sha => !/^[a-f0-9]{40}$/.test(sha))) throw new Error('Invalid head SHA');
  const results = await Promise.allSettled([...heads].map(sha => requestHead({github,context,pr,sha})));
  const errors = results.filter(result => result.status === 'rejected').map(result => result.reason);
  if (errors.length) throw new AggregateError(errors,errors.map(error => error.message).join('\n'));
  return results.filter(result => result.value).length;
}

async function resolveCommentPR(github, context, pull_number) {
  try {
    const {data: pr} = await github.rest.pulls.get({...context.repo,pull_number});
    if (!/^[a-f0-9]{40}$/.test(pr.head?.sha)) throw new Error('Invalid head SHA');
    return pr;
  } catch (lookupError) {
    try {
      // issue_comment has no head SHA. GitHub owns this ref in the base
      // repository, including for fork PRs. Use it only to invalidate approval.
      const {data} = await github.rest.git.getRef({...context.repo,ref:`pull/${pull_number}/head`});
      const sha = data.object?.sha;
      if (!/^[a-f0-9]{40}$/.test(sha)) throw new Error('Invalid PR head ref');
      await withStatusLock(github,context,sha,() =>
        publishStatus(github,context.repo,sha,'failure','Unable to resolve PR for UI approval; see workflow logs'));
    } catch (invalidationError) {
      throw new AggregateError([lookupError,invalidationError],
        `PR #${pull_number} lookup failed and approval invalidation reported an error: ${invalidationError.message}`);
    }
    throw lookupError;
  }
}

// Budget for the request job's inline pass; a slower pass falls back to the worker.
const FAST_PATH_MS = 40_000;
// The request job concludes cheaply when no same-head PR needs approval (an
// exempt author, Git-on-my-level not involved, or no gated UI file) and
// dispatches the worker otherwise. Its pending status supersedes any earlier
// decision at once; the inline success is published only while that status is
// still the latest, so any later request (a /reject-ui, a new review) wins;
// otherwise the worker decides.
async function requestHead({github, context, pr, sha}) {
  const repo = context.repo;
  // The status belongs to the SHA. An exempt opener can share it with a
  // gated PR, and a synchronize event also reconciles the previous head.
  const historical = pr.state !== 'open' || pr.head.sha !== sha;
  const trigger = historical ? null : pr;
  const admitted = await withStatusLock(github,context,sha,async () => {
    let candidates;
    try {
      candidates = await sameHeadCandidates(github,repo,sha,trigger);
    } catch (error) {
      await publishStatus(github,repo,sha,'failure','Unable to verify UI approval; see workflow logs');
      throw error;
    }
    if (!candidates.length && historical) return null;
    if (candidates.length && candidates.every(candidate => EXEMPT_PR_AUTHOR_IDS.has(candidate.user?.id))) {
      await publishStatus(github,repo,sha,'success','UI approval skipped for exempt PR authors');
      return {done:true};
    }
    await publishStatus(github,repo,sha,'pending',REQUESTING);
    return {candidates,requestId:(await latestStatus(github,repo,sha))?.node_id};
  });
  if (!admitted) return false;
  if (admitted.done) return true;
  const verdict = admitted.candidates.length && admitted.requestId
    ? await fastVerdict(github,repo,sha,admitted.candidates,trigger) : null;
  return withStatusLock(github,context,sha,async () => {
    // A status read can lag its write, so a mismatch is either a newer request
    // or this one unseen. The worker re-judges current evidence in both cases;
    // returning here would leave the status pending with nothing to conclude it.
    if (verdict && (await latestStatus(github,repo,sha))?.node_id === admitted.requestId) {
      await publishStatus(github,repo,sha,'success',verdict);
      return true;
    }
    try {
      await github.rest.actions.createWorkflowDispatch({
        ...repo,
        workflow_id:'ui-author-approval.yml',
        ref:'main',
        inputs:{pull_number:String(pr.number),head_sha:sha},
      });
    } catch (error) {
      await publishStatus(github,repo,sha,'failure','Could not dispatch UI approval evaluation; see workflow logs');
      throw new Error(`Could not request UI approval evaluation for ${sha}: ${error.message}`,{cause:error});
    }
    // Dispatch arrival is unordered. Any surviving worker may evaluate the
    // latest successfully dispatched request, after capturing its status ID.
    await publishStatus(github,repo,sha,'pending',READY);
    return true;
  });
}

// The success description when no same-head PR needs approval, else null
// (approval needed, evidence incomplete or unreadable, or over budget).
async function fastVerdict(github, repo, sha, candidates, trigger) {
  let timer;
  const judged = judgeHead(github,repo,sha,candidates,trigger,{inline:true});
  judged.catch(() => {});
  try {
    const result = await Promise.race([judged, new Promise(resolve => { timer = setTimeout(resolve, FAST_PATH_MS, null); })]);
    return result?.allowed ? result.description : null;
  } catch (error) {
    console.warn(`UI approval inline check fell back to the worker: ${error.message}`);
    return null;
  } finally {
    clearTimeout(timer);
  }
}

async function evaluateDispatch({github, context}) {
  const {pull_number, head_sha: headSha} = context.payload.inputs;
  const pullNumber = Number(pull_number);
  if (!/^[1-9][0-9]*$/.test(pull_number) || !Number.isSafeInteger(pullNumber)
      || !/^[a-f0-9]{40}$/.test(headSha)) {
    throw new Error('Invalid UI approval evaluation inputs');
  }
  const latest = await withStatusLock(github,context,headSha,() => latestStatus(github,context.repo,headSha));
  // Re-running the existing worker after evidence arrives is safe only for
  // the matching wait status. The final write still compares its node ID.
  const retry = latest?.state === 'failure' && latest.description === WAITING_FOR_PROOF;
  if (!latest?.node_id || (!retry && (latest.state !== 'pending' || latest.description !== READY))) return;
  return evaluateHead({github,context,headSha,requestId:latest.node_id});
}

module.exports = evaluateHead;
module.exports.requestEvaluation = requestEvaluation;
module.exports.evaluateDispatch = evaluateDispatch;
module.exports.evaluateMergeGroup = evaluateMergeGroup;
module.exports.decision = decision;
module.exports.evidence = evidence;
module.exports.carryCandidate = carryCandidate;
module.exports.sameUIChange = sameUIChange;
module.exports.cleanRevert = cleanRevert;
module.exports.swiftUI = swiftUI;
module.exports.stripSwiftComments = stripSwiftComments;
module.exports.dartPureAnalytics = dartPureAnalytics;
module.exports.withStatusLock = withStatusLock;
module.exports.uiFiles = uiFiles;
module.exports.approverDecisions = approverDecisions;
module.exports.swiftStateHunksInert = swiftStateHunksInert;
module.exports.EXEMPT_PR_AUTHOR_IDS = EXEMPT_PR_AUTHOR_IDS;
module.exports.APPROVER_IDS = APPROVER_IDS;
