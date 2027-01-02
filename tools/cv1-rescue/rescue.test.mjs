import test from 'node:test';
import assert from 'node:assert/strict';
import { Link, SIZE, copy, position, checkDevice } from './rescue.mjs';

const base = 2n ** 55n;
function packet(type, size) {
  const v = new DataView(new ArrayBuffer(size));
  v.setUint8(0, type);
  return v;
}
function info(read = base, write = base + 4000n) {
  const v = packet(2, 31);
  v.setBigUint64(1, read);
  v.setBigUint64(9, write);
  v.setUint32(17, 5000);
  v.setUint16(29, SIZE);
  return v;
}

function rig({ onInfo, onRead, late = false, onStop } = {}) {
  const commands = [],
    files = [],
    starts = [];
  let queries = 0,
    time = 0;
  const link = new Link(
    async (bytes) => {
      const op = bytes instanceof DataView ? bytes.getUint8(0) : bytes[0];
      commands.push(op);
      if (op === 0x10) {
        queries++;
        link.receive(onInfo?.(queries) ?? info());
      } else if (op === 0x11) {
        assert.equal(bytes.getUint32(9), 20000);
        const start = bytes.getBigUint64(1);
        starts.push(start);
        const begin = packet(5, 13);
        begin.setBigUint64(1, start);
        begin.setUint32(9, Number(base + 4000n - start));
        link.receive(begin);
        for (let i = 0; i < 300; i++) {
          const data = packet(3, SIZE + 1);
          data.setUint8(1, Number((start + BigInt(i)) % 256n));
          link.receive(data);
        }
        link.receive(packet(3, 7));
        onRead?.(link);
      } else {
        assert.equal(op, 3);
        time += late ? 1500 : 900;
        onStop?.(link);
        link.receive(packet(1, 2));
      }
    },
    () => time
  );
  return {
    link,
    commands,
    files,
    starts,
    run: (n = 500) =>
      copy(
        link,
        async (meta, blob) => files.push({ meta, blob }),
        () => {},
        base + BigInt(n)
      ),
  };
}

test('two copies match, trim fragments, and query on both sides of every READ', async () => {
  const copies = [];
  for (const r of [rig(), rig()]) {
    await r.run();
    assert.deepEqual(r.commands, [16, 16, 17, 3, 16, 16, 17, 3, 16]);
    assert.deepEqual(r.starts, [base, base + 300n]);
    const bytes = new Uint8Array(await new Blob(r.files.map((f) => f.blob)).arrayBuffer());
    assert.equal(bytes.length, 500 * SIZE);
    for (let i = 0; i < 500; i++) assert.equal(bytes[i * SIZE], i % 256);
    copies.push(bytes);
  }
  assert.deepEqual(...copies);
});

test('tail refuses READ even if the requested count would be large', async () => {
  const r = rig({ onInfo: () => info(base, base + 1023n) });
  await assert.rejects(r.run(), /Tail protected/);
  assert.deepEqual(r.commands, [16, 16]);
});
test('unchanged write growth allowed, read motion in either direction refused', () => {
  const initial = position(info());
  assert.equal(position(info(base, base + 4100n), initial).read, base);
  assert.throws(() => position(info(base - 1n), initial), /moved/);
  assert.throws(() => position(info(base + 1n), initial), /moved/);
  assert.throws(() => position(info(base, base + 3900n), initial), /unknown/);
});
test('model and firmware guard', () => {
  checkDevice('Omi CV 1', '3.0.21');
  assert.throws(() => checkDevice('Omi CV 1', '3.0.26'));
  assert.throws(() => checkDevice('Other', '3.0.21'));
});
const nine = packet(1, 2);
nine.setUint8(1, 9);
for (const [label, response, pattern] of [
  ['code 9', nine, /code 9/],
  ['malformed INFO', packet(2, 17), /unknown/],
  ['pointer movement', info(base + 20n), /moved/],
]) {
  for (const query of [2, 3, 4])
    test(`${label} at INFO ${query}`, async () => {
      const r = rig({ onInfo: (i) => (i === query ? response : info()) });
      await assert.rejects(r.run(), pattern);
      assert.equal(r.starts.length, query === 2 ? 0 : 1);
      assert.equal(r.files.length, r.starts.length);
    });
}
for (const [label, options, pattern] of [
  ['DONE before STOP', { onRead: (l) => l.receive(packet(4, 10)) }, /early/],
  ['late timer', { late: true }, /Late STOP/],
  [
    'DONE and moved',
    { onStop: (l) => l.receive(packet(4, 10)), onInfo: (i) => (i === 3 ? info(base + 1n) : info()) },
    /moved/,
  ],
  ['drop', { onRead: (l) => l.disconnect() }, /Disconnected/],
])
  test(label + ' preserves partial bytes and halts', async () => {
    const r = rig(options);
    await assert.rejects(r.run(), pattern);
    assert.equal(r.files[0].blob.size, 300 * SIZE + 6);
    assert.match(r.files[0].meta.error, pattern);
    assert.equal(r.starts.length, 1);
    if (label === 'drop') {
      const reconnected = rig({ onInfo: () => info(base + 320n) });
      const view = await reconnected.link.info();
      assert.throws(() => position(view, r.link.snapshot), /moved/);
      assert.deepEqual(reconnected.commands, [16]);
    } else assert.equal(r.commands.at(-1), 16);
  });
test('lost INFO fails closed', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const link = new Link(async () => {});
  const pending = assert.rejects(link.info(), /timeout/);
  t.mock.timers.tick(8000);
  await pending;
});

test('timer triggers STOP without waiting for data or completion', async () => {
  const ops = [];
  const link = new Link(async (bytes) => {
    const op = bytes instanceof DataView ? bytes.getUint8(0) : bytes[0];
    ops.push(op);
    if (op === 16) link.receive(info());
    if (op === 3) link.receive(packet(1, 2));
  });
  await assert.rejects(
    copy(
      link,
      async () => {},
      () => {}
    ),
    /No complete/
  );
  assert.deepEqual(ops, [16, 16, 17, 3, 16]);
});

test('save failure cannot launch another read or mask movement', async () => {
  const r = rig({ onInfo: (i) => (i === 3 ? info(base + 2n) : info()) });
  await assert.rejects(
    copy(
      r.link,
      async () => {
        throw Error('disk full');
      },
      () => {}
    ),
    /moved.*disk full/
  );
  assert.equal(r.starts.length, 1);
});
