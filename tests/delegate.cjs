// Generate the host frame for test_delegates.py with the TypeScript SDK.
const fb = require('flatbuffers');
const h = require('@freenetorg/freenet-stdlib/host-response');
const c = require('@freenetorg/freenet-stdlib/common');
const key = new h.DelegateKeyT(Array(32).fill(7), Array(32).fill(8));
const t = h.OutboundDelegateMsgType;
const payload = new c.ApplicationMessageT([11], [12], true);
const choices = [new h.ClientResponseT([13]), new h.ClientResponseT([14])];
const prompt = new h.RequestUserInputT(0x81234567, [15], choices);
const response = new h.DelegateResponseT(key, [
  new h.OutboundDelegateMsgT(t.common_ApplicationMessage, payload),
  new h.OutboundDelegateMsgT(t.RequestUserInput, prompt),
  new h.OutboundDelegateMsgT(t.ContextUpdated, new h.ContextUpdatedT([16])),
]);
const b = new fb.Builder(512);
b.finish(new h.HostResponseT(h.HostResponseType.DelegateResponse, response).pack(b));
console.log(Buffer.from(b.asUint8Array()).toString('hex'));
