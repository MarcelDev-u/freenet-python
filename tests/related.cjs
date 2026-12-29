// Use the official Freenet SDK to create all six notification types.
const fb = require('flatbuffers');
const h = require('@freenetorg/freenet-stdlib/host-response');
const c = require('@freenetorg/freenet-stdlib/common');

const contract = new c.ContractKeyT(new c.ContractInstanceIdT(Array(32).fill(1)));
const related = new c.ContractInstanceIdT(Array(32).fill(2));
const state = [1, 2, 3];
const delta = [4, 5];
const frames = {};

for (const [name, args] of [
  ['StateUpdate', [state]],
  ['DeltaUpdate', [delta]],
  ['StateAndDeltaUpdate', [state, delta]],
  ['RelatedStateUpdate', [related, state]],
  ['RelatedDeltaUpdate', [related, delta]],
  ['RelatedStateAndDeltaUpdate', [related, state, delta]],
]) {
  const update = new c.UpdateDataT(c.UpdateDataType[name], new c[name + 'T'](...args));
  const body = new h.UpdateNotificationT(contract, update);
  const event = new h.ContractResponseT(h.ContractResponseType.UpdateNotification, body);
  const host = new h.HostResponseT(h.HostResponseType.ContractResponse, event);
  const b = new fb.Builder(256);
  b.finish(host.pack(b));
  frames[name] = Buffer.from(b.asUint8Array()).toString('hex');
}
console.log(JSON.stringify(frames, null, 2));
