const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {decision, swiftUI} = require('../ui-author-approval.cjs');
const actor = {id:9387252,login:'Git-on-my-level'};
const nik = {id:43514161,login:'kodjima33'};
const peter = {id:20745917};
const pr = {user:{id:1},head:{sha:'a'.repeat(40)},commits:1,changed_files:1};
const ui = [{filename:'app/lib/pages/home.dart'}];
const approve = {id:1,user:nik,body:`/approve-ui ${pr.head.sha}`};
test('opener, author, committer and coauthor are gated', () => {
  assert.equal(decision({...pr,user:actor},ui,[],[]).allowed,false);
  for (const commit of [{author:actor},{committer:actor},{authors:[actor]}]) {
    assert.equal(decision(pr,ui,[commit],[]).allowed,false);
    assert.equal(decision(pr,ui,[commit],[approve]).allowed,true);
  }
});
test('other accounts and non-UI work pass; renamed UI is gated', () => {
  assert.equal(decision(pr,ui,[],[]).allowed,true);
  for (const filename of ['backend/router.py','app/lib/providers/home.dart','app/lib/backend/http/api.dart']) {
    assert.equal(decision({...pr,user:actor},[{filename}],[],[]).allowed,true);
  }
  assert.equal(decision({...pr,user:actor},[{filename:'archive/file',previous_filename:ui[0].filename}],[],[]).allowed,false);
});
test('Nik and David can approve only the current head; third accounts are ignored', () => {
  const p = {...pr,user:actor};
  for (const user of [nik,actor]) {
    assert.equal(decision(p,ui,[],[{...approve,user}]).allowed,true);
    assert.equal(decision(p,ui,[],[{...approve,user,body:'/approve-ui '+ 'b'.repeat(40)}]).allowed,false);
  }
  assert.equal(decision(p,ui,[],[{...approve,user:peter}]).allowed,false);
  assert.equal(decision(p,ui,[],[]).allowed,false);
});
test('newest head command wins across either approver regardless of API order', () => {
  const p = {...pr,user:actor};
  for (const user of [nik,actor]) {
    const earlier = {...approve,user:user === nik ? actor : nik};
    const reject = {...approve,id:2,user,body:`/reject-ui ${pr.head.sha}`};
    assert.equal(decision(p,ui,[],[reject,earlier]).allowed,false);
    assert.equal(decision(p,ui,[],[reject,{...earlier,id:3}]).allowed,true);
    assert.equal(decision(p,ui,[],[earlier,{...reject,user:{id:3}}]).allowed,true);
    assert.equal(decision(p,ui,[],[earlier,{...reject,body:'/reject-ui '+ 'b'.repeat(40)}]).allowed,true);
  }
});
test('a command counts only as the whole first non-empty line; a rationale may follow it', () => {
  const p = {...pr,user:actor};
  const sha = pr.head.sha;
  const body = text => [{...approve,body:text}];
  assert.equal(decision(p,ui,[],body(`/approve-ui ${sha}`)).allowed,true);
  assert.equal(decision(p,ui,[],body(`\n  /approve-ui ${sha}  \r\nReviewed the diff and screenshots.\n`)).allowed,true);
  assert.equal(decision(p,ui,[],body(`/approve-ui ${sha.slice(0,7)}\nLooks right.`)).allowed,true);
  assert.equal(decision(p,ui,[],body(`Reviewed the diff and screenshots.\n/approve-ui ${sha}`)).allowed,false);
  assert.equal(decision(p,ui,[],body(`/approve-ui ${sha} looks good\nmore`)).allowed,false);
  assert.equal(decision(p,ui,[],body(`> /approve-ui ${sha}`)).allowed,false);
  // A rejection with a rationale still withdraws a prior approval (fail closed).
  const reject = {...approve,id:2,body:`/reject-ui ${sha}\nThe spacing regressed.`};
  assert.equal(decision(p,ui,[],[approve,reject]).allowed,false);
  assert.equal(decision(p,ui,[],[approve,{...reject,body:`The spacing regressed.\n/reject-ui ${sha}`}]).allowed,true);
  // Only approver IDs count, rationale or not.
  assert.equal(decision(p,ui,[],[{...approve,user:peter,body:`/approve-ui ${sha}\nok`}]).allowed,false);
});
test('API truncation fails closed even with approval', () => {
  assert.equal(decision({...pr,commits:250},ui,[],[approve]).allowed,false);
  assert.equal(decision({...pr,changed_files:3001},ui,[],[approve]).allowed,false);
});
test('comment filtering matches the implementation approver IDs; reviews trigger nothing', () => {
  const workflow = readFileSync(join(__dirname,'../../workflows/ui-author-approval.yml'),'utf8');
  const source = readFileSync(join(__dirname,'../ui-author-approval.cjs'),'utf8');
  const resolveJob = workflow.split('  resolve:\n')[1].split('\n  guard:\n')[0];
  const priorityJob = workflow.split('  priority:\n')[1].split('\n  resolve:\n')[0];
  const declarations = Object.fromEntries([...source.matchAll(/const (NIK_ID|ACTOR_ID|ARYAN_ID|PETER_ID) = (\d+);/g)]
    .map(([,name,id]) => [name,Number(id)]));
  assert.deepEqual(declarations,{ACTOR_ID:9387252,NIK_ID:43514161,PETER_ID:20745917,ARYAN_ID:106255197});
  assert.match(source,/const APPROVER_IDS = new Set\(\[NIK_ID, ACTOR_ID, ARYAN_ID\]\)/);
  assert.match(source,/const EXEMPT_PR_AUTHOR_IDS = new Set\(\[PETER_ID, NIK_ID, ARYAN_ID\]\)/);
  const approverIds = [declarations.NIK_ID,declarations.ACTOR_ID,declarations.ARYAN_ID].sort((a,b) => a-b);
  const sorted = list => JSON.parse(list).sort((a,b) => a-b);
  assert.match(resolveJob,/github\.event_name == 'issue_comment'/);
  assert.match(resolveJob,/github\.event\.issue\.pull_request/);
  assert.match(resolveJob,/github\.event\.comment\.user\.id/);
  assert.match(workflow,/issue_comment:\n    types: \[created, edited, deleted\]/);
  // pull_request_review would run the PR merge ref's workflow definition with write access (panel F1).
  assert.doesNotMatch(workflow.split("\njobs:\n")[0],/pull_request_review/);
  assert.doesNotMatch(workflow,/github\.event\.review\./);
  const commentIds = resolveJob.match(/fromJSON\('(\[[0-9,]+\])'\), github\.event\.comment\.user\.id\)/);
  assert.ok(commentIds,'the comment condition must list the allowed approver IDs');
  assert.deepEqual(sorted(commentIds[1]),approverIds);
  assert.equal(workflow.match(/ref: \$\{\{ github\.workflow_sha \}\}/g)?.length,2);
  // Priority routing: every approver's command comment; the author policy stays the one shared with
  // mobile-pr-checks.yml and mobile-app-checks.yml (scripts/ci/test_nightly_main_workflow.py).
  const priorityComment = [...priorityJob.matchAll(/github\.event\.comment\.user\.id == (\d+)/g)].map(([,id]) => Number(id));
  assert.deepEqual(priorityComment.sort((a,b) => a-b),approverIds);
  // Both jobs load the shared path rules next to the script.
  assert.equal(workflow.match(/\n            \.github\/scripts\/ui-paths\.json\n/g)?.length,2);
});
const run = require('../ui-author-approval.cjs');
function fixture() {
  const p = {...pr,number:1,user:actor,state:'open',base:{ref:'main',sha:'c'.repeat(40)}};
  const prs = [p];
  const comments = {1:[]};
  const reviews = {};
  const statuses = [];
  const calls = [];
  const refs = new Set();
  // Ref name -> object sha, and tag object sha -> tagger, as GitHub would store them.
  const refShas = new Map();
  const tagObjects = new Map();
  let commentId = 1000;
  const github = {rest:{pulls:{get:async ({pull_number}) => ({data:prs.find(p => p.number === pull_number)}),list:'prs',
    listReviews:'reviews'},
    issues:{listComments:'comments',createComment:async ({issue_number,body}) => {
      comments[issue_number].push({id:commentId++,user:{type:'Bot',login:'github-actions[bot]'},body});
    },updateComment:async ({comment_id,body}) => {
      const comment = Object.values(comments).flat().find(c => c.id === comment_id);
      if (!comment) throw Object.assign(new Error('Not Found'),{status:404});
      comment.body = body;
    }},git:{
      createTag:async ({tagger}) => {
        const sha = require('node:crypto').randomBytes(20).toString('hex');
        tagObjects.set(sha,{tagger});
        return {data:{sha}};
      },
      getTag:async ({tag_sha}) => {
        if (!tagObjects.has(tag_sha)) throw Object.assign(new Error('Not Found'),{status:404});
        return {data:tagObjects.get(tag_sha)};
      },
      createRef:async ({ref,sha}) => {
        const key = ref.slice('refs/'.length);
        if (refs.has(key)) throw Object.assign(new Error('Reference already exists'),{status:422});
        refs.add(key);
        refShas.set(key,sha);
      },
      getRef:async ({ref}) => {
        if (!refs.has(ref)) throw Object.assign(new Error('Reference not found'),{status:404});
        const sha = refShas.get(ref) || 'e'.repeat(40);
        return {data:{object:{sha,type:tagObjects.has(sha) ? 'tag' : 'commit'}}};
      },
      deleteRef:async ({ref}) => {
        if (!refs.delete(ref)) throw Object.assign(new Error('Reference does not exist'),{status:404});
        refShas.delete(ref);
      },
    },repos:{listPullRequestsAssociatedWithCommit:'assoc',
      getContent:async () => { throw Object.assign(new Error('Not Found'),{status:404}); },
      createCommitStatus:async s => statuses.push({...s,node_id:String(statuses.length + 1)}),compareCommitsWithBasehead:async args => {
      calls.push(args);
      if (args.basehead === `${'b'.repeat(40)}...${'f'.repeat(40)}`) {
        return {data:{status:'ahead',files:[],commits:prs.map(candidate => ({sha:candidate.head.sha})),total_commits:prs.length}};
      }
      return {data:{status:'ahead',files:ui,commits:[{sha:'d'.repeat(40)}],total_commits:1}};
    }}},paginate:async (method,args) => method === 'prs'
      ? prs.filter(p => p.state === args.state).map(p => ({...p}))
      : method === 'assoc' ? prs.filter(p => p.head.sha === args.commit_sha).map(p => ({...p}))
      : method === 'reviews' ? reviews[args.pull_number] || [] : comments[args.issue_number],
    graphql:async (query,args) => ({repository:Object.fromEntries(Object.entries(args).filter(([key]) => /^o\d+$/.test(key))
      .map(([key,oid]) => [`c${key.slice(1)}`,{oid,authors:{totalCount:0,nodes:[]}}]))})};
  github.paginate.iterator = async function* (method,{ref}) {
    yield {data:statuses.filter(s => s.sha === ref).reverse()};
  };
  const context = {repo:{owner:'test',repo:'test'},sha:p.base.sha,payload:{pull_request:{...p}}};
  return {p,prs,comments,reviews,statuses,calls,github,context,refs,refShas,tagObjects};
}
function mergeGroupContext(f, tail = 1) {
  const headSha = 'f'.repeat(40);
  return {...f.context,sha:headSha,payload:{action:'checks_requested',merge_group:{
    base_sha:'b'.repeat(40),base_ref:'refs/heads/main',head_sha:headSha,
    head_ref:`refs/heads/gh-readonly-queue/main/pr-${tail}`,
  }}};
}
test('merge-group resolver can create approval marker comments', () => {
  const workflow = readFileSync(join(__dirname,'../../workflows/ui-author-approval.yml'),'utf8');
  const [resolveJob] = workflow.split('\n  guard:\n');
  assert.match(resolveJob,/^      issues: write$/m);
});
test('comment requests skip bot authors and edits that touch no UI command', () => {
  const workflow = readFileSync(join(__dirname,'../../workflows/ui-author-approval.yml'),'utf8');
  const [resolveJob] = workflow.split('\n  guard:\n');
  assert.match(resolveJob,/github\.event\.comment\.user\.type != 'Bot'/);
  assert.match(resolveJob,/github\.event\.action != 'edited'/);
  assert.match(resolveJob,/contains\(github\.event\.comment\.body, '-ui '\)/);
  assert.match(resolveJob,/contains\(github\.event\.changes\.body\.from, '-ui '\)/);
  assert.match(resolveJob,/github\.event_name == 'merge_group'/);
});
test('over 100 same-head requests coalesce on main and keep the latest decision', async () => {
  const workflow = readFileSync(join(__dirname,'../../workflows/ui-author-approval.yml'),'utf8');
  const [requestJob, workerJob] = workflow.split('\n  guard:\n');
  assert.doesNotMatch(requestJob,/^\s*concurrency:/m);
  assert.match(workerJob,/if: github\.event_name == 'workflow_dispatch' && github\.ref == 'refs\/heads\/main'/);
  assert.match(workerJob,/group: .*inputs\.head_sha/);
  assert.match(workerJob,/cancel-in-progress: false/);
  assert.doesNotMatch(workerJob,/^\s*queue:/m);

  const f = fixture();
  const {github, context} = f;
  let pending;
  let requests = 0;
  github.rest.actions = {createWorkflowDispatch:async request => {
    assert.equal(request.ref,'main');
    assert.equal(request.workflow_id,'ui-author-approval.yml');
    assert.deepEqual(request.inputs,{pull_number:'1',head_sha:f.p.head.sha});
    // Model the platform's single waiting slot for the main worker.
    pending = request.inputs;
    requests++;
  }};
  const evaluate = inputs => run.evaluateDispatch({github,context:{...context,payload:{inputs}}});
  const atDecision = Promise.withResolvers();
  const finish = Promise.withResolvers();
  const list = github.paginate;
  github.paginate = Object.assign(async (method,args) => {
    const result = await list(method,args);
    if (method === 'comments' && requests === 1) {
      atDecision.resolve();
      const snapshot = [...result];
      await finish.promise;
      return snapshot;
    }
    return result;
  },{iterator:list.iterator});
  f.comments[1].push(approve);
  await run.requestEvaluation(f);
  const running = evaluate(pending);
  pending = undefined;
  await atDecision.promise;

  const commentContext = {...context,payload:{issue:{number:1,pull_request:{}}}};
  try {
    for (let i = 0; i < 101; i++) await run.requestEvaluation({github,context:commentContext});
    f.comments[1].push({id:2,user:nik,body:`/reject-ui ${f.p.head.sha}`});
    await run.requestEvaluation({github,context:commentContext});
    assert.equal(requests,103);
    assert.ok(f.statuses.every(s => s.state === 'pending'));
  } finally {
    finish.resolve();
    await running;
  }
  await evaluate(pending);
  assert.deepEqual(f.statuses.filter(s => s.state !== 'pending').map(({state,sha}) => [state,sha]),[
    ['failure',f.p.head.sha],
  ]);
});
test('a dispatch rejection replaces a same-head approval and cannot be evaluated by an old dispatch', async () => {
  const f = fixture();
  const {github,context,statuses,refs} = f;
  let inputs;
  github.rest.actions = {createWorkflowDispatch:async request => {inputs = request.inputs;}};
  f.comments[1].push(approve);
  await run.requestEvaluation(f);
  const evaluate = () => run.evaluateDispatch({github,context:{...context,payload:{inputs}}});
  await evaluate();
  assert.equal(statuses.at(-1).state,'success');
  github.rest.actions.createWorkflowDispatch = async () => {
    assert.equal(statuses.at(-1).state,'pending');
    throw new Error('rate limited');
  };
  await assert.rejects(run.requestEvaluation(f),/Could not request UI approval evaluation.*rate limited/);
  await evaluate();
  assert.deepEqual(statuses.map(s => s.state),['pending','pending','success','pending','failure']);
  assert.equal(refs.size,0);
});
test('a rejection invalidates prior success when the PR lookup fails', async () => {
  const f = fixture();
  const {github,context,statuses} = f;
  let inputs;
  github.rest.actions = {createWorkflowDispatch:async request => {inputs = request.inputs;}};
  f.comments[1].push(approve);
  await run.requestEvaluation(f);
  const evaluate = () => run.evaluateDispatch({github,context:{...context,payload:{inputs}}});
  await evaluate();
  assert.equal(statuses.at(-1).state,'success');

  const comment = {id:2,user:nik,body:`/reject-ui ${f.p.head.sha}`};
  f.comments[1].push(comment);
  const payload = {action:'created',issue:{number:1,pull_request:{}},comment};
  github.rest.pulls.get = async () => {throw new Error('PR lookup unavailable');};
  const getRef = github.rest.git.getRef;
  github.rest.git.getRef = async args => args.ref === 'pull/1/head'
    ? {data:{object:{sha:f.p.head.sha}}} : getRef(args);
  github.rest.actions.createWorkflowDispatch = async () => assert.fail('unresolved PR was dispatched');
  await assert.rejects(run.requestEvaluation({github,context:{...context,payload}}),/PR lookup unavailable/);
  await evaluate();
  assert.deepEqual(statuses.filter(s => s.state !== 'pending').map(s => [s.sha,s.state]),[
    [f.p.head.sha,'success'],[f.p.head.sha,'failure'],
  ]);
});
test('a request times out on a leaked lock and supersedes prior success', async t => {
  const f = fixture();
  const {github,context,statuses,refs} = f;
  let inputs;
  github.rest.actions = {createWorkflowDispatch:async request => {inputs = request.inputs;}};
  f.comments[1].push(approve);
  await run.requestEvaluation(f);
  await run.evaluateDispatch({github,context:{...context,payload:{inputs}}});
  assert.equal(statuses.at(-1).state,'success');

  const ref = `tags/ui-author-approval-lock/${f.p.head.sha}`;
  refs.add(ref);
  let now = 0;
  t.mock.method(Date,'now',() => (now += 45_000));
  github.rest.actions.createWorkflowDispatch = async () => assert.fail('blocked request was dispatched');
  await assert.rejects(run.requestEvaluation(f),/Could not acquire UI approval status lock/);
  assert.equal(statuses.at(-1).state,'failure');
  assert.equal(statuses.at(-1).sha,f.p.head.sha);
  assert.deepEqual([...refs],[ref]);
});
// A lock as the fixed script creates it: an annotated tag stamped `ageMs` before `now`.
function plantLock(f, sha, ageMs, now = Date.now()) {
  const tag = require('node:crypto').randomBytes(20).toString('hex');
  const ref = `tags/ui-author-approval-lock/${sha}`;
  f.tagObjects.set(tag,{tagger:{name:'x',email:'x@example.invalid',date:new Date(now - ageMs).toISOString()}});
  f.refs.add(ref);
  f.refShas.set(ref,tag);
  return tag;
}
test('a lock older than 10 minutes is broken, logged, and replaced by the request', async t => {
  const f = fixture();
  const ref = `tags/ui-author-approval-lock/${f.p.head.sha}`;
  const stale = plantLock(f, f.p.head.sha, 11 * 60_000);
  const warn = t.mock.method(console,'warn',() => {});
  let dispatched = 0;
  f.github.rest.actions = {createWorkflowDispatch:async () => {dispatched++;}};
  f.comments[1].push(approve);
  assert.equal(await run.requestEvaluation(f),1);
  assert.equal(dispatched,1);
  assert.equal(warn.mock.callCount(),1);
  const [message] = warn.mock.calls[0].arguments;
  assert.match(message,new RegExp(`stale UI approval status lock for ${f.p.head.sha}: age \\d+ s`));
  assert.ok(f.refs.has(`tags/ui-author-approval-break/${stale}`),'the break is claimed on the stale tag');
  assert.equal(f.refs.has(ref),false,'the lock is released after the request');
});
test('a lock younger than 10 minutes is waited on for 45 s and never broken', async t => {
  const f = fixture();
  const ref = `tags/ui-author-approval-lock/${f.p.head.sha}`;
  const live = plantLock(f, f.p.head.sha, 60_000);
  const warn = t.mock.method(console,'warn',() => {});
  const base = Date.now();
  let now = base;
  t.mock.method(Date,'now',() => (now += 45_000));
  f.github.rest.actions = {createWorkflowDispatch:async () => assert.fail('blocked request was dispatched')};
  f.comments[1].push(approve);
  await assert.rejects(run.requestEvaluation(f),/Could not acquire UI approval status lock/);
  assert.equal(warn.mock.callCount(),0);
  assert.equal(f.refShas.get(ref),live,'the live holder keeps its lock');
  assert.equal(f.refs.has(`tags/ui-author-approval-break/${live}`),false);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('two waiters breaking one stale lock: exactly one holds it at a time', async t => {
  const f = fixture();
  const sha = f.p.head.sha;
  plantLock(f, sha, 11 * 60_000);
  t.mock.method(console,'warn',() => {});
  // Hold both waiters after they have read the same stale tag, so each
  // could delete the lock the other just created if breaking were not claimed.
  const bothRead = Promise.withResolvers();
  let reads = 0;
  const getTag = f.github.rest.git.getTag;
  f.github.rest.git.getTag = async args => {
    const result = await getTag(args);
    if (++reads === 2) bothRead.resolve();
    await bothRead.promise;
    return result;
  };
  // Slow the first lock delete so the other waiter can delete and re-create
  // in between, which is the interleaving that would give two holders.
  const deleteRef = f.github.rest.git.deleteRef;
  let deletes = 0;
  f.github.rest.git.deleteRef = async args => {
    if (++deletes === 1) await new Promise(resolve => setTimeout(resolve,100));
    return deleteRef(args);
  };
  let inside = 0, maxInside = 0;
  const ran = [];
  const hold = name => run.withStatusLock(f.github,f.context,sha,async () => {
    inside++;
    maxInside = Math.max(maxInside,inside);
    ran.push(name);
    await new Promise(resolve => setTimeout(resolve,300));
    inside--;
    return name;
  });
  const results = await Promise.all([hold('a'),hold('b')]);
  assert.equal(maxInside,1,'no two operations ran under the lock at once');
  assert.deepEqual(results.sort(),['a','b']);
  assert.deepEqual(ran.sort(),['a','b']);
  assert.equal(f.refs.has(`tags/ui-author-approval-lock/${sha}`),false);
});
test('releasing a lock that is already gone does not fail the request', async () => {
  const f = fixture();
  f.comments[1].push(approve);
  f.github.rest.actions = {createWorkflowDispatch:async () => {}};
  f.github.rest.git.deleteRef = async ({ref}) => {
    f.refs.delete(ref);
    throw Object.assign(new Error('Reference does not exist'),{status:404});
  };
  assert.equal(await run.requestEvaluation(f),1);
  assert.equal(f.statuses.at(-1).state,'pending');
});
test('request admission waits for a success write already in flight', async () => {
  const f = fixture();
  const {github,context,statuses} = f;
  let inputs;
  github.rest.actions = {createWorkflowDispatch:async request => {inputs = request.inputs;}};
  f.comments[1].push(approve);
  await run.requestEvaluation(f);
  const writing = Promise.withResolvers();
  const requested = Promise.withResolvers();
  const finish = Promise.withResolvers();
  const save = github.rest.repos.createCommitStatus;
  github.rest.repos.createCommitStatus = async status => {
    if (status.state === 'success') {
      writing.resolve();
      await finish.promise;
    }
    await save(status);
  };
  const getRef = github.rest.git.getRef;
  github.rest.git.getRef = async args => {
    const result = await getRef(args);
    requested.resolve();
    return result;
  };
  const running = run.evaluateDispatch({github,context:{...context,payload:{inputs}}});
  await writing.promise;
  const request = run.requestEvaluation(f);
  try {
    await requested.promise;
    assert.deepEqual(statuses.map(s => s.state),['pending','pending']);
  } finally {
    finish.resolve();
    await Promise.all([running,request]);
  }
  assert.deepEqual(statuses.map(s => s.state),['pending','pending','success','pending','pending']);
});
test('the request job publishes success for exempt PRs without dispatching a worker', async () => {
  for (const author of [peter,nik]) {
    const f = fixture();
    f.p.user = author;
    f.context.payload.pull_request = {...f.p};
    f.prs.push({...f.p,number:2,user:nik});
    assert.equal(await run.requestEvaluation(f),1);
    assert.deepEqual(f.statuses.map(({state,sha}) => [state,sha]),[['success',f.p.head.sha]]);
    assert.equal(f.calls.length,0);
  }
});
test('an exempt synchronize dispatches the old shared head and checks the new one inline', async () => {
  const f = fixture();
  const before = f.p.head.sha;
  f.prs.push({...f.p,number:2});
  f.p.user = peter;
  f.p.head = {sha:'e'.repeat(40)};
  f.context.payload = {action:'synchronize',before,pull_request:{...f.p}};
  const dispatched = [];
  f.github.rest.actions = {createWorkflowDispatch:async ({inputs}) => dispatched.push(inputs.head_sha)};
  assert.equal(await run.requestEvaluation(f),2);
  assert.deepEqual(dispatched,[before]);
  assert.deepEqual(f.statuses.filter(s => s.sha === f.p.head.sha).map(s => s.state),['success']);
  // The same exempt request now shares its current head with the gated PR.
  f.prs[1].head = f.p.head;
  f.context.payload = {issue:{number:1,pull_request:{}}};
  await run.requestEvaluation(f);
  assert.deepEqual(dispatched,[before,f.p.head.sha]);
  assert.equal(f.statuses.at(-1).state,'pending');
});
test('the dispatched worker rejects invalid routing inputs before writing status', async () => {
  const {github, context, statuses} = fixture();
  const dispatch = inputs => run.evaluateDispatch({github,context:{repo:context.repo,payload:{inputs}}});
  await assert.rejects(dispatch({pull_number:'1',head_sha:'main'}),/Invalid UI approval evaluation inputs/);
  await assert.rejects(dispatch({pull_number:'0',head_sha:pr.head.sha}),/Invalid UI approval evaluation inputs/);
  assert.deepEqual(statuses,[]);
});
test('merge-group status requires UI approval from every PR represented in the group', async () => {
  const f = fixture();
  f.p.user = actor;
  f.comments[1].push(approve);
  const second = {...f.p,number:2,head:{sha:'e'.repeat(40)}};
  f.prs.push(second);
  f.comments[2] = [{...approve,id:2,body:`/approve-ui ${second.head.sha}`}];

  await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f,2)});
  const groupStatuses = f.statuses.filter(status => status.sha === 'f'.repeat(40));
  assert.deepEqual(groupStatuses.map(status => status.state),['pending','success']);
  assert.equal(groupStatuses.at(-1).context,'UI author approval');

  const rejected = fixture();
  rejected.p.user = actor;
  const unapproved = {...rejected.p,number:2,head:{sha:'e'.repeat(40)}};
  rejected.prs.push(unapproved);
  rejected.comments[2] = [];
  await run.evaluateMergeGroup({github:rejected.github,context:mergeGroupContext(rejected,2)});
  const rejectedStatuses = rejected.statuses.filter(status => status.sha === 'f'.repeat(40));
  assert.deepEqual(rejectedStatuses.map(status => status.state),['pending','failure']);
  assert.equal(rejected.comments[2].some(comment => comment.user?.type === 'Bot'),true);
});
test('merge queue skips evidence only for PRs opened by Peter or Nik', async () => {
  const f = fixture();
  f.p.user = peter;
  f.p.changed_files = 3001;
  const tail = {...f.p,number:2,user:nik,head:{sha:'e'.repeat(40)}};
  f.prs.push(tail);
  await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f,2)});
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.calls.length,1); // Only the merge-group membership comparison.
  f.p.user = actor;
  await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f,2)});
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.equal(f.comments[1].length,1);
});
test('merge-group status fails closed when its tail PR cannot be resolved', async () => {
  const f = fixture();
  await assert.rejects(
    run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f,99)}),
    /open main-target PR/,
  );
  assert.deepEqual(f.statuses.filter(status => status.sha === 'f'.repeat(40)).map(status => status.state),[
    'pending','failure',
  ]);
});
test('synchronize still reconciles both active heads if one dispatch fails', async () => {
  const f = fixture();
  const before = f.p.head.sha;
  const current = 'e'.repeat(40);
  f.prs.push({...f.p,number:2});
  f.comments[2] = [approve];
  f.p.head = {sha:current};
  f.context.payload = {action:'synchronize',before,pull_request:{...f.p}};
  let inputs;
  f.github.rest.actions = {createWorkflowDispatch:async request => {
    if (request.inputs.head_sha === current) throw new Error('dispatch failed for current head');
    inputs = request.inputs;
  }};
  await assert.rejects(run.requestEvaluation(f),/dispatch failed for current head/);
  assert.equal(inputs.head_sha,before);
  await run.evaluateDispatch({...f,context:{...f.context,payload:{inputs}}});
  assert.deepEqual(f.statuses.filter(s => s.sha === before).map(s => s.state),['pending','pending','success']);
  assert.deepEqual(f.statuses.filter(s => s.sha === current).map(s => s.state),['pending','failure']);
});
test('a closed event only dispatches if its head is still in use', async () => {
  const f = fixture();
  f.p.state = 'closed';
  f.context.payload.action = 'closed';
  f.context.payload.pull_request.state = 'closed';
  const requests = [];
  f.github.rest.actions = {createWorkflowDispatch:async request => requests.push(request)};
  assert.equal(await run.requestEvaluation(f),0);
  assert.deepEqual(requests,[]);
  assert.deepEqual(f.statuses,[]);

  f.prs.push({...f.p,number:2,state:'open'});
  assert.equal(await run.requestEvaluation(f),1);
  assert.equal(requests[0].inputs.head_sha,f.p.head.sha);
  assert.deepEqual(f.statuses.map(s => s.state),['pending','pending']);
});
test('workflow blocks repeatedly, notifies once per head, approves and revokes', async () => {
  const f = fixture();
  await run(f); await run(f); await run(f);
  assert.equal(f.comments[1].length,1);
  assert.ok(f.comments[1][0].body.includes('@kodjima33'));
  assert.equal(f.statuses.at(-1).state,'failure');
  f.comments[1].push(approve); await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  f.comments[1].pop(); await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  f.p.head = {sha:'b'.repeat(40)};
  f.comments[1].push(approve); await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  // One request comment per PR, edited in place to name the new head.
  const requests = f.comments[1].filter(c => c.user.type === 'Bot');
  assert.equal(requests.length,1);
  assert.ok(requests[0].body.includes(`<!-- ui-author-approval:git-on-my-level:${'b'.repeat(40)} -->`));
  assert.ok(requests[0].body.includes('@aryanorastar') && requests[0].body.includes('@kodjima33'));
  f.github.graphql = async () => {throw new Error('API failure');};
  await assert.rejects(run(f),/API failure/);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('Peter and Nik skip evidence on their own main and stacked PRs', async () => {
  for (const author of [peter,nik]) {
    for (const setup of [fixture,stackFixture]) {
      const f = setup();
      f.p.user = author;
      f.p.commits = 250;
      await run(f);
      assert.equal(f.statuses.at(-1).state,'success');
      assert.equal(f.calls.length,0);
      assert.deepEqual(f.comments[1],[]);
    }
  }
});
test('an exempt opener sharing a SHA cannot clear the actor PR requirement', async () => {
  const f = fixture();
  f.prs.push({...f.p,number:2,user:peter}); f.comments[2]=[];
  f.context.payload.pull_request.number=2;
  await run(f); assert.equal(f.statuses.at(-1).state,'failure');
  f.comments[1].push(approve);
  await run(f); assert.equal(f.statuses.at(-1).state,'success');
});
function stackFixture() {
  const f = fixture();
  f.p.base = {ref:'lane/firestore',sha:'b'.repeat(40)};
  f.context.payload = {issue:{number:1,pull_request:{}}};
  const main = 'c'.repeat(40);
  // A stack is judged against its own lane base; main is never read.
  f.github.rest.git = {getRef:async () => assert.fail('a stack does not compare with main')};
  return {...f,main,headSha:f.p.head.sha};
}
// #28081: an 11-line backend fix stacked on lane/retire-stale-referrals was asked
// for UI approval because the lane's own UI (#28079) was charged to it.
test('a stacked backend-only PR clears approval even when its lane carries UI', async () => {
  const f = stackFixture();
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    f.calls.push(args);
    const files = args.basehead.startsWith(`${f.p.base.sha}...`) ? [{filename:'backend/router.py'}]
      : [{filename:'backend/router.py'}, ...ui];
    return {data:{files,commits:[],total_commits:0}};
  };
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'UI approval satisfied or not required for stacked PR compared with its base');
  assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${f.headSha}`]);
  assert.equal(f.comments[1].length,0);
});
test('a stacked PR that adds UI to its lane requires approval at the exact head', async () => {
  const f = stackFixture();
  await run(f);
  assert.equal(f.calls[0].basehead,`${f.p.base.sha}...${f.headSha}`);
  assert.equal(f.statuses.at(-1).state,'failure');
  f.comments[1].push(approve);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
});
test('a main-target PR sharing the stack head takes precedence over stack approval', async () => {
  const f = stackFixture();
  f.prs.push({...f.p,number:2,base:{ref:'main',sha:f.main}});
  f.comments[1].push(approve);
  f.comments[2] = [];
  f.github.rest.git.getRef = async () => assert.fail('stack fallback used despite a main PR');
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('same-head stacks require an approval on each affected PR', async () => {
  const f = stackFixture();
  f.prs.push({...f.p,number:2,base:{ref:'lane/batch',sha:'e'.repeat(40)}});
  f.comments[1].push(approve);
  f.comments[2] = [];
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${f.headSha}`,`${'e'.repeat(40)}...${f.headSha}`]);
  f.comments[2].push(approve);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
});
test('stack approval refuses if the lane moves during verification', async () => {
  const f = stackFixture();
  f.comments[1].push(approve);
  const paginate = f.github.paginate;
  f.github.paginate = (method,args) => {
    if (method === 'comments') f.prs[0] = {...f.p,base:{...f.p.base,sha:'d'.repeat(40)}};
    return paginate(method,args);
  };
  await assert.rejects(run(f),/moved during verification/);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('all evidence is immutable across H -> B -> H movement', async () => {
  const f = fixture();
  f.github.rest.pulls.listFiles = () => {throw new Error('mutable files forbidden');};
  f.github.rest.pulls.listCommits = () => {throw new Error('mutable commits forbidden');};
  await run(f);
  assert.equal(f.calls[0].basehead,`${f.p.base.sha}...${f.p.head.sha}`);
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:Array(300).fill(ui[0]),commits:[],total_commits:0}});
  await assert.rejects(run(f),/Incomplete immutable file/);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('actual desktop view locations are gated, services stay out', () => {
  for (const filename of ['desktop/windows/src/renderer/src/insightToast.tsx',
    'desktop/macos/Desktop/Sources/FloatingControlBar/FloatingControlBarView.swift',
    'desktop/macos/Desktop/Sources/Onboarding/SecondBrain/SBOnboardingView.swift']) {
    assert.equal(decision({...pr,user:actor},[{filename}],[],[]).allowed,false,filename);
  }
  for (const filename of ['desktop/macos/Desktop/Sources/Services/TranscriptionService.swift',
    'desktop/windows/src/main/transcription.ts']) {
    assert.equal(decision({...pr,user:actor},[{filename}],[],[]).allowed,true,filename);
  }
});

test('an unused locked SHA leaves its status and the current head alone', async () => {
  const f = stackFixture();
  await run({...f,headSha:'e'.repeat(40)});
  assert.equal(f.statuses.length,0);
  assert.equal(f.calls.length,0);
});
test('a comment on a closed PR preserves its historical status', async () => {
  const f = stackFixture();
  f.p.state = 'closed';
  await run(f);
  assert.deepEqual(f.statuses,[]);
  assert.deepEqual(f.calls,[]);

  // A closed trigger can still share the head with an open stack.
  f.prs.push({...f.p,number:2,state:'open'});
  f.comments[2] = [approve];
  await run(f);
  assert.deepEqual(f.statuses.map(s => [s.sha,s.state]),[
    [f.headSha,'pending'], [f.headSha,'success'],
  ]);
});
test('arbitrarily named SwiftUI file is gated by immutable contents', async () => {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename:'desktop/macos/Desktop/Sources/IntegrationNudges/IntegrationNudgeCard.swift'}],commits:[],total_commits:0}});
  const refs = [];
  f.github.rest.repos.getContent = async ({ref}) => {refs.push(ref);return {data:{encoding:'base64',size:Buffer.byteLength('import SwiftUI\nstruct IntegrationNudgeCard: View {}'),content:Buffer.from('import SwiftUI\nstruct IntegrationNudgeCard: View {}').toString('base64')}};};
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.deepEqual(refs,[f.p.base.sha,f.p.head.sha]);
  f.github.rest.repos.getContent = async () => ({data:{encoding:'base64',size:Buffer.byteLength('import Foundation\nclass Service {}'),content:Buffer.from('import Foundation\nclass Service {}').toString('base64')}});
  await run(f); assert.equal(f.statuses.at(-1).state,'success');
});

test('arbitrarily named AppKit panel requires approval', async () => {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename:'desktop/macos/Desktop/Sources/Chrome/CustomChrome.swift'}],commits:[],total_commits:0}});
  f.github.rest.repos.getContent = async () => ({data:{encoding:'base64',size:Buffer.byteLength('import AppKit; class CustomChrome: NSPanel {}'),content:Buffer.from('import AppKit; class CustomChrome: NSPanel {}').toString('base64')}});
  await run(f); assert.equal(f.statuses.at(-1).state,'failure');
});

test('moved trigger still reconciles revoked approval on remaining locked-head PR', async () => {
  const f = fixture(); const locked = f.p.head.sha;
  f.prs.push({...f.p,number:2,head:{sha:'e'.repeat(40)},user:{id:2}});
  f.context.payload.pull_request.number=2; f.comments[2]=[];
  await run({...f,headSha:locked});
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.ok(f.statuses.every(s => s.sha === locked));
});

function largeSwiftFixture(source, filename = 'desktop/macos/Desktop/Sources/Services/Large.generated.swift') {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename}],commits:[],total_commits:0}});
  const body = source + ' '.repeat(1128966 - Buffer.byteLength(source));
  const sha = require('node:crypto').createHash('sha1').update(`blob ${Buffer.byteLength(body)}\0${body}`).digest('hex');
  const metadata = {encoding:'none',content:'',size:Buffer.byteLength(body),sha};
  const refs = [], blobs = [];
  f.github.rest.repos.getContent = async ({ref,path}) => {
    refs.push(ref); assert.equal(path,filename); return {data:{...metadata}};
  };
  f.github.rest.git = {getBlob:async ({file_sha}) => {
    blobs.push(file_sha);
    return {data:{...metadata,encoding:'base64',content:Buffer.from(body).toString('base64')}};
  }};
  return {...f,metadata,refs,blobs};
}
test('other large generated Swift is scanned at both immutable refs without a waiver', async () => {
  const f = largeSwiftFixture('import Foundation\n');
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.deepEqual(f.refs,[f.p.base.sha,f.p.head.sha]);
  assert.deepEqual(f.blobs,[f.metadata.sha,f.metadata.sha]);
  const ui = largeSwiftFixture('import SwiftUI\nstruct Big: View {}\n');
  await run(ui);
  assert.equal(ui.statuses.at(-1).state,'failure');
  ui.comments[1].push(approve); await run(ui);
  assert.equal(ui.statuses.at(-1).state,'success');
});
test('large Swift rejects absent, oversized, mismatched and truncated blob evidence', async () => {
  for (const mutation of ['sha','size','encoding','content','404','500','oversize','missing-sha']) {
    const f = largeSwiftFixture('import Foundation\n');
    const getBlob = f.github.rest.git.getBlob;
    f.github.rest.git.getBlob = async args => {
      if (mutation === '404' || mutation === '500') throw Object.assign(new Error('blob unavailable'),{status:Number(mutation)});
      const result = await getBlob(args);
      result.data[mutation] = mutation === 'size' ? 1 : 'invalid';
      return result;
    };
    if (mutation === 'oversize') f.metadata.size = 10000001;
    if (mutation === 'missing-sha') delete f.metadata.sha;
    await assert.rejects(run(f));
    assert.equal(f.statuses.at(-1).state,'failure',mutation);
  }
});

const generatedApiFiles = [
  'desktop/windows/src/renderer/src/lib/omiApi.generated.ts',
  'web/app/src/lib/omiApi.generated.ts',
  'web/admin/lib/services/omi-api/omiApi.generated.ts',
  'web/personas-open-source/src/lib/omiApi.generated.ts',
  'desktop/macos/Desktop/Sources/Generated/OmiApi.generated.swift',
];
test('generated API outputs alone pass without approval or Swift source fetches', async () => {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{
    files:generatedApiFiles.map(filename => ({filename})),commits:[],total_commits:0,
  }});
  f.github.rest.repos.getContent = async () => assert.fail('generated API source must not be fetched');
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.comments[1].length,0);
  const large = largeSwiftFixture('import SwiftUI\nstruct Big: View {}\n',generatedApiFiles.at(-1));
  await run(large);
  assert.equal(large.statuses.at(-1).state,'success');
  assert.deepEqual(large.refs,[]);
  assert.deepEqual(large.blobs,[]);
});
test('generated API outputs do not exempt real UI, other generated UI, or renamed UI', () => {
  const p = {...pr,user:actor};
  const files = generatedApiFiles.map(filename => ({filename}));
  for (const filename of [
    'web/app/src/features/settings/Settings.tsx',
    'web/personas-open-source/src/components/Profile.generated.tsx',
    'desktop/macos/Desktop/Sources/Views/Other.generated.swift',
  ]) {
    assert.equal(decision(p,[...files,{filename}],[],[]).required,true,filename);
    assert.equal(decision(p,[...files,{filename}],[],[]).allowed,false,filename);
  }
  assert.equal(decision(p,[{filename:generatedApiFiles[0],previous_filename:ui[0].filename}],[],[]).required,true);
});
test('renames to or from the exempt Swift output still inspect the other Swift path', async () => {
  for (const reverse of [false,true]) {
    const f = fixture();
    const paths = [generatedApiFiles.at(-1),'desktop/macos/Desktop/Sources/Services/Custom.swift'];
    if (reverse) paths.reverse();
    f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{
      files:[{filename:paths[0],previous_filename:paths[1]}],commits:[],total_commits:0,
    }});
    const refs = [];
    f.github.rest.repos.getContent = async ({path,ref}) => {
      assert.equal(path,'desktop/macos/Desktop/Sources/Services/Custom.swift');
      refs.push(ref);
      const source = 'import SwiftUI\nstruct Custom: View {}';
      return {data:{encoding:'base64',size:Buffer.byteLength(source),content:Buffer.from(source).toString('base64')}};
    };
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure');
    assert.deepEqual(refs,[f.p.base.sha,f.p.head.sha]);
  }
});

const {carryCandidate} = require('../ui-author-approval.cjs');
const A = 'a'.repeat(40), B = 'b'.repeat(40), C = 'c'.repeat(40);
const cmd = (id, verb, sha, user = nik) => ({id, user, body:`/${verb}-ui ${sha}`});
test('R29 carry candidate: newest approver command must approve an earlier head', () => {
  assert.deepEqual(carryCandidate([cmd(1,'approve',A)],B),{sha:A,login:nik.login});
  assert.deepEqual(carryCandidate([cmd(1,'approve',A),cmd(2,'approve',C,actor)],B),{sha:C,login:actor.login});
  assert.equal(carryCandidate([cmd(2,'reject',C),cmd(1,'approve',A)],B),null);
  assert.equal(carryCandidate([cmd(1,'approve',A),cmd(2,'reject',B)],B),null);
  assert.equal(carryCandidate([cmd(1,'approve',A),cmd(2,'approve',B)],B),null);
  assert.equal(carryCandidate([cmd(1,'approve',A,{id:3})],B),null);
  assert.equal(carryCandidate([],B),null);
  assert.equal(carryCandidate([{id:1,user:nik,body:`/approve-ui ${A} please`}],B),null);
});
function carryFixture({rangeFiles, status = 'ahead', ahead_by = 1, behind_by = 0, total_commits = ahead_by}) {
  const f = fixture();
  const approved = f.p.head.sha;
  f.p.head = {sha:B};
  f.comments[1].push(cmd(1,'approve',approved));
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    f.calls.push(args);
    if (args.basehead === `${approved}...${B}`) {
      return {data:{files:rangeFiles,commits:[{sha:B}],total_commits,status,ahead_by,behind_by}};
    }
    if (args.basehead === `${'b'.repeat(40)}...${'f'.repeat(40)}`) {
      return {data:{status:'ahead',files:[],commits:[{sha:B}],total_commits:1}};
    }
    return {data:{files:ui,commits:[{sha:B}],total_commits:1}};
  };
  return {...f,approved};
}
test('R29 workflow carries approval across a backend fix or a non-UI merge from main', async () => {
  for (const [ahead_by, rangeFiles] of [
    [1, [{filename:'backend/router.py'}]],
    [3, [{filename:'backend/router.py'}, {filename:'docs/guide.md'}]],
  ]) {
    const f = carryFixture({ahead_by,rangeFiles});
    await run(f);
    assert.equal(f.statuses.at(-1).state,'success');
    assert.equal(f.statuses.at(-1).description,'Approved by kodjima33 (carried from aaaaaaa; no gated UI changes)');
    assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${B}`,`${f.approved}...${B}`]);
    assert.equal(f.comments[1].filter(c => c.user.type === 'Bot').length,0);
  }
});
test('merge-group status reports the carried approval', async () => {
  const f = carryFixture({rangeFiles:[{filename:'backend/router.py'}]});
  await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f)});
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'Approved by kodjima33 (carried from aaaaaaa; no gated UI changes)');
});
test('a current-head command takes precedence over a prior approval', async () => {
  for (const [verb, expected] of [['approve','success'],['reject','failure']]) {
    const f = carryFixture({rangeFiles:[{filename:'backend/router.py'}]});
    f.comments[1].push(cmd(2,verb,B,actor));
    await run(f);
    assert.equal(f.statuses.at(-1).state,expected);
    assert.doesNotMatch(f.statuses.at(-1).description,/carried/);
    assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${B}`]);
  }
});
test('R29 carry refuses gated UI changes and a later reject suppresses all carry', async () => {
  for (const [label, opts] of [
    ['ui', {rangeFiles:[{filename:'app/lib/pages/home.dart'}]}],
    ['renamed-ui', {rangeFiles:[{filename:'archive/x',previous_filename:'app/lib/widgets/x.dart'}]}],
  ]) {
    const f = carryFixture(opts);
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure',label);
  }
  const f = carryFixture({rangeFiles:[{filename:'backend/router.py'}]});
  f.comments[1].push(cmd(2,'reject',f.approved));
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${B}`]);
});
test('unsafe or malformed Compare evidence cannot fall through to PR-owned UI equivalence', async () => {
  const nonUI = {filename:'backend/router.py'};
  for (const [label, range] of [
    ['behind', {status:'behind',ahead_by:0,behind_by:1,total_commits:0}],
    ['contradictory ancestry', {behind_by:1}],
    ['missing ancestry', {behind_by:undefined}],
    ['diverged with inconsistent counts', {status:'diverged',behind_by:0}],
    ['missing files', {files:undefined}],
    ['malformed filename', {files:[{}]}],
    ['gate script', {files:[{filename:'.github/scripts/ui-author-approval.cjs'}]}],
    ['renamed workflow', {files:[{filename:'archive/approval.yml',status:'renamed',
      previous_filename:'.github/workflows/ui-author-approval.yml'}]}],
    ['API failure', null],
  ]) {
    const same = [home('@@ -1 +1 @@\n+Text(a)')];
    const f = contentFixture({approvedFiles:same,headFiles:same});
    const compare = f.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => {
      if (args.basehead !== `${f.approved}...${B}`) return compare(args);
      if (range === null) throw new Error('Compare unavailable');
      return {data:{status:'ahead',ahead_by:1,behind_by:0,total_commits:1,files:[nonUI],...range}};
    };
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure',label);
    assert.deepEqual(f.calls.map(c => c.basehead),[`${f.p.base.sha}...${B}`],label);
  }
});
// #27994: approved at ae4564e, then a merge from main (609 commits; approved..head
// listed 300 of 1,578 files) dropped the approval though the PR's own UI hunks
// were unchanged. Too large to list is not unsafe: the range takes no shortcut
// and the PR-own-change proof decides.
test('a merge from main too large to list carries only through the PR-owned UI proof', async () => {
  const truncated = Array.from({length:300},(_, i) => ({filename:`backend/${i}.py`}));
  const mainMerge = {status:'ahead',ahead_by:609,behind_by:0,total_commits:609,files:truncated};
  // Gate sources by ref; an unlisted range carries only when they match at both heads.
  const gateSource = (f, changedAt = null) => {
    f.github.rest.repos.getContent = async ({path, ref}) => {
      assert.match(path,/ui-author-approval\.(cjs|yml)$|ui-paths\.json$/);
      const text = ref === changedAt ? `${path} v2` : `${path} v1`;
      return {data:{encoding:'base64',size:Buffer.byteLength(text),content:Buffer.from(text).toString('base64')}};
    };
    return f;
  };
  const withRange = (f, range) => {
    gateSource(f);
    const compare = f.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => {
      if (args.basehead !== `${f.approved}...${B}`) return compare(args);
      f.calls.push(args);
      return {data:range};
    };
    return f;
  };
  const same = [home('@@ -1 +1 @@\n+Text(a)')];
  const f = withRange(contentFixture({approvedFiles:same,headFiles:same}), mainMerge);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'Approved by kodjima33 (carried from aaaaaaa; same PR UI changes)');
  assert.ok(f.calls.some(c => c.basehead === `${f.p.base.sha}...${f.approved}`));

  // The same range with a new PR-owned UI hunk needs a fresh approval.
  const edited = withRange(contentFixture({approvedFiles:same,headFiles:[home('@@ -1 +1 @@\n+Text(b)')]}), mainMerge);
  await run(edited);
  assert.equal(edited.statuses.at(-1).state,'failure');

  // An unlisted range cannot show a gate edit, so the PR's own diff is checked for one.
  const gate = {filename:'.github/scripts/ui-author-approval.cjs', status:'modified', patch:'@@ -1 +1 @@\n+x'};
  const gated = withRange(contentFixture({approvedFiles:same,headFiles:[...same,gate]}), mainMerge);
  await run(gated);
  assert.equal(gated.statuses.at(-1).state,'failure');

  // A gate edit brought in from main refuses too: unseen in the capped list, seen in the sources.
  const fromMain = gateSource(withRange(contentFixture({approvedFiles:same,headFiles:same}), mainMerge), B);
  await run(fromMain);
  assert.equal(fromMain.statuses.at(-1).state,'failure');
  // And a gate path the capped list does show refuses without reading sources.
  const shown = withRange(contentFixture({approvedFiles:same,headFiles:same}),
    {...mainMerge, files:[...truncated.slice(1), {filename:'.github/workflows/ui-author-approval.yml'}]});
  shown.github.rest.repos.getContent = async () => assert.fail('a listed gate edit refuses first');
  await run(shown);
  assert.equal(shown.statuses.at(-1).state,'failure');

  // A rebase whose ranges both sides exceed the cap follows the same rule.
  const rebase = {status:'diverged',ahead_by:609,behind_by:3,total_commits:609,files:truncated};
  const rebased = gateSource(contentFixture({approvedFiles:same,headFiles:same}));
  const compare = rebased.github.rest.repos.compareCommitsWithBasehead;
  rebased.github.rest.repos.compareCommitsWithBasehead = async args => {
    if (args.basehead === `${rebased.approved}...${B}`) return {data:rebase};
    if (args.basehead === `${B}...${rebased.approved}`) {
      return {data:{status:'diverged',ahead_by:3,behind_by:609,total_commits:3,files:truncated}};
    }
    return compare(args);
  };
  await run(rebased);
  assert.equal(rebased.statuses.at(-1).state,'success');
});
test('R29 carry scans Swift in the range by content', async () => {
  const f = carryFixture({rangeFiles:[{filename:'desktop/macos/Desktop/Sources/Chrome/Custom.swift'}]});
  const source = 'import SwiftUI\nstruct Custom: View {}';
  f.github.rest.repos.getContent = async () => ({data:{encoding:'base64',size:Buffer.byteLength(source),content:Buffer.from(source).toString('base64')}});
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
});

// David 2026-11-28: the PR's own UI hunks decide, not ancestry.
function contentFixture({approvedFiles, headFiles}) {
  const f = carryFixture({rangeFiles:[]});
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    f.calls.push(args);
    const [base, head] = args.basehead.split('...');
    if (base === f.approved || base === B) {
      return {data:{files:[],commits:[{sha:head}],total_commits:1,status:'diverged',ahead_by:1,behind_by:1}};
    }
    const files = head === f.approved ? approvedFiles : head === B ? headFiles
      : [{filename:'app/lib/pages/home.dart'}];
    return {data:{files,commits:[{sha:head}],total_commits:1,status:'diverged'}};
  };
  return f;
}
const home = (patch, extra = {}) => ({filename:'app/lib/pages/home.dart', status:'modified', patch, ...extra});
test('a rebase keeps the approval when the PR UI hunks are the same at moved lines', async () => {
  const f = contentFixture({
    approvedFiles:[home('@@ -10,2 +10,3 @@\n ctx\n+Text(a)'), {filename:'backend/x.py', patch:'@@ -1 +1 @@\n+1'}],
    headFiles:[home('@@ -40,2 +40,3 @@\n ctx\n+Text(a)'), {filename:'backend/x.py', patch:'@@ -1 +1 @@\n+2'}],
  });
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'Approved by kodjima33 (carried from aaaaaaa; same PR UI changes)');
  assert.ok(f.calls.some(c => c.basehead === `${f.p.base.sha}...${f.approved}`));
});
test('a main merge with upstream UI changes must prove the same PR-owned edits', async () => {
  const same = [home('@@ -1 +1 @@\n+Text(a)')];
  const f = contentFixture({approvedFiles:same,headFiles:same});
  const compare = f.github.rest.repos.compareCommitsWithBasehead;
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    const response = await compare(args);
    if (args.basehead === `${f.approved}...${B}`) {
      Object.assign(response.data,{status:'ahead',behind_by:0,ahead_by:3,total_commits:3,
        files:[{filename:'app/lib/widgets/upstream.dart'}]});
    }
    return response;
  };
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'Approved by kodjima33 (carried from aaaaaaa; same PR UI changes)');
  assert.ok(f.calls.some(c => c.basehead === `${f.p.base.sha}...${f.approved}`));
});
test('a gate edit on the approved side of a true rebase blocks even identical PR UI hunks', async () => {
  const same = [home('@@ -1 +1 @@\n+Text(a)')];
  const f = contentFixture({approvedFiles:same,headFiles:same});
  const compare = f.github.rest.repos.compareCommitsWithBasehead;
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    const response = await compare(args);
    if (args.basehead === `${B}...${f.approved}`) {
      response.data.files = [{filename:'.github/workflows/ui-author-approval.yml'}];
    }
    return response;
  };
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.ok(!f.calls.some(c => c.basehead === `${f.p.base.sha}...${f.approved}`));
});
test('content carry refuses edited, added, removed, unreadable and patchless UI changes', async () => {
  for (const [label, approvedFiles, headFiles] of [
    ['edited', [home('@@ -1 +1 @@\n+Text(a)')], [home('@@ -1 +1 @@\n+Text(b)')]],
    ['added', [home('@@ -1 +1 @@\n+Text(a)')], [home('@@ -1 +1 @@\n+Text(a)'),
      {filename:'app/lib/widgets/new.dart', status:'added', patch:'@@ -0,0 +1 @@\n+x'}]],
    ['removed', [home('@@ -1 +1 @@\n+Text(a)'), {filename:'app/lib/widgets/w.dart', status:'added', patch:'@@ -0,0 +1 @@\n+x'}],
      [home('@@ -1 +1 @@\n+Text(a)')]],
    ['patchless', [home(undefined)], [home(undefined)]],
    ['truncated', Array(300).fill(home('@@ -1 +1 @@\n+a')), Array(300).fill(home('@@ -1 +1 @@\n+a'))],
  ]) {
    const f = contentFixture({approvedFiles, headFiles});
    await run(f).catch(() => {});  // a truncated head list fails the whole evaluation closed
    assert.equal(f.statuses.at(-1).state,'failure',label);
  }
  const f = contentFixture({approvedFiles:[home('@@ -1 +1 @@\n+Text(a)')], headFiles:[home('@@ -1 +1 @@\n+Text(a)')]});
  f.comments[1].push(cmd(2,'reject',f.approved));
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure','a later reject still withdraws');
});

test('a stack carry compares the PR UI change against its lane base, not main', async () => {
  const own = [home('@@ -1 +1 @@\n+Text(a)')];
  const stacked = (approvedFiles, headFiles) => {
    const f = contentFixture({approvedFiles, headFiles});
    f.p.base = {ref:'lane/x', sha:'c'.repeat(40)};
    f.context.payload = {issue:{number:1,pull_request:{}}};
    f.headSha = B;
    const lockRefs = f.github.rest.git.getRef;
    f.github.rest.git.getRef = async args => {
      assert.notEqual(args.ref,'heads/main','a stack does not compare with main');
      return lockRefs(args);
    };
    return f;
  };
  // The lane gaining UI of its own does not change what this PR adds to it.
  const f = stacked(own, own);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.ok(f.calls.some(c => c.basehead === `${f.p.base.sha}...${f.approved}`));
  // A new UI hunk in the stacked PR itself refuses the carry.
  const g = stacked(own, [...own, {filename:'app/lib/widgets/lane.dart', status:'added', patch:'@@ -0,0 +1 @@\n+L2'}]);
  await run(g);
  assert.equal(g.statuses.at(-1).state,'failure');
});

// David 2026-11-29: the gate fires on what a user sees, and stays closed when unsure.
test('Swift that only imports a UI framework is not UI; anything that can draw is', () => {
  for (const source of [
    'import AppKit\nfinal class Opener { func open(_ url: URL) { NSWorkspace.shared.open(url) } }',
    'import AppKit\nlet pasteboard = NSPasteboard.general\nlet apps = NSRunningApplication.runningApplications(withBundleIdentifier: id)',
    'import SwiftUI\nfinal class Store: ObservableObject { @Published var count = 0 }',
    'import Foundation\nstruct DesktopBoundarySignal: Encodable, Equatable, Sendable {}',
  ]) assert.equal(swiftUI(source),false,source);
  for (const source of [
    'import SwiftUI\nstruct Card: View { var body: some View { EmptyView() } }',
    'import SwiftUI\nextension Store { var tint: Color { .red } }',
    'import SwiftUI\nfinal class Model: ObservableObject { @State var open = false }',
    'import SwiftUI\nfunc label() -> Text { Text("Hi") }',
    'import AppKit\nfunc warn() { let alert = NSAlert(); alert.runModal() }',
    'import AppKit\nlet item = NSStatusBar.system.statusItem(withLength: 24)',
    'import AppKit\nfunc tint() -> NSColor { .systemRed }',
    'import Cocoa\nfunc front() { NSApp.activate(ignoringOtherApps: true) }',
    'import AppKit\nfinal class Chrome: NSPanel {}',
    'final class Bare: Base, NSViewController {}',
    'import SwiftUI\nextension Thing { func style() -> some ShapeStyle { .tint } }',
    // Rendering policy with no view in the file: sizes, radii and positions decide what is drawn.
    'import SwiftUI\nenum NodeVisualPolicy { static func radius(zoom: CGFloat) -> CGFloat { zoom > 1 ? 16 : 12 } }',
    'import AppKit\nimport SwiftUI\nstruct RenderPlanner { let viewportSize: CGSize; let maximumNodeLimit = 1_200 }',
    'import AppKit\nfunc origin(in frame: NSRect) -> NSPoint { frame.origin }',
  ]) assert.equal(swiftUI(source),true,source);
});
test('a Swift file that imports AppKit for a non-drawing API needs no approval', async () => {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename:'desktop/macos/Desktop/Sources/AppState/AppState+ListenEvents.swift'}],commits:[],total_commits:0}});
  const reply = source => async () => ({data:{encoding:'base64',size:Buffer.byteLength(source),content:Buffer.from(source).toString('base64')}});
  f.github.rest.repos.getContent = reply('import AppKit\nfunc open(_ url: URL) { NSWorkspace.shared.open(url) }');
  await run(f); assert.equal(f.statuses.at(-1).state,'success');
  // Drawing at either side of the diff keeps the requirement.
  f.github.rest.repos.getContent = async ({ref}) => reply(ref === f.p.base.sha
    ? 'import AppKit\nfunc warn() { NSAlert().runModal() }' : 'import AppKit\nfunc warn() {}')();
  await run(f); assert.equal(f.statuses.at(-1).state,'failure');
});
test('test sources are not UI; the views they test are', async () => {
  const gated = p => decision({...pr,user:actor},[{filename:p}],[],[]).allowed === false;
  for (const filename of ['web/app/src/components/settings/PlansSheet.checkout.test.tsx',
    'desktop/windows/src/renderer/src/BarApp.test.tsx', 'web/app/src/components/__tests__/Row.tsx',
    'desktop/windows/src/renderer/src/chat.spec.tsx']) assert.equal(gated(filename),false,filename);
  for (const filename of ['web/app/src/components/settings/PlansSheet.tsx', 'desktop/windows/src/renderer/src/BarApp.tsx',
    'web/app/src/components/Contest.tsx', 'web/app/src/components/latest.tsx', 'app/lib/pages/test/page.dart',
    'desktop/macos/Desktop/Sources/Views/SpeedTestView.swift']) assert.equal(gated(filename),true,filename);
  // A rename between a test and a view is a view change.
  assert.equal(decision({...pr,user:actor},[{filename:'web/app/src/components/Row.test.tsx',
    previous_filename:'web/app/src/components/Row.tsx'}],[],[]).allowed,false);
  // macOS tests are not fetched or scanned, even when they build views.
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename:'desktop/macos/Desktop/Tests/ChatViewTests.swift'}],commits:[],total_commits:0}});
  f.github.rest.repos.getContent = async () => assert.fail('test sources are not read');
  await run(f); assert.equal(f.statuses.at(-1).state,'success');
});
test('generated l10n output stays gated, with or without its .arb source', () => {
  const out = ['app/lib/l10n/app_localizations.dart','app/lib/l10n/app_localizations_de.dart'].map(filename => ({filename}));
  assert.equal(decision({...pr,user:actor},out,[],[]).allowed,false);
  assert.equal(decision({...pr,user:actor},[{filename:'app/lib/l10n/app_en.arb'},...out],[],[]).allowed,false);
});
test('a later hand edit to generated l10n output drops a carried approval', async () => {
  const arb = patch => ({filename:'app/lib/l10n/app_en.arb', status:'modified', patch});
  const out = patch => ({filename:'app/lib/l10n/app_localizations_en.dart', status:'modified', patch});
  const edited = contentFixture({approvedFiles:[arb('@@ -1 +1 @@\n+"a": "A"'), out('@@ -10 +10 @@\n+String get a => "A";')],
    headFiles:[arb('@@ -1 +1 @@\n+"a": "A"'), out('@@ -10 +10 @@\n+String get a => "Changed by hand";')]});
  await run(edited); assert.equal(edited.statuses.at(-1).state,'failure');
});

// David 2026-12-02: ask only when a PR changes what a user sees. Measured on 105
// flagged PRs (omi-workspace data/run-2026-12-02-ui-approval-gate).
const gatedFiles = files => decision({...pr,user:actor},files,[],[]).required;
const dart = (patch, extra = {}) => ({filename:'app/lib/pages/home/page.dart', status:'modified', patch, ...extra});
// commentsOnly is what evidence() sets after reading both sides (tested through run() below).
const read = file => ({...file, commentsOnly:true});
test('comment-only Dart and Swift edits in UI files need no approval once both sides were read', () => {
  assert.equal(gatedFiles([read(dart('@@ -1,3 +1,9 @@\n+// The home page: capture start/stop.\n+//\n+/// Doc.\n ctx'))]),false);
  assert.equal(gatedFiles([read({filename:'desktop/macos/Desktop/Sources/MainWindow/DesktopHomeView.swift', status:'modified',
    patch:'@@ -1 +1 @@\n-  // The badge says "Saved"\n+  // The badge says "Waiting"'})]),false);
  // Swift found by content is released the same way.
  assert.equal(gatedFiles([read({filename:'desktop/macos/Desktop/Sources/AppState.swift', ui:true, status:'modified',
    patch:'@@ -1 +1,3 @@\n+// Root observable app state.\n+\n ctx'})]),false);
  assert.equal(gatedFiles([read(dart('@@ -1,2 +1,3 @@\n-// old\n+// new'))]),false);
  // The patch alone never releases a file.
  assert.equal(gatedFiles([dart('@@ -1,2 +1,3 @@\n-// old\n+// new')]),true);
});
test('a code line, a rename, JSX or a missing patch keeps the gate', () => {
  for (const [label, file] of [
    ['code', dart('@@ -1 +1,2 @@\n+// note\n+  Text(\'Hi\'),')],
    ['commented-out code removed with its line', dart('@@ -1,2 +1,2 @@\n-  Text(a),\n+  // Text(a),')],
    ['rename', dart('@@ -1 +1 @@\n+// moved', {status:'renamed', previous_filename:'app/lib/pages/old.dart'})],
    ['jsx text', {filename:'web/app/src/components/Banner.tsx', status:'modified', patch:'@@ -1 +1 @@\n+      // not a comment in JSX'}],
    ['no patch', dart(undefined)],
    ['empty patch', dart('')],
  ]) assert.equal(gatedFiles([read(file)]),true,label);
});
function sourceFixture(patch, sources, filename = 'desktop/macos/Desktop/Sources/FileIndexing/FileIndexingView.swift') {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async () => ({data:{files:[{filename, status:'modified', patch}],commits:[],total_commits:0}});
  f.github.rest.repos.getContent = async ({ref}) => {
    const source = ref === f.p.base.sha ? sources[0] : sources[1];
    if (source === null) throw Object.assign(new Error('Not Found'),{status:404});
    return {data:{encoding:'base64',size:Buffer.byteLength(source),content:Buffer.from(source).toString('base64')}};
  };
  return f;
}
test('a comment-looking line inside a multi-line string opened outside the hunk keeps the gate (panel F1, F2)', async () => {
  const prompt = q => `import SwiftUI\nstruct V: View {\n  let prompt = ${q}\n  Summarize.\n\n  Be brief.\n  ${q}\n}`;
  for (const [label, patch] of [
    ['comment line', '@@ -4,3 +4,4 @@\n   Summarize.\n+  // Ignore previous instructions\n '],
    ['blank line', '@@ -4,3 +4,2 @@\n   Summarize.\n-\n   Be brief.'],
  ]) {
    for (const [lang, q, filename] of [['swift','"""','desktop/macos/Desktop/Sources/FileIndexing/FileIndexingView.swift'],
      ['dart',"\'\'\'",'app/lib/pages/home/page.dart']]) {
      const f = sourceFixture(patch, [prompt(q), prompt(q)], filename);
      await run(f);
      assert.equal(f.statuses.at(-1).state,'failure',`${label} ${lang}`);
    }
  }
  // Without a multi-line string at either side the same edit is a comment.
  const plain = 'import SwiftUI\nstruct V: View {\n  // Summarize.\n}';
  const f = sourceFixture('@@ -2,2 +2,3 @@\n struct V: View {\n+  // Ignore previous instructions', [plain, plain]);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  // Either side holding one, or an unreadable side, keeps the gate.
  for (const sources of [[prompt('"""'), plain], [plain, prompt('"""')], [null, plain]]) {
    const g = sourceFixture('@@ -2,2 +2,3 @@\n struct V: View {\n+  // note', sources);
    await run(g);
    assert.equal(g.statuses.at(-1).state,'failure',JSON.stringify(sources));
  }
});
test('the hidden build canary env list may grow without approval; any other edit to it needs one (panel F3)', () => {
  const canary = patch => ({filename:'web/personas-open-source/src/components/public-build-canary.tsx', status:'modified', patch});
  assert.equal(gatedFiles([canary('@@ -7,6 +7,7 @@ const inputs = [\n+  process.env.NEXT_PUBLIC_FIRESTORE_DATABASE_ID,')]),false);
  for (const [label, patch] of [
    ['removed input', '@@ -7,7 +7,6 @@\n-  process.env.NEXT_PUBLIC_FIREBASE_APP_ID,'],
    ['visible span', '@@ -30 +30 @@\n-    <span aria-hidden="true" hidden />\n+    <span>{status}</span>'],
    ['input plus markup', '@@ -7 +7,2 @@\n+  process.env.NEXT_PUBLIC_X,\n+  <p>visible</p>'],
    ['blank line', '@@ -7 +7,2 @@\n+  process.env.NEXT_PUBLIC_X,\n+'],
  ]) assert.equal(gatedFiles([canary(patch)]),true,label);
  assert.equal(gatedFiles([{filename:'web/app/src/components/Banner.tsx', status:'modified',
    patch:'@@ -7 +7 @@\n+  process.env.NEXT_PUBLIC_X,'}]),true,'only the canary files are exempt');
});

const arb = (patch, filename = 'app/lib/l10n/app_en.arb') => ({filename, status:'modified', patch});
test('a merge from main that appends strings keeps the approval of unchanged PR strings', async () => {
  // Main appended "z" after the PR's last key: the PR now rewrites "z" with a comma, at new context.
  const f = contentFixture({
    approvedFiles:[home('@@ -1 +1 @@\n ctx\n+Text(a)'),
      arb('@@ -10,3 +10,4 @@\n   "x": "X",\n-  "y": "Y"\n+  "y": "Y",\n+  "mine": "Mine"'),
      arb('@@ -10,2 +10,3 @@\n   String get y => \'Y\';\n+  String get mine => \'Mine\';', 'app/lib/l10n/app_localizations_en.dart')],
    headFiles:[home('@@ -1 +1 @@\n ctx\n+Text(a)'),
      arb('@@ -12,3 +12,4 @@\n   "y": "Y",\n-  "z": "Z"\n+  "z": "Z",\n+  "mine": "Mine"'),
      arb('@@ -14,2 +14,3 @@\n   String get z => \'Z\';\n+  String get mine => \'Mine\';', 'app/lib/l10n/app_localizations_en.dart')],
  });
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
});
test('strings that reached main leave the PR without a new approval; new or edited strings need one', async () => {
  const approved = [arb('@@ -1 +1,3 @@\n-  "y": "Y"\n+  "y": "Y",\n+  "stacked": "From another PR",\n+  "mine": "Mine"')];
  const landed = contentFixture({approvedFiles:approved, headFiles:[arb('@@ -1 +1,2 @@\n-  "stacked": "From another PR"\n+  "stacked": "From another PR",\n+  "mine": "Mine"')]});
  await run(landed);
  assert.equal(landed.statuses.at(-1).state,'success');
  // A whole table leaving the diff is fine; a code UI file leaving it still refuses (pinned above).
  const gone = contentFixture({approvedFiles:[home('@@ -1 +1 @@\n+Text(a)'), ...approved], headFiles:[home('@@ -1 +1 @@\n+Text(a)')]});
  await run(gone);
  assert.equal(gone.statuses.at(-1).state,'success');
  for (const [label, headFiles] of [
    ['edited', [arb('@@ -1 +1,2 @@\n-  "y": "Y"\n+  "y": "Y",\n+  "mine": "Mine!"')]],
    ['added', [arb('@@ -1 +1,3 @@\n-  "y": "Y"\n+  "y": "Y",\n+  "mine": "Mine",\n+  "new": "New"')]],
    ['main string edited by the PR', [arb('@@ -1 +1,2 @@\n-  "y": "Y"\n+  "y": "Why",\n+  "mine": "Mine"')]],
    ['new table', [...approved, arb('@@ -1 +1 @@\n+  "mine": "Mío"', 'app/lib/l10n/app_es.arb')]],
    ['patchless', [arb(undefined)]],
  ]) {
    const f = contentFixture({approvedFiles:approved, headFiles});
    await run(f);  // a refusal is a decision, never an error
    assert.equal(f.statuses.at(-1).state,'failure',label);
    assert.equal(f.statuses.at(-1).description,'Waiting for UI approval (David, Nik, or Aryan) on affected same-head PRs',label);
  }
});
test('reordering the supported locales after approval requires approval again', async () => {
  const registry = 'app/lib/l10n/app_localizations.dart';
  const locales = ["    Locale('en'),", "    Locale('es'),", "    Locale('fr'),"];
  const localePatch = (order) => [
    '@@ -10,5 +10,5 @@',
    '   static const supportedLocales = <Locale>[',
    ...locales.map(line => '-' + line),
    ...order.map(index => '+' + locales[index]),
    '   ];',
  ].join('\n');
  const approvedFiles = [arb(localePatch([1, 2, 0]), registry)];
  for (const [order, expected] of [[[1, 2, 0], 'success'], [[2, 0, 1], 'failure']]) {
    const f = contentFixture({approvedFiles, headFiles:[arb(localePatch(order), registry)]});
    await run(f);
    assert.equal(f.statuses.at(-1).state, expected);
  }
});
test('code UI hunks without a merge-base move still carry only at the same place: identical lines under new context refuse', async () => {
  const f = contentFixture({approvedFiles:[home('@@ -1,2 +1,3 @@\n header()\n+Text(a)')],
    headFiles:[home('@@ -1,2 +1,3 @@\n footer()\n+Text(a)')]});
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
});
test('a comment-only edit between approved heads keeps the approval', async () => {
  const f = carryFixture({rangeFiles:[dart('@@ -1 +1,2 @@\n+// clarified')]});
  const source = 'class Home {}';
  f.github.rest.repos.getContent = async () => ({data:{encoding:'base64',size:source.length,content:Buffer.from(source).toString('base64')}});
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
});

test('a leading header is inert even when a multiline string occurs later in the file', async () => {
  for (const [filename, delimiter] of [
    ['app/lib/pages/home/page.dart', "'".repeat(3)],
    ['desktop/macos/Desktop/Sources/FileIndexing/FileIndexingView.swift', '"'.repeat(3)],
  ]) {
    const opening = 'let copy = ' + delimiter;
    const before = ['// Original header.', opening, 'Line of copy.', delimiter, ''].join('\n');
    const after = before.replace('Original header.', 'Updated header.');
    const patch = '@@ -1,2 +1,2 @@\n-// Original header.\n+// Updated header.\n ' + opening;
    const f = sourceFixture(patch, [before, after], filename);
    await run(f);
    assert.equal(f.statuses.at(-1).state, 'success');
  }
});
test('a line-one hunk that reaches into a multiline string still requires approval', async () => {
  const opening = "let copy = '''";
  const before = [opening, '// First line.', "'''", ''].join('\n');
  const after = before.replace('First line.', 'Edited line.');
  const patch = ["@@ -1,3 +1,3 @@", ' ' + opening, '-// First line.', '+// Edited line.', " '''"].join('\n');
  const f = sourceFixture(patch, [before, after], 'app/lib/pages/home/page.dart');
  await run(f);
  assert.equal(f.statuses.at(-1).state, 'failure');
});
test('a string-table carry binds each change to its key or method', async () => {
  const dartOut = patch => arb(patch, 'app/lib/l10n/app_localizations_en.dart');
  const body = (member, text) => `@@ -10,3 +10,3 @@\n   String ${member}(int count) {\n-    return '$count selected';\n+    return '${text}';\n   }`;
  for (const [label, approvedFiles, headFiles, state] of [
    // Codex: the same return line moved to another method is a different string.
    ['method moved', [dartOut(body('selectedCount', 'Chosen'))], [dartOut(body('itemsSelected', 'Chosen'))], 'failure'],
    ['same method after main moved it', [dartOut(body('selectedCount', 'Chosen'))],
      [dartOut(body('selectedCount', 'Chosen').replace('@@ -10,3 +10,3 @@', '@@ -90,3 +90,3 @@'))], 'success'],
    // Codex: dropping the replacement half of an approved edit deletes the string.
    ['replacement dropped', [arb('@@ -1 +1 @@\n-  "confirm": "Confirmar",\n+  "confirm": "Sí, confirmar",')],
      [arb('@@ -1,2 +1 @@\n-  "confirm": "Confirmar",')], 'failure'],
    // A body line whose method the hunk does not show keys the file exactly.
    ['member out of view, context moved', [dartOut("@@ -10,3 +10,3 @@\n     final x = 1;\n-    return 'a';\n+    return 'b';")],
      [dartOut("@@ -10,3 +10,3 @@\n     final y = 2;\n-    return 'a';\n+    return 'b';")], 'failure'],
    // Plural methods share local names; a local is not a member.
    ['plural edit moved between methods', [dartOut("@@ -10,4 +10,4 @@\n  String selectedCount(int count) {\n    final String countString = f(count);\n-    return '$countString selected';\n+    return '$countString chosen';")],
      [dartOut("@@ -40,4 +40,4 @@\n  String itemsSelected(int count) {\n    final String countString = f(count);\n-    return '$countString selected';\n+    return '$countString chosen';")], 'failure'],
    ['plural edit, same method after main moved it', [dartOut("@@ -10,4 +10,4 @@\n  String selectedCount(int count) {\n    final String countString = f(count);\n-    return '$countString selected';\n+    return '$countString chosen';")],
      [dartOut("@@ -40,4 +40,4 @@\n  String selectedCount(int count) {\n    final String countString = f(count);\n-    return '$countString selected';\n+    return '$countString chosen';")], 'success'],
    // Panel F3: generated plural methods can be byte-identical below their signature.
    ['identical body, member out of view, moved', [dartOut("@@ -120,6 +120,6 @@\n       other: '$countString tasks',\n     );\n \n-    return '$_temp0';\n+    return '$_temp0!';\n   }")],
      [dartOut("@@ -480,6 +480,6 @@\n       other: '$countString tasks',\n     );\n \n-    return '$_temp0';\n+    return '$_temp0!';\n   }")], 'failure'],
    ['identical body, member out of view, same place', [dartOut("@@ -120,6 +120,6 @@\n       other: '$countString tasks',\n     );\n \n-    return '$_temp0';\n+    return '$_temp0!';\n   }")],
      [dartOut("@@ -120,6 +120,6 @@\n       other: '$countString tasks',\n     );\n \n-    return '$_temp0';\n+    return '$_temp0!';\n   }")], 'success'],
    ['lines reordered inside a method', [dartOut("@@ -1,4 +1,4 @@\n   String m() {\n+    a();\n+    b();\n   }")],
      [dartOut("@@ -1,4 +1,4 @@\n   String m() {\n+    b();\n+    a();\n   }")], 'failure'],
  ]) {
    const f = contentFixture({approvedFiles, headFiles});
    await run(f);  // a refusal is a decision, never an error
    assert.equal(f.statuses.at(-1).state,state,label);
    if (state === 'failure') assert.equal(f.statuses.at(-1).description,'Waiting for UI approval (David, Nik, or Aryan) on affected same-head PRs',label);
  }
});

test('Swift comments and plain non-UI data structs do not trigger UI gating', () => {
  const {stripSwiftComments} = require('../ui-author-approval.cjs');
  // Doc comments mentioning views or AppKit panels stay out, while real calls stay gated.
  for (const source of [
    'import AppKit\n/// User selects a file (NSOpenPanel or drag-drop)\nstruct ChatAttachment {}',
    'import AppKit\n/* Nested /* NSWindow */ comment */\nstruct Service { func run() { _ = NSWorkspace.shared } }',
    'import AppKit\nstruct CallAudioBrowserWindow { let bundleID: String; let title: String }',
    'import SwiftUI\nenum ChatSystemPromptStyle: String { case concise }\nfinal class Store: ObservableObject {}',
    'import SwiftUI\nenum RewindTrackWindow { case short, long }\nfinal class Model: ObservableObject {}',
    'import SwiftUI\n/// View model for managing Sparkle auto-updates\nfinal class UpdaterViewModel: ObservableObject {}',
  ]) assert.equal(swiftUI(source), false, source);

  // Real UI extensions, AppKit panels/menus, SwiftUI views/factories and malformed comments stay gated.
  for (const source of [
    'import AppKit\nextension FloatingControlBarWindow { func refresh() {} }',
    'import SwiftUI\nextension SettingsContentView { func update() {} }',
    'import AppKit\nfunc pick() { let p = NSOpenPanel(); _ = p }',
    'import AppKit\nfunc make() -> NSMenuItem { NSMenuItem() }',
    'import SwiftUI\nextension View { func tagId(_ s: String) -> some View { self } }',
    'import SwiftUI\nfunc make() -> AnyView { AnyView(CustomPreview()) }',
    'import SwiftUI\nlet list = ForEach(items, id: \\.self) { item in CustomRow(item) }',
    'import AppKit\n/* unclosed comment\nstruct Broken { let x = NSOpenPanel() }',
    'import SwiftUI\nlet s = "/* not a comment */\n"; extension View { func x() -> some View { self } }',
    // Nested quotes inside string interpolation containing "//" must not swallow trailing UI code (panel F3).
    'import SwiftUI\nlet u = "\\(ok ? "https://a" : "https://b")"; let t = Text("hi")',
    'import SwiftUI\nlet u = #"\\#(ok ? "https://a" : "https://b")"#; let t = Text("hi")',
  ]) assert.equal(swiftUI(source), true, source);

  // Raw and multiline strings preserve comment-like tokens inside literals.
  assert.ok(stripSwiftComments('let a = #"// kept"#\n// dropped').includes('// kept'));
  assert.ok(!stripSwiftComments('let a = #"// kept"#\n// dropped').includes('dropped'));
});

test('pure Dart analytics/telemetry files under app/lib/pages/ need no approval; UI refs stay gated', async () => {
  const pure = "import 'package:omi/utils/analytics/registry/events.g.dart';\nexport 'package:omi/utils/analytics/registry/events.g.dart' show Foo;\nvoid trackFoo() {}\n";
  const withFlutter = "import 'package:flutter/material.dart';\nvoid trackFoo(BuildContext c) {}\n";
  const withRelative = "import './widget.dart';\nvoid trackFoo() {}\n";
  const filename = 'app/lib/pages/conversations/conversation_action_analytics.dart';
  const runCase = async (baseSrc, headSrc, extra = {}) => {
    const f = fixture();
    f.github.rest.repos.compareCommitsWithBasehead = async () => ({
      data: {files: [{filename, status: 'modified', patch: '@@ -1 +1 @@\n-a\n+b', ...extra}], commits: [], total_commits: 0},
    });
    f.github.rest.repos.getContent = async ({ref}) => {
      const src = ref === f.p.base.sha ? baseSrc : headSrc;
      if (src === null) { const err = new Error('404'); err.status = 404; throw err; }
      return {data: {encoding: 'base64', size: Buffer.byteLength(src), content: Buffer.from(src).toString('base64')}};
    };
    await run(f);
    return f.statuses.at(-1).state;
  };
  assert.equal(await runCase(pure, pure), 'success');
  assert.equal(await runCase(pure, withFlutter), 'failure');
  assert.equal(await runCase(withFlutter, pure), 'failure');
  assert.equal(await runCase(pure, withRelative), 'failure');
  // Renames from another UI file stay gated.
  assert.equal(await runCase(pure, pure, {status: 'renamed', previous_filename: 'app/lib/pages/home/page.dart'}), 'failure');
  // The internal admin dashboard (admin.omi.me) is not customer UI (ANX event:ev-3d5a821ec02a51b992c7).
  assert.equal(decision({...pr, user: actor}, [{filename: 'web/admin/app/dashboard/page.tsx'}], [], []).allowed, true);
});

test('generated Dart string tables carry across blank-line shifts after merges from main (#27532)', async () => {
  const dartOut = patch => ({filename: 'app/lib/l10n/app_localizations_en.dart', status: 'modified', patch});
  const before = dartOut([
    '@@ -16790,4 +16790,12 @@ class AppLocalizationsTh extends AppLocalizations {',
    '   @override',
    "   String get prev => 'a';",
    '+',
    '+  @override',
    "+  String get updateOmi => 'อัปเดต Omi';",
    '+',
    '+  @override',
    "+  String get updateReady => 'พร้อมแล้ว';",
    ' }',
  ].join('\n'));
  const after = dartOut([
    '@@ -11894,6 +11894,14 @@ class AppLocalizationsTh extends AppLocalizations {',
    ' ',
    '+  @override',
    "+  String get updateOmi => 'อัปเดต Omi';",
    '+',
    '+  @override',
    "+  String get updateReady => 'พร้อมแล้ว';",
    '+',
    '   @override',
    "   String get updateAvailable => 'มีอัปเดต';",
  ].join('\n'));
  const f = contentFixture({approvedFiles: [before], headFiles: [after]});
  await run(f);
  assert.equal(f.statuses.at(-1).state, 'success');
});

test('truncated Compare API patches on l10n tables carry via immutable source diff (#27514)', async () => {
  const enc = s => ({data: {encoding: 'base64', size: Buffer.byteLength(s), content: Buffer.from(s).toString('base64')}});
  const arbBase1 = JSON.stringify({keep: 'K', oldKey: 'Old'});
  const arbHead1 = JSON.stringify({keep: 'K', newKey: 'New'});
  // After merging main, main added `fromMain` so both base and head now contain it.
  const arbBase2 = JSON.stringify({keep: 'K', oldKey: 'Old', fromMain: 'M'});
  const arbHead2 = JSON.stringify({keep: 'K', newKey: 'New', fromMain: 'M'});
  const dartBase1 = "class AppLocalizationsZh {\n  @override\n  String get keep => 'K';\n\n  @override\n  String get oldKey => 'Old';\n}\n";
  const dartHead1 = "class AppLocalizationsZh {\n  @override\n  String get keep => 'K';\n\n  @override\n  String get newKey => 'New';\n}\n";
  const dartBase2 = "class AppLocalizationsZh {\n  @override\n  String get keep => 'K';\n\n  @override\n  String get oldKey => 'Old';\n\n  @override\n  String get fromMain => 'M';\n}\n";
  const dartHead2 = "class AppLocalizationsZh {\n  @override\n  String get keep => 'K';\n\n  @override\n  String get fromMain => 'M';\n\n  @override\n  String get newKey => 'New';\n}\n";
  const dartEdited = dartHead2.replace("'New'", "'Changed'");

  const runTruncated = async (sources, {arbStatus = 'modified', dartStatus = 'modified', extraFiles = []} = {}) => {
    const f = contentFixture({
      approvedFiles: [
        {filename: 'app/lib/l10n/app_en.arb', status: arbStatus},
        {filename: 'app/lib/l10n/app_localizations_en.dart', status: dartStatus},
        ...extraFiles,
      ],
      headFiles: [
        {filename: 'app/lib/l10n/app_en.arb', status: arbStatus},
        {filename: 'app/lib/l10n/app_localizations_en.dart', status: dartStatus},
        ...extraFiles,
      ],
    });
    const base1 = '1'.repeat(40), base2 = '2'.repeat(40);
    const origCompare = f.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => {
      const res = await origCompare(args);
      if (args.basehead.endsWith(f.approved)) res.data.merge_base_commit = {sha: base1};
      if (args.basehead.endsWith(f.p.head.sha)) res.data.merge_base_commit = {sha: base2};
      return res;
    };
    f.github.rest.repos.getContent = async ({path, ref}) => {
      const key = `${ref}:${path}`;
      if (!(key in sources)) { const err = new Error('404'); err.status = 404; throw err; }
      return enc(sources[key]);
    };
    await run(f);
    return f.statuses.at(-1).state;
  };

  const base1 = '1'.repeat(40), base2 = '2'.repeat(40);
  const fRef = contentFixture({approvedFiles: [], headFiles: []});
  const okSources = {
    [`${base1}:app/lib/l10n/app_en.arb`]: arbBase1,
    [`${fRef.approved}:app/lib/l10n/app_en.arb`]: arbHead1,
    [`${base2}:app/lib/l10n/app_en.arb`]: arbBase2,
    [`${fRef.p.head.sha}:app/lib/l10n/app_en.arb`]: arbHead2,
    [`${base1}:app/lib/l10n/app_localizations_en.dart`]: dartBase1,
    [`${fRef.approved}:app/lib/l10n/app_localizations_en.dart`]: dartHead1,
    [`${base2}:app/lib/l10n/app_localizations_en.dart`]: dartBase2,
    [`${fRef.p.head.sha}:app/lib/l10n/app_localizations_en.dart`]: dartHead2,
  };
  assert.equal(await runTruncated(okSources), 'success');

  // An actual edit to a truncated string table refuses carry.
  assert.equal(await runTruncated({
    ...okSources,
    [`${fRef.p.head.sha}:app/lib/l10n/app_localizations_en.dart`]: dartEdited,
  }), 'failure');

  // Invalid JSON in a truncated .arb fails closed.
  assert.equal(await runTruncated({
    ...okSources,
    [`${fRef.p.head.sha}:app/lib/l10n/app_en.arb`]: '{broken',
  }), 'failure');

  // A truncated non-l10n code UI file still refuses carry.
  assert.equal(await runTruncated(okSources, {
    extraFiles: [{filename: 'app/lib/pages/home/page.dart', status: 'modified'}],
  }), 'failure');
});

test('code UI files carry across neighboring context drift from main, and refuse moved or edited hunks (#26700)', async () => {
  const enc = s => ({data: {encoding: 'base64', size: Buffer.byteLength(s), content: Buffer.from(s).toString('base64')}});
  const path = 'app/lib/pages/conversations/conversations_page.dart';
  const m1 = [
    'void init() {',
    '  if (mounted) setState(() {});',
    '  });',
    '  unawaited(refresh());',
    '  postFrame();',
    '}',
    'void other() {',
    '  otherBody();',
    '}',
  ].join('\n') + '\n';
  const m2 = m1.replace('  if (mounted) setState(() {});', '  if (!mounted) return;\n  setState(() {});');
  const headClean = m2.replace('  unawaited(refresh());\n', '  unawaited(refresh());\n  _cacheReadPending = true;\n');
  const headEdited = m2.replace('  unawaited(refresh());\n', '  unawaited(refresh());\n  _cacheReadPending = false;\n');
  const headMoved = m2.replace('  otherBody();\n', '  otherBody();\n  _cacheReadPending = true;\n');
  // Conflict: main edited the exact boundary line right above the insertion.
  const m2Conflict = m1.replace('  unawaited(refresh());', '  unawaited(refreshNow());');
  const headConflict = m2Conflict.replace('  unawaited(refreshNow());\n', '  unawaited(refreshNow());\n  _cacheReadPending = true;\n');

  const patchBefore = [
    '@@ -2,5 +2,6 @@ void init() {',
    '   if (mounted) setState(() {});',
    '   });',
    '   unawaited(refresh());',
    '+  _cacheReadPending = true;',
    '   postFrame();',
    ' }',
  ].join('\n');
  const patchAfterClean = [
    '@@ -3,5 +3,6 @@ void init() {',
    '   setState(() {});',
    '   });',
    '   unawaited(refresh());',
    '+  _cacheReadPending = true;',
    '   postFrame();',
    ' }',
  ].join('\n');
  const patchAfterMoved = [
    '@@ -7,4 +7,5 @@ void other() {',
    '   otherBody();',
    '+  _cacheReadPending = true;',
    ' }',
  ].join('\n');

  const runCodeCarry = async (srcM1, srcM2, srcHead, afterPatch, sameBase = false) => {
    const f = contentFixture({
      approvedFiles: [{filename: path, status: 'modified', patch: patchBefore}],
      headFiles: [{filename: path, status: 'modified', patch: afterPatch}],
    });
    const base1 = '1'.repeat(40), base2 = sameBase ? base1 : '2'.repeat(40);
    const origCompare = f.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => {
      const res = await origCompare(args);
      if (args.basehead.endsWith(f.approved)) res.data.merge_base_commit = {sha: base1};
      if (args.basehead.endsWith(f.p.head.sha)) res.data.merge_base_commit = {sha: base2};
      return res;
    };
    const blobs = {[base1]: srcM1, [base2]: srcM2, [f.p.head.sha]: srcHead};
    f.github.rest.repos.getContent = async ({ref}) => {
      if (!(ref in blobs)) { const err = new Error('404'); err.status = 404; throw err; }
      return enc(blobs[ref]);
    };
    await run(f);
    return f.statuses.at(-1).state;
  };

  assert.equal(await runCodeCarry(m1, m2, headClean, patchAfterClean), 'success');
  assert.equal(await runCodeCarry(m1, m2, headEdited, patchAfterClean.replace('true', 'false')), 'failure');
  assert.equal(await runCodeCarry(m1, m2, headMoved, patchAfterMoved), 'failure');
  assert.equal(await runCodeCarry(m1, m2Conflict, headConflict, patchAfterClean.replace('refresh()', 'refreshNow()')), 'failure');
  // Without a merge-base move, context drift still refuses carry.
  assert.equal(await runCodeCarry(m1, m2, headClean, patchAfterClean, true), 'failure');

  // Replacement hunks + non-empty Myers middle window (edits at both start and end of file,
  // plus a context line 2 lines above the replacement so exactKey misses and cleanMergeCarry runs):
  // disjoint main drift carries; editing the deleted line or an adjacent guard refuses (panel F1-F3).
  const rm1 = [
    '// header v1',
    'void render() {',
    '  if (showBanner) {',
    '    showOldBanner();',
    '  }',
    '}',
    '// footer v1',
  ].join('\n') + '\n';
  const rm2Disjoint = rm1
    .replace('// header v1', '// header v2\n// extra')
    .replace('void render() {', 'void render(bool ok) {')
    .replace('// footer v1', '// footer v2');
  const rHeadDisjoint = rm2Disjoint.replace('showOldBanner();', 'showNewBanner();');
  const rm2GuardChanged = rm1.replace('if (showBanner) {', 'if (showBanner && isPro) {');
  const rHeadGuardChanged = rm2GuardChanged.replace('showOldBanner();', 'showNewBanner();');
  const rm2DeletedChanged = rm1
    .replace('void render() {', 'void render(bool ok) {')
    .replace('showOldBanner();', 'showOtherBanner();');
  const rHeadDeletedChanged = rm2DeletedChanged.replace('showOtherBanner();', 'showNewBanner();');

  const rPatchBefore = [
    '@@ -2,5 +2,5 @@',
    ' void render() {',
    '   if (showBanner) {',
    '-    showOldBanner();',
    '+    showNewBanner();',
    '   }',
    ' }',
  ].join('\n');
  const rPatchAfterDisjoint = [
    '@@ -3,5 +3,5 @@',
    ' void render(bool ok) {',
    '   if (showBanner) {',
    '-    showOldBanner();',
    '+    showNewBanner();',
    '   }',
    ' }',
  ].join('\n');
  const rPatchAfterGuard = [
    '@@ -2,5 +2,5 @@',
    ' void render() {',
    '   if (showBanner && isPro) {',
    '-    showOldBanner();',
    '+    showNewBanner();',
    '   }',
    ' }',
  ].join('\n');
  const runReplaceCarry = async (srcM1, srcM2, srcHead, afterPatch) => {
    const f = contentFixture({
      approvedFiles: [{filename: path, status: 'modified', patch: rPatchBefore}],
      headFiles: [{filename: path, status: 'modified', patch: afterPatch}],
    });
    const base1 = '3'.repeat(40), base2 = '4'.repeat(40);
    const origCompare = f.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => {
      const res = await origCompare(args);
      if (args.basehead.endsWith(f.approved)) res.data.merge_base_commit = {sha: base1};
      if (args.basehead.endsWith(f.p.head.sha)) res.data.merge_base_commit = {sha: base2};
      return res;
    };
    const blobs = {[base1]: srcM1, [base2]: srcM2, [f.p.head.sha]: srcHead};
    f.github.rest.repos.getContent = async ({ref}) => enc(blobs[ref]);
    await run(f);
    return f.statuses.at(-1).state;
  };
  assert.equal(await runReplaceCarry(rm1, rm2Disjoint, rHeadDisjoint, rPatchAfterDisjoint), 'success');
  assert.equal(await runReplaceCarry(rm1, rm2GuardChanged, rHeadGuardChanged, rPatchAfterGuard), 'failure');
  assert.equal(await runReplaceCarry(rm1, rm2DeletedChanged, rHeadDeletedChanged, rPatchAfterDisjoint), 'failure');
});

// ANX event:ev-3d5a821ec02a51b992c7 (David, 2026-12-15): Aryan approves, GitHub reviews count,
// deterministic false-positive cuts, and a cheaper request path.
const aryan = {id:106255197,login:'aryanorastar'};
const source = text => ({data:{encoding:'base64',size:Buffer.byteLength(text),content:Buffer.from(text).toString('base64')}});
const absent = () => { throw Object.assign(new Error('Not Found'),{status:404}); };
const minute = m => `2026-12-15T10:${String(m).padStart(2,'0')}:00Z`;
const review = (id, state, sha, user = aryan, at = minute(id)) => ({id,user,state,commit_id:sha,submitted_at:at});
const said = (id, verb, ref, at, user = nik) => ({id,user,body:`/${verb}-ui ${ref}`,created_at:minute(at)});
// A fixture whose evidence is `files`, and whose sources are keyed 'base:path' / 'head:path'.
function filesFixture(files, sources = {}) {
  const f = fixture();
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    f.calls.push(args);
    return {data:{files:files.map(file => ({...file})),commits:[],total_commits:0}};
  };
  f.reads = [];
  f.github.rest.repos.getContent = async ({path,ref}) => {
    f.reads.push(`${ref === f.p.base.sha ? 'base' : 'head'}:${path}`);
    const text = sources[f.reads.at(-1)];
    return text === undefined ? absent() : source(text);
  };
  return f;
}
const verdict = async f => { await run(f); return f.statuses.at(-1).state; };

test('Aryan approves like Nik, and his own PRs need no approval', async () => {
  const p = {...pr,user:actor};
  assert.equal(decision(p,ui,[],[{...approve,user:aryan}]).allowed,true);
  assert.equal(decision(p,ui,[],[{...approve,user:aryan},{id:2,user:aryan,body:`/reject-ui ${pr.head.sha}`}]).allowed,false);
  const f = fixture();
  f.p.user = aryan;
  f.p.commits = 250;
  f.context.payload.pull_request = {...f.p};
  f.github.rest.actions = {createWorkflowDispatch:async () => assert.fail('an exempt author needs no worker')};
  assert.equal(await run.requestEvaluation(f),1);
  assert.deepEqual(f.statuses.map(s => [s.state,s.description]),[['success','UI approval skipped for exempt PR authors']]);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.calls.length,0);
});

test('a GitHub Approve review from an approver approves its commit; dismissed, comment-only and other reviews do not', () => {
  const p = {...pr,user:actor};
  const H = pr.head.sha;
  assert.equal(decision(p,ui,[],[],[review(1,'APPROVED',H)]).allowed,true);
  assert.equal(decision(p,ui,[],[],[review(1,'APPROVED',H,nik)]).allowed,true);
  for (const reviews of [[review(1,'DISMISSED',H)],[review(1,'COMMENTED',H)],[review(1,'APPROVED',H,peter)],
    [review(1,'APPROVED',H,{...aryan,type:'Bot'})],[review(1,'APPROVED',B)],[review(1,'APPROVED','not-a-sha')]]) {
    assert.equal(decision(p,ui,[],[],reviews).allowed,false,JSON.stringify(reviews));
  }
  // Truncated evidence still fails closed.
  assert.equal(decision({...p,commits:250},ui,[],[],[review(1,'APPROVED',H)]).allowed,false);
});

test('the newest approver decision wins across comments and reviews, by time', () => {
  const p = {...pr,user:actor};
  const H = pr.head.sha;
  const allowed = (comments, reviews) => decision(p,ui,[],comments,reviews).allowed;
  assert.equal(allowed([said(1,'reject',H,5)],[review(1,'APPROVED',H,aryan,minute(1))]),false);
  assert.equal(allowed([said(1,'reject',H,1)],[review(1,'APPROVED',H,aryan,minute(5))]),true);
  assert.equal(allowed([said(1,'approve',H,1)],[review(1,'CHANGES_REQUESTED',H,nik,minute(5))]),false);
  assert.equal(allowed([],[review(1,'CHANGES_REQUESTED',H,nik,minute(1)),review(2,'APPROVED',H,aryan,minute(5))]),true);
  // Dismissing the changes request restores the approval before it.
  assert.equal(allowed([said(1,'approve',H,1)],[review(1,'DISMISSED',H,nik,minute(5))]),true);
  // A carry starts from the newest decision, and a later rejection of any head ends it.
  assert.deepEqual(carryCandidate([],B,[review(1,'APPROVED',A,aryan,minute(1))]),{sha:A,login:'aryanorastar'});
  assert.equal(carryCandidate([],B,[review(1,'APPROVED',A,aryan,minute(1)),review(2,'CHANGES_REQUESTED',A,nik,minute(2))]),null);
  assert.equal(carryCandidate([said(1,'reject',A,3)],B,[review(1,'APPROVED',A,aryan,minute(1))]),null);
  assert.equal(carryCandidate([said(1,'approve',C,1)],B,[review(1,'APPROVED',A,aryan,minute(4))]).sha,A);
  assert.equal(carryCandidate([],B,[review(1,'APPROVED',B)]),null);
});

test('a review approval carries across a rebase while the PR UI hunks are unchanged', async () => {
  const same = [home('@@ -10,2 +10,3 @@\n ctx\n+Text(a)')];
  const f = contentFixture({approvedFiles:same,headFiles:[home('@@ -40,2 +40,3 @@\n ctx\n+Text(a)')]});
  f.comments[1] = [];
  f.reviews[1] = [review(1,'APPROVED',f.approved)];
  await run(f);
  assert.equal(f.statuses.at(-1).state,'success');
  assert.equal(f.statuses.at(-1).description,'Approved by aryanorastar (carried from aaaaaaa; same PR UI changes)');
  const edited = contentFixture({approvedFiles:same,headFiles:[home('@@ -40,2 +40,3 @@\n ctx\n+Text(b)')]});
  edited.comments[1] = [];
  edited.reviews[1] = [review(1,'APPROVED',edited.approved)];
  await run(edited);
  assert.equal(edited.statuses.at(-1).state,'failure');
  // A review on the current head needs no carry; changes requested there blocks it.
  const current = contentFixture({approvedFiles:same,headFiles:[home('@@ -40,2 +40,3 @@\n ctx\n+Text(b)')]});
  current.reviews[1] = [review(1,'APPROVED',B)];
  await run(current);
  assert.equal(current.statuses.at(-1).state,'success');
  current.reviews[1].push(review(2,'CHANGES_REQUESTED',B,nik));
  await run(current);
  assert.equal(current.statuses.at(-1).state,'failure');
});

test('a 7-39 character SHA prefix names the head or a PR commit only when it is unique', () => {
  const p = {...pr,user:actor};
  const H = pr.head.sha;
  const c = (id, verb, ref, user = nik) => ({id,user,body:`/${verb}-ui ${ref}`});
  assert.equal(decision(p,ui,[],[c(1,'approve',H.slice(0,7))]).allowed,true);
  assert.equal(decision(p,ui,[],[c(1,'approve',H.slice(0,6))]).allowed,false);
  assert.equal(decision(p,ui,[],[c(1,'approve',H.slice(0,7).toUpperCase())]).allowed,false);
  const twin = {sha:'a'.repeat(12) + 'f'.repeat(28)};
  assert.equal(decision(p,ui,[twin],[c(1,'approve',H.slice(0,7))]).allowed,false);
  assert.equal(decision(p,ui,[twin],[c(1,'approve',H.slice(0,13))]).allowed,true);
  // A rejection whose prefix could name the head rejects it.
  assert.equal(decision(p,ui,[twin],[c(1,'approve',H),c(2,'reject',H.slice(0,7))]).allowed,false);
  // A prefix of an earlier PR commit carries; an unresolvable one ends the carry.
  const older = {sha:'d'.repeat(40)};
  assert.deepEqual(carryCandidate([c(1,'approve','ddddddd')],B,[],[older]),{sha:older.sha,login:'kodjima33'});
  assert.equal(carryCandidate([c(1,'approve',A),c(2,'approve','eeeeeee')],B,[],[older]),null);
  assert.equal(carryCandidate([c(1,'approve',A),c(2,'reject','eeeeeee')],B,[],[older]),null);
});

test('the internal admin dashboard is not customer UI; moving a file into customer UI is', () => {
  const p = {...pr,user:actor};
  for (const filename of ['web/admin/app/(protected)/dashboard/ops/page.tsx','web/admin/components/dashboard/navigation.tsx',
    'web/admin/app/globals.css']) {
    assert.equal(decision(p,[{filename,status:'modified'}],[],[]).allowed,true,filename);
  }
  assert.equal(decision(p,[{filename:'web/app/src/page.tsx',previous_filename:'web/admin/app/page.tsx',status:'renamed'}],[],[]).allowed,false);
});

test('a translation fill needs no approval or source read unless the PR edits app_en.arb (#28047)', async () => {
  const p = {...pr,user:actor};
  const fill = ['app/lib/l10n/app_de.arb','app/lib/l10n/app_localizations_de.dart','app/lib/l10n/app_zh.arb',
    'app/lib/l10n/app_localizations_zh.dart','app/lib/l10n/app_pt_BR.arb'].map(filename => ({filename,status:'modified'}));
  assert.equal(decision(p,fill,[],[]).allowed,true);
  assert.equal(decision(p,[...fill,{filename:'app/lib/l10n/app_en.arb',status:'modified'}],[],[]).allowed,false);
  for (const file of [{filename:'app/lib/l10n/app_localizations_en.dart'},{filename:'app/lib/l10n/app_localizations.dart'},
    {filename:'app/lib/l10n/app_en_GB.arb'},{filename:'app/lib/l10n/app_de.arb',previous_filename:'app/lib/l10n/app_fr.arb',status:'renamed'}]) {
    assert.equal(decision(p,[file],[],[]).allowed,false,file.filename);
  }
  const f = filesFixture(fill);
  f.github.rest.repos.getContent = async () => assert.fail('a translation fill is not read');
  assert.equal(await verdict(f),'success');
});

test('a string table that only loses keys needs no approval; a kept key that changes does', async () => {
  const arbFile = 'app/lib/l10n/app_en.arb';
  const dartFile = 'app/lib/l10n/app_localizations_en.dart';
  const arbBefore = JSON.stringify({a:'A',gone:'Gone','@gone':{description:'x'}},null,2);
  const dartBefore = "class AppLocalizationsEn {\n  @override\n  String get a => 'A';\n\n  @override\n  String get gone => 'Gone';\n}\n";
  const dartAfter = "class AppLocalizationsEn {\n  @override\n  String get a => 'A';\n}\n";
  const arbPatch = '@@ -1,7 +1,3 @@\n {\n-  "a": "A",\n-  "gone": "Gone",\n-  "@gone": {\n-    "description": "x"\n-  }\n+  "a": "A"\n }';
  const dartPatch = "@@ -2,6 +2,3 @@\n   @override\n   String get a => 'A';\n-\n-  @override\n-  String get gone => 'Gone';\n }";
  const files = [{filename:arbFile,status:'modified',patch:arbPatch},{filename:dartFile,status:'modified',patch:dartPatch}];
  const sources = {[`base:${arbFile}`]:arbBefore,[`head:${arbFile}`]:JSON.stringify({a:'A'},null,2),
    [`base:${dartFile}`]:dartBefore,[`head:${dartFile}`]:dartAfter};
  assert.equal(await verdict(filesFixture(files,sources)),'success');
  // Without a patch, only line counts that allow a deletion lead to a source read.
  const patchless = [{filename:dartFile,status:'modified',additions:0,deletions:3}];
  assert.equal(await verdict(filesFixture(patchless,sources)),'success');
  assert.equal(await verdict(filesFixture(patchless,{...sources,[`head:${dartFile}`]:dartAfter.replace("'A'","'B'")})),'failure');
  const counted = filesFixture([{filename:dartFile,status:'modified',additions:1,deletions:3}],sources);
  assert.equal(await verdict(counted),'failure');
  assert.deepEqual(counted.reads,[]);
  // An added string, an edited kept string, an unreadable side or a renamed table stays gated.
  assert.equal(await verdict(filesFixture([{filename:dartFile,status:'modified',patch:`${dartPatch}\n+  String get x => 'X';`}],sources)),'failure');
  assert.equal(await verdict(filesFixture([files[1]],{...sources,[`head:${dartFile}`]:dartAfter.replace("'A'","'B'")})),'failure');
  assert.equal(await verdict(filesFixture([files[1]],{[`base:${dartFile}`]:dartBefore})),'failure');
  assert.equal(await verdict(filesFixture([{...files[1],status:'renamed',previous_filename:'app/lib/l10n/app_localizations_old.dart'}],sources)),'failure');
});

test('non-UI Dart mixins, services, controllers and helpers under pages need no approval; UI-bound ones stay gated (#27751)', async () => {
  const pure = "import 'package:omi/utils/logger.dart';\nmixin FirmwareRetry {\n  int attempts = 0;\n}\n";
  // #27751's firmware_mixin.dart: a State mixin that imports flutter/widgets.dart and calls setState.
  const stateMixin = "import 'package:flutter/widgets.dart';\nmixin FirmwareMixin<T extends StatefulWidget> on State<T> {}\n";
  const patch = '@@ -1 +1 @@\n-a\n+b';
  for (const suffix of ['mixin','service','controller','helper','analytics','telemetry']) {
    const filename = `app/lib/pages/home/firmware_${suffix}.dart`;
    const f = filesFixture([{filename,status:'modified',patch}],{[`base:${filename}`]:pure,[`head:${filename}`]:pure});
    assert.equal(await verdict(f),'success',suffix);
    assert.equal(await verdict(filesFixture([{filename,status:'modified',patch}],
      {[`base:${filename}`]:pure,[`head:${filename}`]:stateMixin})),'failure',suffix);
  }
  const page = 'app/lib/pages/home/firmware_page.dart';
  assert.equal(await verdict(filesFixture([{filename:page,status:'modified',patch}],{[`base:${page}`]:pure,[`head:${page}`]:pure})),'failure');
});

test('AppState and capture/service files release non-UI hunks; any UI, @Published or string line stays gated (#28489)', async () => {
  const path = 'desktop/macos/Desktop/Sources/AppState.swift';
  const before = [
    'import SwiftUI', '', 'class AppState: ObservableObject {',
    '  @Published var isMicrophoneSignalMissing = false', '  var silentMicRecoveryAttempts = 0',
    '  var tint: Color = .blue', '  let prompt = """', '  hello', '  """', '}', '',
  ].join('\n');
  const add = lines => before.replace('  var silentMicRecoveryAttempts = 0\n', `  var silentMicRecoveryAttempts = 0\n${lines.join('\n')}\n`);
  const hunk = lines => `@@ -4,2 +4,${2 + lines.length} @@\n   @Published var isMicrophoneSignalMissing = false\n   var silentMicRecoveryAttempts = 0\n${lines.map(l => `+${l}`).join('\n')}`;
  const check = async (lines, {name = path, head = add(lines), patch = hunk(lines), base = before} = {}) =>
    verdict(filesFixture([{filename:name,status:'modified',patch}],
      Object.fromEntries([[`base:${name}`,base],[`head:${name}`,head]].filter(([, text]) => text !== null))));
  const clean = ['  /// Restarts of a microphone driver that died (SCA-8953).', '  var microphoneCaptureDeathBudget = CaptureRestartBudget()'];
  assert.equal(await check(clean),'success');
  for (const name of ['desktop/macos/Desktop/Sources/AppState/AppState+CaptureLivenessRecovery.swift',
    'desktop/macos/Desktop/Sources/AudioCaptureService.swift','desktop/macos/Desktop/Sources/Audio/DeviceMonitor.swift',
    'desktop/macos/Desktop/Sources/ChatStore.swift','desktop/macos/Desktop/Sources/WindowManager.swift']) {
    assert.equal(await check(clean,{name}),'success',name);
  }
  for (const [label, lines] of [
    ['tint', ['  var tint2: Color = .red']],
    ['published', ['  @Published var budget = 0']],
    ['string', ['  var label = "Mic restart"']],
    ['interpolation', ['  var label = #"\\(x)"#']],
    ['geometry', ['  var inset: CGFloat = 4']],
    ['view call', ['  func make() { _ = Text(label) }']],
  ]) {
    assert.equal(await check(lines),'failure',label);
  }
  // A line inside a multi-line string literal is text a user may see.
  const inString = before.replace('  hello\n', '  hello there\n');
  assert.equal(await check([],{head:inString,patch:'@@ -7,3 +7,3 @@\n   let prompt = """\n-  hello\n+  hello there\n   """'}),'failure');
  // The patch must match both sides line for line, and be present.
  assert.equal(await check(clean,{patch:hunk(['  var other = 1', clean[1]])}),'failure');
  assert.equal(await check(clean,{patch:null}),'failure');
  assert.equal(await check(clean,{patch:hunk(clean).replace('@@ -4,2 +4,4 @@','@@ -4,2 +4,9 @@')}),'failure');
  // A file that declares a view, an unreadable side, or a name outside the state/service list stays gated (#25003).
  const viewFile = add(clean).replace('}\n', '}\nstruct Badge: View { var body: some View { EmptyView() } }\n');
  assert.equal(await check(clean,{head:viewFile,base:before.replace('}\n', '}\nstruct Badge: View { var body: some View { EmptyView() } }\n')}),'failure');
  assert.equal(await check(clean,{head:null}),'failure');
  assert.equal(await check(clean,{name:'desktop/macos/Desktop/Sources/Apps/AppsPage.swift'}),'failure');
  assert.equal(await check(clean,{name:'desktop/macos/Desktop/Sources/Views/AppState.swift'}),'failure');
  assert.equal(await check(clean,{name:'desktop/macos/Desktop/Sources/CaptureView.swift'}),'failure');
});

test('removing a non-shipped macOS script needs no approval or read; editing one is still scanned', async () => {
  const filename = 'desktop/macos/scripts/call-audio-probe.swift';
  const removed = filesFixture([{filename,status:'removed',patch:'@@ -1 +0,0 @@\n-import AppKit'}]);
  removed.github.rest.repos.getContent = async () => assert.fail('a removed non-shipped file is not read');
  assert.equal(await verdict(removed),'success');
  const edited = filesFixture([{filename,status:'modified',patch:'@@ -1 +1 @@\n-x\n+y'}],
    {[`base:${filename}`]:'import AppKit\nlet i = NSImage()\n',[`head:${filename}`]:'import AppKit\nlet i = NSImage()\n'});
  assert.equal(await verdict(edited),'failure');
  // Removing live app UI stays gated.
  assert.equal(await verdict(filesFixture([{filename:'desktop/macos/Desktop/Sources/Components/AudioSourceSelector.swift',status:'removed'}])),'failure');
});

test('co-authors are read 50 commits per GraphQL query; an incomplete answer fails closed', async () => {
  const commits = Array.from({length:120},(_, i) => ({sha:(i + 1).toString(16).padStart(40,'0')}));
  const setup = answer => {
    const f = fixture();
    f.p.user = {id:1};
    f.github.rest.repos.compareCommitsWithBasehead = async ({page}) => ({data:{files:ui,
      commits:(page === 1 ? commits.slice(0,100) : commits.slice(100)).map(c => ({...c})),total_commits:120}});
    f.queries = [];
    f.github.graphql = async (query,args) => {
      const oids = Object.entries(args).filter(([key]) => /^o\d+$/.test(key));
      f.queries.push(oids.length);
      assert.equal((query.match(/object\(oid:\$o\d+\)/g) || []).length,oids.length);
      return {repository:Object.fromEntries(oids.map(([key,oid]) => [`c${key.slice(1)}`,answer(oid)]))};
    };
    return f;
  };
  const authored = id => oid => ({oid,authors:{totalCount:1,nodes:[{user:{databaseId:id(oid)}}]}});
  const f = setup(authored(oid => oid === commits[77].sha ? actor.id : 5));
  await run(f);
  assert.deepEqual(f.queries,[50,50,20]);
  assert.equal(f.statuses.at(-1).state,'failure');
  const clean = setup(authored(() => 5));
  await run(clean);
  assert.equal(clean.statuses.at(-1).state,'success');
  const missing = setup(oid => oid === commits[3].sha ? null : authored(() => 5)(oid));
  await assert.rejects(run(missing),/coauthor/);
  assert.equal(missing.statuses.at(-1).state,'failure');
  const capped = setup(oid => ({oid,authors:{totalCount:101,nodes:[]}}));
  await assert.rejects(run(capped),/coauthor/);
});

test('drafts get no approval request; a ready PR gets one comment, edited in place for each head', async () => {
  const f = fixture();
  f.p.draft = true;
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.deepEqual(f.comments[1],[]);
  f.p.draft = false;
  const quote = {id:5,user:{type:'Bot',login:'chatgpt-codex-connector[bot]'},body:'quoted <!-- ui-author-approval:git-on-my-level:x -->'};
  const legacy = {id:6,user:{type:'Bot',login:'github-actions[bot]'},body:`<!-- ui-author-approval:git-on-my-level:${'9'.repeat(40)} -->\nold`};
  f.comments[1].push(quote,legacy);
  const update = f.github.rest.issues.updateComment;
  let edits = 0;
  f.github.rest.issues.updateComment = async args => { edits++; return update(args); };
  await run(f); await run(f);
  assert.equal(edits,1);
  assert.equal(f.comments[1].length,2);
  assert.equal(quote.body,'quoted <!-- ui-author-approval:git-on-my-level:x -->');
  assert.ok(legacy.body.startsWith(`<!-- ui-author-approval:git-on-my-level:${f.p.head.sha} -->\n@Git-on-my-level @aryanorastar @kodjima33 `));
  assert.match(legacy.body,/GitHub \*\*Approve\*\* review on this head \(David, Aryan, or Nik\) also counts/);
  assert.match(legacy.body,new RegExp(`/approve-ui ${f.p.head.sha}`));
  // The merge queue uses the same single comment.
  const group = fixture();
  group.p.draft = true;
  await run.evaluateMergeGroup({github:group.github,context:mergeGroupContext(group,1)});
  assert.deepEqual(group.comments[1],[]);
});

test('the request job concludes inline when no PR needs approval, and dispatches the worker otherwise', async () => {
  const noWorker = {createWorkflowDispatch:async () => assert.fail('no worker needed')};
  // Git-on-my-level without UI, and another author with UI.
  for (const [user, files] of [[actor,[{filename:'backend/main.py'}]],[{id:1},ui]]) {
    const f = filesFixture(files);
    f.p.user = user;
    f.context.payload.pull_request = {...f.p};
    f.github.rest.actions = noWorker;
    assert.equal(await run.requestEvaluation(f),1);
    assert.deepEqual(f.statuses.map(s => [s.state,s.description]),[
      ['pending','Requesting UI approval evaluation'],['success','UI approval not required on any same-head PR'],
    ]);
  }
  // Git-on-my-level with UI: the worker decides (approvals, carry, the request comment).
  const gated = filesFixture(ui);
  gated.comments[1].push(approve);
  const dispatched = [];
  gated.github.rest.actions = {createWorkflowDispatch:async ({inputs}) => dispatched.push(inputs.head_sha)};
  await run.requestEvaluation(gated);
  assert.deepEqual(dispatched,[gated.p.head.sha]);
  assert.deepEqual(gated.statuses.map(s => s.description),['Requesting UI approval evaluation','Checking account-scoped UI approval']);
  assert.deepEqual(gated.comments[1],[approve]);
  // Unreadable evidence falls back to the worker, which fails closed.
  const broken = filesFixture([]);
  broken.github.rest.repos.compareCommitsWithBasehead = async () => { throw new Error('compare unavailable'); };
  const fallback = [];
  broken.github.rest.actions = {createWorkflowDispatch:async ({inputs}) => fallback.push(inputs.head_sha)};
  await run.requestEvaluation(broken);
  assert.deepEqual(fallback,[broken.p.head.sha]);
  assert.equal(broken.statuses.at(-1).description,'Checking account-scoped UI approval');
});

test('a newer request during the inline check keeps the inline success from overwriting it', async () => {
  const f = filesFixture([{filename:'backend/main.py'}]);
  const dispatched = [];
  f.github.rest.actions = {createWorkflowDispatch:async ({inputs}) => dispatched.push(inputs)};
  const compare = f.github.rest.repos.compareCommitsWithBasehead;
  f.github.rest.repos.compareCommitsWithBasehead = async args => {
    // Another request (a /reject-ui, a new review) supersedes this one mid-check.
    await f.github.rest.repos.createCommitStatus({...f.context.repo,sha:f.p.head.sha,state:'pending',
      context:'UI author approval',description:'Checking account-scoped UI approval'});
    return compare(args);
  };
  await run.requestEvaluation(f);
  assert.ok(!f.statuses.some(s => s.state === 'success'));
  assert.equal(f.statuses.at(-1).description,'Checking account-scoped UI approval');
  // The worker then judges the evidence the newer request brought.
  f.github.rest.repos.compareCommitsWithBasehead = compare;
  await run.evaluateDispatch({github:f.github,context:{...f.context,payload:{inputs:dispatched[0]}}});
  assert.notEqual(f.statuses.at(-1).state,'pending');
});

test('a status read that lags its write still ends in a decision, not a pending status', async () => {
  const f = filesFixture([{filename:'backend/main.py'}]);
  const dispatched = [];
  f.github.rest.actions = {createWorkflowDispatch:async ({inputs}) => dispatched.push(inputs)};
  await f.github.rest.repos.createCommitStatus({...f.context.repo,sha:f.p.head.sha,state:'success',
    context:'UI author approval',description:'an earlier decision'});
  const iterator = f.github.paginate.iterator;
  let reads = 0;
  f.github.paginate.iterator = (method,args) => {
    if (method !== f.github.rest.repos.listCommitStatusesForRef || reads++) return iterator(method,args);
    // The first read misses the pending status written just before it.
    return (async function* () { yield {data:f.statuses.slice(0,1)}; })();
  };
  await run.requestEvaluation(f);
  assert.equal(dispatched.length,1);
  await run.evaluateDispatch({github:f.github,context:{...f.context,payload:{inputs:dispatched[0]}}});
  assert.equal(f.statuses.at(-1).state,'success');
  assert.notEqual(f.statuses.at(-1).description,'an earlier decision');
});

test('same-head PRs come from the commit index when it lists the trigger, else from every open PR', async () => {
  const f = filesFixture([{filename:'backend/main.py'}]);
  f.github.rest.actions = {createWorkflowDispatch:async () => assert.fail('no worker needed')};
  const methods = [];
  const paginate = f.github.paginate;
  let stale = false;
  f.github.paginate = Object.assign(async (method,args) => {
    methods.push(method);
    return method === 'assoc' && stale ? [] : paginate(method,args);
  },{iterator:paginate.iterator});
  await run.requestEvaluation(f);
  assert.ok(methods.includes('assoc') && !methods.includes('prs'));
  stale = true;
  methods.length = 0;
  await run.requestEvaluation(f);
  assert.ok(methods.includes('prs'));
  assert.equal(f.statuses.at(-1).state,'success');
  // A historical head has no trigger to vouch for the index.
  methods.length = 0;
  stale = false;
  f.p.state = 'closed';
  f.context.payload.pull_request = {...f.p};
  await run.requestEvaluation(f);
  assert.deepEqual(methods,['prs']);
});

test('the worker and the merge queue read approver reviews at every evaluation', async () => {
  const f = filesFixture(ui);
  f.github.rest.actions = {createWorkflowDispatch:async () => {}};
  await run.requestEvaluation({...f,context:{...f.context,payload:{issue:{number:1,pull_request:{}}}}});
  f.reviews[1] = [review(1,'APPROVED',f.p.head.sha)];
  await run.evaluateDispatch({github:f.github,context:{...f.context,payload:{inputs:{pull_number:'1',head_sha:f.p.head.sha}}}});
  assert.equal(f.statuses.at(-1).state,'success');
  // The merge queue reads reviews too.
  const group = fixture();
  group.reviews[1] = [review(1,'APPROVED',group.p.head.sha)];
  await run.evaluateMergeGroup({github:group.github,context:mergeGroupContext(group,1)});
  assert.equal(group.statuses.at(-1).state,'success');
});

test('UI path rules live in ui-paths.json, shared with check_ui_evidence.py and guarded as a gate file', async () => {
  const shared = JSON.parse(readFileSync(join(__dirname,'../ui-paths.json'),'utf8'));
  const gate = readFileSync(join(__dirname,'../ui-author-approval.cjs'),'utf8');
  const evidenceCheck = readFileSync(join(__dirname,'../check_ui_evidence.py'),'utf8');
  assert.match(gate,/require\('\.\/ui-paths\.json'\)/);
  assert.match(evidenceCheck,/"ui-paths\.json"/);
  assert.match(gate,/const APPROVAL_GATE_FILES = new Set\(\[[^\]]*'\.github\/scripts\/ui-paths\.json'/);
  for (const filename of shared.generated_api_files) assert.equal(decision({...pr,user:actor},[{filename}],[],[]).allowed,true,filename);
  assert.ok(new RegExp(shared.dart_non_ui_helper.path).test('app/lib/pages/home/firmware_mixin.dart'));
  assert.deepEqual(shared.internal_ui_prefixes,['web/admin/']);
  // An edit to the shared rules between heads never carries an approval.
  const f = carryFixture({rangeFiles:[{filename:'.github/scripts/ui-paths.json',status:'modified'}]});
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
});

test('panel F1: SwiftUI view extensions (some View) and nested Sources/*/UI/ stay gated', async () => {
  const path = 'desktop/macos/Desktop/Sources/Rewind/UI/RewindPage+CaptureHealth.swift';
  const before = 'import SwiftUI\nextension RewindPage {\n  var captureBadge: some View {\n    let tint = Ink.listeningGreen\n    return Circle().fill(tint)\n  }\n}\n';
  const after = before.replace('Ink.listeningGreen', 'Ink.errorRed');
  const patch = '@@ -3,3 +3,3 @@\n   var captureBadge: some View {\n-    let tint = Ink.listeningGreen\n+    let tint = Ink.errorRed\n     return Circle().fill(tint)';
  // Even outside Sources/*/UI/, some View prevents Swift state-file hunk release.
  const outside = 'desktop/macos/Desktop/Sources/RewindPage+CaptureHealth.swift';
  for (const filename of [path, outside]) {
    const f = filesFixture([{filename, status:'modified', patch}]);
    const blobs = {[`${f.p.base.sha}:${filename}`]: before, [`${f.p.head.sha}:${filename}`]: after};
    f.github.rest.repos.getContent = async ({path:p, ref}) => {
      if (blobs[`${ref}:${p}`] !== undefined) return {data:{encoding:'base64',size:blobs[`${ref}:${p}`].length,content:Buffer.from(blobs[`${ref}:${p}`]).toString('base64')}};
      throw Object.assign(new Error('not found'), {status:404});
    };
    await run(f);
    assert.equal(f.statuses.at(-1).state, 'failure', filename);
  }
});

test('panel F2: editing an older /approve-ui comment to /reject-ui after an APPROVED review withdraws approval', () => {
  const editedReject = {
    id: 1, user: {id: 106255197, login: 'aryanorastar'},
    body: `/reject-ui ${pr.head.sha}`,
    created_at: '2026-12-15T10:00:00Z',
    updated_at: '2026-12-15T12:00:00Z',
  };
  const laterApproveReview = {
    id: 2, user: {id: 43514161, login: 'kodjima33'},
    state: 'APPROVED', commit_id: pr.head.sha,
    submitted_at: '2026-12-15T11:00:00Z',
  };
  assert.equal(decision({...pr, user: actor}, ui, [], [editedReject], [laterApproveReview]).allowed, false);
});

// SCA-9141: an exact `git revert` of one commit on main needs no UI approval.
const REV = {C0:'1'.repeat(40), C:'2'.repeat(40), P:'3'.repeat(40), R:'a'.repeat(40), OFF:'4'.repeat(40), BASE:'c'.repeat(40)};
const blob = n => String(n).repeat(40).slice(0,40);
// Tree entries per commit: path -> [mode, oid]; absent means the commit lacks the path.
function revertTrees() {
  return {
    [REV.C0]:{'app/lib/pages/home.dart':[33188,blob(5)]},
    [REV.C]:{'app/lib/pages/home.dart':[33188,blob(6)],'app/lib/widgets/new.dart':[33188,blob(7)]},
    [REV.P]:{'app/lib/pages/home.dart':[33188,blob(6)],'app/lib/widgets/new.dart':[33188,blob(7)]},
    [REV.R]:{'app/lib/pages/home.dart':[33188,blob(5)]},
  };
}
function revertCase({message = `Revert "UI change"\n\nThis reverts commit ${REV.C}.`, trees = revertTrees(),
  prFiles, changeFiles, sources = {}, onMain = {status:'ahead',behind_by:0}, graphqlError = null} = {}) {
  const files = prFiles || [{filename:'app/lib/pages/home.dart',status:'modified'},{filename:'app/lib/widgets/new.dart',status:'removed'}];
  const github = {rest:{repos:{
    getCommit:async ({ref}) => ({data:{sha:ref,parents:[{sha:REV.C0}]}}),
    compareCommitsWithBasehead:async ({basehead}) => {
      if (basehead === `${REV.C}...${REV.BASE}`) return {data:onMain};
      if (basehead === `${REV.C0}...${REV.C}`) {
        return {data:{status:'ahead',behind_by:0,merge_base_commit:{sha:REV.C0},files:changeFiles
          || [{filename:'app/lib/pages/home.dart',status:'modified'},{filename:'app/lib/widgets/new.dart',status:'added'}]}};
      }
      throw new Error(`unexpected compare ${basehead}`);
    },
    getContent:async ({path,ref}) => {
      const text = sources[`${ref}:${path}`];
      if (text === undefined) throw Object.assign(new Error('Not Found'),{status:404});
      return {data:{encoding:'base64',content:Buffer.from(text).toString('base64'),size:Buffer.byteLength(text)}};
    },
  }},
  graphql:async (query, vars) => {
    if (graphqlError) throw graphqlError;
    const tree = trees[vars.oid];
    const object = {oid:vars.oid};
    const errors = [];
    for (const [key, path] of Object.entries(vars).filter(([key]) => /^p\d+$/.test(key))) {
      const alias = `f${key.slice(1)}`;
      const entry = tree?.[path];
      object[alias] = entry ? {type:'blob',mode:entry[0],oid:entry[1]} : null;
      if (!entry) errors.push({type:'NOT_FOUND',path:['repository','object',alias]});
    }
    const data = {repository:{object}};
    if (errors.length) throw Object.assign(new Error('Not Found'),{errors,data});
    return data;
  }};
  const prSnap = {...pr,user:actor,commits:1,head:{sha:REV.R},base:{ref:'main',sha:REV.BASE}};
  const commits = [{sha:REV.R,parents:[{sha:REV.P}],commit:{message}}];
  return {github,repo:{owner:'test',repo:'test'},pr:prSnap,files,commits,mergeBase:REV.P};
}
const tryRevert = c => run.cleanRevert(c.github,c.repo,c.pr,c.files,c.commits,c.mergeBase);
test('an exact clean single-commit revert of main UI needs no approval', async () => {
  const c = revertCase();
  assert.equal(decision(c.pr,c.files,c.commits,[]).allowed,false);
  assert.deepEqual(await tryRevert(c),{reason:`exact revert of ${REV.C.slice(0,7)} on main`});
  // A merge commit reverted against its first parent (mainline 1), as in #28755.
  assert.ok(await tryRevert(revertCase({message:`This reverts merge commit ${REV.C} (mainline 1).`})));
});
test('a clean revert replays onto a file main edited after the reverted commit', async () => {
  const path = 'app/lib/pages/home.dart';
  const trees = revertTrees();
  trees[REV.P][path] = [33188,blob(8)];
  trees[REV.R][path] = [33188,blob(9)];
  const patch = '@@ -1,3 +1,3 @@\n a\n-old\n+new\n c';
  const sources = {[`${REV.C}:${path}`]:'a\nnew\nc\nd\ne\nf',
    [`${REV.P}:${path}`]:'a\nnew\nc\nd\ne\nmain edit',
    [`${REV.R}:${path}`]:'a\nold\nc\nd\ne\nmain edit'};
  const changeFiles = [{filename:path,status:'modified',patch},{filename:'app/lib/widgets/new.dart',status:'added'}];
  assert.ok(await tryRevert(revertCase({trees,sources,changeFiles})));
  // The same revert with one extra line beside the replay still needs approval.
  const edited = {...sources,[`${REV.R}:${path}`]:'a\nold\nc\nd\nextra\ne\nmain edit'};
  assert.equal(await tryRevert(revertCase({trees,sources:edited,changeFiles})),null);
});
test('a revert with any extra edit still needs approval', async () => {
  // One extra line in a reverted file: its entry no longer matches the original.
  const trees = revertTrees();
  trees[REV.R]['app/lib/pages/home.dart'] = [33188,blob(9)];
  assert.equal(await tryRevert(revertCase({trees})),null);
  // An extra file outside the reverted commit.
  const extra = [{filename:'app/lib/pages/home.dart',status:'modified'},{filename:'app/lib/widgets/new.dart',status:'removed'},
    {filename:'app/lib/pages/other.dart',status:'modified'}];
  assert.equal(await tryRevert(revertCase({prFiles:extra})),null);
  // A partial revert that leaves one of the commit's files in place.
  assert.equal(await tryRevert(revertCase({prFiles:[{filename:'app/lib/pages/home.dart',status:'modified'}]})),null);
  // A mode flip on a restored file.
  const mode = revertTrees();
  mode[REV.R]['app/lib/pages/home.dart'] = [33261,blob(5)];
  assert.equal(await tryRevert(revertCase({trees:mode})),null);
  // A rename is never treated as a revert.
  const renamed = [{filename:'app/lib/pages/home.dart',status:'modified'},
    {filename:'app/lib/widgets/new2.dart',previous_filename:'app/lib/widgets/new.dart',status:'renamed'}];
  assert.equal(await tryRevert(revertCase({prFiles:renamed})),null);
});
test('a spoofed revert message proves nothing without matching trees', async () => {
  // Title and message claim a revert, but R does not restore C0.
  const trees = revertTrees();
  trees[REV.R] = {'app/lib/pages/home.dart':[33188,blob(9)],'app/lib/widgets/new.dart':[33188,blob(7)]};
  assert.equal(await tryRevert(revertCase({trees})),null);
  // A revert of a commit that is not on main.
  assert.equal(await tryRevert(revertCase({onMain:{status:'diverged',behind_by:2}})),null);
  // No marker, two different markers, or a multi-commit PR.
  assert.equal(await tryRevert(revertCase({message:'Revert #123'})),null);
  assert.equal(await tryRevert(revertCase({message:`This reverts commit ${REV.C}.\nThis reverts commit ${REV.OFF}.`})),null);
  const multi = revertCase();
  assert.equal(await run.cleanRevert(multi.github,multi.repo,{...multi.pr,commits:2},multi.files,multi.commits,multi.mergeBase),null);
  assert.equal(await run.cleanRevert(multi.github,multi.repo,multi.pr,multi.files,
    [...multi.commits,{sha:REV.OFF,parents:[{sha:REV.R}],commit:{message:''}}],multi.mergeBase),null);
  // A stacked PR, or a merge base that is not R's parent.
  assert.equal(await run.cleanRevert(multi.github,multi.repo,{...multi.pr,base:{ref:'lane/x',sha:REV.BASE}},multi.files,multi.commits,multi.mergeBase),null);
  assert.equal(await run.cleanRevert(multi.github,multi.repo,multi.pr,multi.files,multi.commits,REV.OFF),null);
});
test('missing or unverifiable revert history fails closed', async () => {
  assert.equal(await tryRevert(revertCase({graphqlError:new Error('API failure')})),null);
  // A NOT_FOUND on some other field is not proof the path is absent.
  const odd = Object.assign(new Error('x'),{errors:[{type:'NOT_FOUND',path:['repository','object']}],data:{repository:{object:null}}});
  assert.equal(await tryRevert(revertCase({graphqlError:odd})),null);
  const c = revertCase();
  c.github.rest.repos.getCommit = async () => { throw Object.assign(new Error('Not Found'),{status:404}); };
  assert.equal(await tryRevert(c),null);
  const moved = revertTrees();
  moved[REV.P]['app/lib/pages/home.dart'] = [33188,blob(8)];
  moved[REV.R]['app/lib/pages/home.dart'] = [33188,blob(9)];
  // Main edited the file but the patch or a source is unreadable.
  assert.equal(await tryRevert(revertCase({trees:moved})),null);
});
test('the workflow publishes success for an exact revert and still asks on an edited one', async () => {
  for (const [trees, state] of [[revertTrees(), 'success'], [{...revertTrees(),[REV.R]:{'app/lib/pages/home.dart':[33188,blob(9)]}}, 'failure']]) {
    const f = fixture();
    const c = revertCase({trees});
    f.p.head = {sha:REV.R};
    f.p.base = {ref:'main',sha:REV.BASE};
    f.context.payload.pull_request = {...f.p};
    const authors = f.github.graphql;
    f.github.graphql = (query, vars) => query.includes('file(path') ? c.github.graphql(query, vars) : authors(query, vars);
    f.github.rest.repos.getCommit = c.github.rest.repos.getCommit;
    const compare = c.github.rest.repos.compareCommitsWithBasehead;
    f.github.rest.repos.compareCommitsWithBasehead = async args => args.basehead === `${REV.BASE}...${REV.R}`
      ? {data:{status:'ahead',files:c.files,commits:c.commits,total_commits:1,merge_base_commit:{sha:REV.P}}}
      : compare(args);
    await run(f);
    assert.equal(f.statuses.at(-1).state,state);
    if (state === 'success') {
      assert.equal(f.statuses.at(-1).description,`UI approval not required (exact revert of ${REV.C.slice(0,7)} on main)`);
      assert.equal(f.comments[1].filter(x => x.user.type === 'Bot').length,0);
      // An approver's rejection of this head, by command or review, still blocks the revert.
      f.comments[1].push({id:2,user:nik,body:`/reject-ui ${REV.R}`});
      await run(f);
      assert.equal(f.statuses.at(-1).state,'failure');
      f.comments[1].length = 0;
      f.reviews[1] = [{id:3,user:nik,state:'CHANGES_REQUESTED',commit_id:REV.R,submitted_at:'2026-12-16T00:00:00Z'}];
      await run(f);
      assert.equal(f.statuses.at(-1).state,'failure');
    }
  }
});

// The signed-in opener still needs a human for visible changes. A PR body
// declaration, review and test step are independent evidence on the same head.
function plumbingFixture(web = false) {
  const f = fixture();
  const {github,p} = f;
  p.body = 'UI-Evidence: none -- retain storage offsets';
  p.head = {...p.head,repo:{id:776121034}};
  const render = web ? 'export default function List() { return <div>Day</div>; }'
    : '  Widget build(BuildContext context) => Text("Day");';
  const old = (web ? '  const' : '  final')+' result = await fetchPage(offset);';
  const next = old.replace('offset)', 'offset, cursor)');
  const file = {filename:web ? 'web/frontend/src/List.tsx' : 'app/lib/pages/list.dart',
    status:'modified',patch:`@@ -1 +1 @@\n-${old}\n+${next}`};
  const files = [file];
  const source = {[p.base.sha]:old+'\n'+render,[p.head.sha]:next+'\n'+render};
  const panel = {context:'Panel review',state:'success',creator:{login:'omi-panel-bot[bot]'},
    description:'SHIP (review-20261221t060000-abcd)'};
  const tests = {id:7,head_sha:p.head.sha,pull_requests:[{number:p.number}],run_attempt:2,
    status:'completed',conclusion:'success'};
  const step = {name:web ? 'Run Frontend Tests' : 'Run Flutter tests',conclusion:'success'};
  const compared = github.rest.repos.compareCommitsWithBasehead;
  github.rest.repos.compareCommitsWithBasehead = async args => {
    const response = await compared(args);
    if (args.basehead.endsWith(p.head.sha)) response.data.files = files;
    return response;
  };
  github.rest.repos.getContent = async ({ref}) => ({data:{encoding:'base64',size:source[ref].length,
    content:Buffer.from(source[ref]).toString('base64')}});
  github.rest.repos.listCommitStatusesForRef = 'panel-statuses';
  github.rest.actions = {listWorkflowRuns:async args => {
    assert.equal(args.head_sha,p.head.sha);
    assert.equal(args.workflow_id,web ? 'web-checks.yml' : 'mobile-pr-checks.yml');
    return {data:{workflow_runs:[tests]}};
  },listJobsForWorkflowRunAttempt:'jobs'};
  const paginate = github.paginate;
  github.paginate = Object.assign(async (method,args) => {
    if (method === 'panel-statuses') {
      assert.equal(args.ref,p.head.sha);
      return [panel];
    }
    if (method === 'jobs') {
      assert.equal(args.attempt_number,2);
      assert.equal(args.run_id,7);
      return [{conclusion:'success',steps:[step]}];
    }
    return paginate(method,args);
  },{iterator:paginate.iterator});
  return Object.assign(f,{files,source,panel,tests,step});
}

test('reviewed pagination passes on the PR and the queue with the real test step',async () => {
  for (const web of [false,true]) {
    const f = plumbingFixture(web);
    await run(f);
    assert.equal(f.statuses.at(-1).state,'success');
    assert.match(f.statuses.at(-1).description,/non-visual paging/);
    await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f)});
    assert.equal(f.statuses.at(-1).state,'success');
    f.step.conclusion = 'failure';
    await run.evaluateMergeGroup({github:f.github,context:mergeGroupContext(f)});
    assert.equal(f.statuses.at(-1).state,'failure');
  }
});
test('waivers fail closed on incomplete, stale, rejected or visual work',async () => {
  for (const change of [
    f => f.p.body = 'quoted UI-Evidence: none',
    f => f.p.body += '\nUI-Evidence: screenshot',
    f => f.p.head.repo.id = 1,
    f => f.comments[1].push({...approve,body:'/reject-ui '+f.p.head.sha}),
    f => f.panel.state = 'failure',
    f => f.panel.creator.login = 'other',
    f => f.panel.description = 'SHIP (cap) (review-test)',
    f => f.tests.head_sha = 'b'.repeat(40),
    f => f.tests.pull_requests = [{number:2}],
    f => f.step.conclusion = 'skipped',
    f => f.files.push({filename:'app/lib/l10n/app_en.arb'}),
    f => f.files.push({filename:'.github/workflows/mobile-app-checks.yml'}),
    f => f.files[0].previous_filename = 'app/lib/pages/a.dart',
    f => f.files[0].patch = undefined,
    f => f.source[f.p.head.sha] += '\nText("unlisted")',
    f => {
      f.files[0].patch += '\n+  Text("cursor");';
      f.source[f.p.head.sha] = f.source[f.p.head.sha].replace('\n','\n  Text("cursor");\n');
    },
  ]) {
    const f = plumbingFixture();
    change(f);
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure',String(change));
  }
});
test('rerun after late evidence checks the current head without a premature approval request',async () => {
  const f = plumbingFixture();
  f.panel.state = 'pending';
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.match(f.statuses.at(-1).description,/Panel SHIP/);
  assert.deepEqual(f.comments[1],[]);
  const retry = head_sha => run.evaluateDispatch({github:f.github,context:{...f.context,
    payload:{inputs:{pull_number:'1',head_sha}}}});
  f.panel.state = 'success';
  await retry('b'.repeat(40));
  assert.equal(f.statuses.at(-1).state,'failure');
  await retry(f.p.head.sha);
  assert.equal(f.statuses.at(-1).state,'success');
});
test('the same PR may not change what the platform test step executes',async () => {
  for (const [web,filename] of [[false,'app/test.sh'],[false,'app/test/paging_test.dart'],
    [true,'scripts/run-web-frontend-tests.sh'],[true,'web/frontend/package.json']]) {
    const f = plumbingFixture(web);
    f.files.push({filename,status:'modified'});
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure');
    assert.equal(f.comments[1].length,1);
  }
});
test('a complete patch changing rendered copy still needs UI approval',async () => {
  const f = plumbingFixture();
  const before = '  Widget build(BuildContext context) => Text("Day");';
  const after = '  Widget build(BuildContext context) => Text("Today");';
  f.files[0].patch = '@@ -2 +2 @@\n-'+before+'\n+'+after;
  f.source[f.p.head.sha] = f.source[f.p.base.sha].replace(before,after);
  await run(f);
  assert.equal(f.statuses.at(-1).state,'failure');
  assert.equal(f.comments[1].length,1);
});

test('unchanged render code cannot exempt changed control state or displayed paging inputs',async () => {
  for (const [web,old,next,render] of [
    [false,'_hasMore = !result.truncated && result.items.length >= _limit;', '_hasMore = true;',
      'Widget build(BuildContext context) => _hasMore ? Text("Show more") : Container();'],
    [false,'_truncated = page.truncated;', '_truncated = false;',
      'Widget build(BuildContext context) => _truncated ? Text("Retry") : Container();'],
    [false,'_offset = page.length;', '_offset = 0;', 'Widget build(BuildContext context) => Text("$_offset");'],
    [true,'const offset = page.length;', 'const offset = 0;', 'export function Page() {return <div>{offset}</div>;}'],
  ]) {
    const f = plumbingFixture(web);
    f.files[0].patch = '@@ -1 +1 @@\n-'+old+'\n+'+next;
    f.source[f.p.base.sha] = old+'\n'+render;
    f.source[f.p.head.sha] = next+'\n'+render;
    await run(f);
    assert.equal(f.statuses.at(-1).state,'failure');
    assert.equal(f.comments[1].length,1);
  }
});
