// Wire format: Omi_CV1_v3.0.21, lib/core/storage.c. All integers big endian.
export const SIZE = 444;
const REQUEST = 20000;
const MIN_AVAILABLE = 1024n;
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export function checkDevice(model, version) {
  if (model !== 'Omi CV 1' || version !== '3.0.21')
    throw Error('Only Omi CV 1 firmware 3.0.21 is supported.');
}

function readCommand(start) {
  const view = new DataView(new ArrayBuffer(13));
  view.setUint8(0, 0x11);
  view.setBigUint64(1, start);
  view.setUint32(9, REQUEST);
  return view;
}

export function position(view, initial) {
  if (view.byteLength !== 31 || view.getUint8(0) !== 2) throw Error('Position unknown: malformed INFO');
  const read = view.getBigUint64(1),
    write = view.getBigUint64(9);
  if (initial && initial.read !== read)
    throw Error(`Read position moved from ${initial.read} to ${read}. Seek wired recovery.`);
  if (
    view.getUint16(29) !== SIZE ||
    write < read ||
    write - read > BigInt(view.getUint32(17)) ||
    (initial && write < initial.write)
  )
    throw Error('Position unknown: inconsistent ring');
  return { read, write };
}

// A STOP ACK only means queued. A following INFO must also arrive.
export class Link {
  constructor(write, now = () => performance.now()) {
    this.write = write;
    this.now = now;
    this.lost = new Promise((resolve) => {
      this.disconnect = () => {
        this.dropped = true;
        resolve();
      };
    });
  }

  async bounded(operation, ms) {
    let timer;
    try {
      return await Promise.race([
        operation,
        this.lost.then(() => {
          throw Error('Disconnected');
        }),
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(Error('Bluetooth timeout')), ms);
        }),
      ]);
    } finally {
      clearTimeout(timer);
    }
  }

  receive(v) {
    const type = v.byteLength && v.getUint8(0);
    const w = this.window;
    if (type === 2 && this.reply) {
      this.reply(v);
      this.reply = null;
      return;
    }
    if (type === 1 && v.byteLength === 2) {
      const code = v.getUint8(1);
      if (code === 0 && w?.stopping) {
        w.ack = true;
        return;
      }
      const error = Error(`Storage code ${code}${code === 9 ? ' (not ready)' : ''}`);
      this.failure = error;
      this.rejectInfo?.(error);
    } else if (
      type === 5 &&
      v.byteLength === 13 &&
      w &&
      !w.began &&
      v.getBigUint64(1) === w.start &&
      v.getUint32(9) >= Number(MIN_AVAILABLE) &&
      v.getUint32(9) <= REQUEST
    ) {
      w.began = true;
      return;
    } else if (type === 3 && w?.began && v.byteLength > 1 && !this.failure) {
      w.parts.push(new Uint8Array(v.buffer, v.byteOffset + 1, v.byteLength - 1).slice());
      w.bytes += v.byteLength - 1;
      if (w.bytes >= 300 * SIZE) w.stop();
      return;
    } else {
      this.failure ??= Error(type === 4 ? 'READ finished early' : 'Unexpected storage packet');
    }
    w?.stop();
  }

  async info() {
    if (this.dropped) throw Error('Disconnected');
    const response = new Promise((resolve, reject) => {
      this.reply = resolve;
      this.rejectInfo = reject;
    });
    try {
      const [, view] = await this.bounded(
        Promise.all([this.write(Uint8Array.of(0x10)), response]),
        8000
      );
      return view;
    } finally {
      this.reply = this.rejectInfo = null;
    }
  }

  async collect(w) {
    this.window = w;
    this.unconfirmed = true;
    const stop = new Promise((resolve) => {
      w.stop = resolve;
    });
    const started = this.now();
    const timer = setTimeout(w.stop, 900);
    try {
      // Arm before the write. Serialize GATT writes, even on an early STOP.
      try {
        await this.bounded(Promise.all([this.write(readCommand(w.start)), stop]), 1200);
      } catch (e) {
        this.failure ??= e;
      }
      if (this.dropped) throw Error('Disconnected');
      w.stopping = true;
      try {
        await this.bounded(this.write(Uint8Array.of(3)), 1500);
      } catch (e) {
        this.failure ??= e;
      }
      w.stopMs = Math.ceil(this.now() - started);
      if (w.stopMs >= 1500) this.failure ??= Error('Late STOP');
      await delay(250);
      const view = await this.info();
      if (!w.ack) this.failure ??= Error('Missing STOP acknowledgement');
      else this.unconfirmed = false;
      return view;
    } finally {
      clearTimeout(timer);
      this.window = null;
    }
  }
}

export async function copy(link, save, report, target) {
  const snapshot = position(await link.info());
  if (link.failure) throw link.failure;
  link.snapshot = snapshot;
  const end = target ?? snapshot.write;
  let cursor = snapshot.read;
  if (end <= cursor || end > snapshot.write) throw Error('No valid unread range');
  report(`Read ${cursor} · snapshot end ${end} · write ${snapshot.write}`);
  while (cursor < end) {
    const before = position(await link.info(), snapshot);
    if (link.failure) throw link.failure;
    if (link.cancelled || link.dropped) throw Error('Interrupted');
    if (before.write - cursor < MIN_AVAILABLE)
      throw Error(`Tail protected. ${end - cursor} records remain. Use wired recovery.`);
    const w = { start: cursor, parts: [], bytes: 0 };
    let after, error, observed;
    try {
      const view = await link.collect(w);
      if (view.byteLength === 31) observed = String(view.getBigUint64(1));
      after = position(view, before);
    } catch (e) {
      error = e;
    }
    const count = Math.min(Math.floor(w.bytes / SIZE), Number(end - cursor));
    error ??= link.failure;
    if (!count) error ??= Error('No complete records');
    const data = new Blob(w.parts);
    try {
      await save(
        {
          start: String(cursor),
          end: String(end),
          before: String(before.read),
          after: observed ?? null,
          stopMs: w.stopMs,
          count,
          error: error?.message,
        },
        error ? data : data.slice(0, count * SIZE)
      );
    } catch (e) {
      throw Error([error?.message, 'Local save failed: ' + e.message].filter(Boolean).join('. '));
    }
    if (error) throw error;
    cursor += BigInt(count);
    report(
      `Read ${after.read} unchanged · saved ${
        cursor - snapshot.read
      } records · next ${cursor} / ${end} · STOP ${w.stopMs} ms`
    );
    if (link.failure) throw link.failure;
    if (link.dropped || link.cancelled) throw Error('Interrupted');
  }
  return end;
}
