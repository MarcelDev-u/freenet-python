// Use the official SDK to create host frames for the loopback tests.
const fb = require('flatbuffers');
const h = require('@freenetorg/freenet-stdlib/host-response');
const c = require('@freenetorg/freenet-stdlib/common');
const key = new c.ContractKeyT(new c.ContractInstanceIdT(Array(32).fill(7)));
function frame(data) {
  const b = new fb.Builder(256);
  const name = data.constructor.name.slice(0, -1);
  const value = new h.ContractResponseT(h.ContractResponseType[name], data);
  b.finish(new h.HostResponseT(h.HostResponseType.ContractResponse, value).pack(b));
  return Buffer.from(b.asUint8Array()).toString('hex');
}
const update = new c.UpdateDataT(c.UpdateDataType.StateUpdate,
  new c.StateUpdateT(Array.from(Buffer.from('{"n":2}'))));
console.log(JSON.stringify({
  get: frame(new h.GetResponseT(key, null, Array.from(Buffer.from('{"n":1}')))),
  sub: frame(new h.SubscribeResponseT(key, true)),
  change: frame(new h.UpdateNotificationT(key, update)),
}, null, 2));
