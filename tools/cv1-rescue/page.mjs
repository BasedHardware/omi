import { Link, checkDevice, copy, position } from './rescue.mjs';

const service = '30295780-4301-eabd-2904-2849adfeae43';
const control = '30295781-4301-eabd-2904-2849adfeae43';
const ui = Object.fromEntries([...document.querySelectorAll('[id]')].map((el) => [el.id, el]));
const show = (message) => {
  ui.status.textContent = message;
};
let directory, device, link, active, baseline;

async function connect() {
  const server = await device.gatt.connect();
  const dis = await server.getPrimaryService('device_information');
  async function field(id) {
    const value = await (await dis.getCharacteristic(id)).readValue();
    return new TextDecoder().decode(value).replace(/\0+$/, '');
  }
  checkDevice(await field(0x2a24), await field(0x2a26));
  const channel = await (await server.getPrimaryService(service)).getCharacteristic(control);
  link = new Link((bytes) => channel.writeValueWithResponse(bytes));
  const session = link;
  channel.oncharacteristicvaluechanged = (event) => session.receive(event.target.value);
  await channel.startNotifications();
}

async function save(meta, data) {
  const name = meta.start.padStart(20, '0');
  async function put(file, content) {
    const handle = await directory.getFileHandle(file, { create: true });
    const stream = await handle.createWritable();
    await stream.write(content);
    await stream.close();
  }
  await put(name + (meta.error ? '.partial' : '.bin'), data);
  await put(name + '.json', JSON.stringify(meta));
}

function interrupt() {
  if (!active || !link) return;
  link.cancelled = true;
  link.window?.stop();
}

ui.stop.onclick = interrupt;
document.onvisibilitychange = () => {
  if (document.hidden) interrupt();
};
window.onbeforeunload = (event) => {
  if (active) event.preventDefault();
};

if (!navigator.bluetooth || !window.showDirectoryPicker) {
  show('Use desktop Chrome on localhost with Bluetooth and local file access enabled.');
  ui.consent.disabled = true;
}
ui.consent.onchange = () => {
  ui.folder.disabled = !ui.consent.checked;
};
ui.folder.onclick = async () => {
  try {
    const parent = await showDirectoryPicker({ mode: 'readwrite' });
    directory = await parent.getDirectoryHandle('cv1-' + crypto.randomUUID(), { create: true });
    ui.consent.disabled = ui.folder.disabled = true;
    ui.start.disabled = false;
    show('Saving in ' + directory.name);
  } catch (e) {
    show(e.message);
  }
};

const inspecting = location.hash === '#inspect';
if (inspecting) ui.start.textContent = '2 · Check position only';

ui.start.onclick = async () => {
  ui.start.disabled = true;
  try {
    device = await navigator.bluetooth.requestDevice({
      acceptAllDevices: true,
      optionalServices: [service, 'device_information'],
    });
    device.addEventListener('gattserverdisconnected', () => {
      link?.disconnect();
      if (active) show('Disconnected. Position unknown. Saving partial data.');
    });
    show('Checking pendant and storage…');
    await connect();
    if (inspecting) {
      const { read, write } = position(await link.info());
      if (link.failure) throw link.failure;
      show(`Read ${read} · write ${write} · ${write - read} unread records`);
      return;
    }
    active = true;
    ui.stop.disabled = false;
    if (document.hidden) interrupt();
    const limit = new URLSearchParams(location.hash.slice(1)).get('end');
    const end = await copy(
      link,
      save,
      (message) => {
        ui.progress.textContent = message;
      },
      limit === null ? undefined : BigInt(limit)
    );
    show(`Snapshot copied through record ${end - 1n}. Verify local files before use.`);
  } catch (e) {
    show(`Halted. ${e.message}. Keep local files. Position unverified until checked.`);
    baseline = link?.snapshot;
    ui.check.hidden = !baseline;
    if (!device) ui.start.disabled = false;
  } finally {
    active = false;
    ui.stop.disabled = true;
    if (device?.gatt.connected && !link?.unconfirmed) device.gatt.disconnect();
  }
};

ui.check.onclick = async () => {
  ui.check.disabled = true;
  try {
    if (!device.gatt.connected) await connect();
    else if (link.unconfirmed) {
      // Never force a disconnect with a potentially active transfer.
      const check = position(await link.info(), baseline);
      show(`Read position ${check.read}. STOP unconfirmed. Copy remains halted.`);
      return;
    }
    const current = position(await link.info(), baseline);
    if (link.failure) throw link.failure;
    show(`Read position unchanged at ${current.read}. Copy remains halted.`);
  } catch (e) {
    show(`Halted. ${e.message}. No further reads.`);
  } finally {
    if (!link?.unconfirmed) device.gatt.disconnect();
    ui.check.disabled = false;
  }
};
