"""Check the Python adapter for node and delegate events."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, pocketpy, static, wasm


SOURCE = """
def process(data, params, ctx, event):
    if event == b"delegate":
        key = ctx.caller_key()
        ctx.set_secret(b"caller", key + data)
        return None
    if event == b"get":
        if ctx.succeeded():
            key = ctx.contract_id()
            return key + data
        return b"missing"
    if event == b"user":
        number = ctx.request_id()
        return data if number == 12 else b"wrong request"
    if event == b"node_started":
        last = ctx.down_since_ms()
        return b"known" if last >= 0 else b"unknown"
    if event == b"notification":
        ctx.set_secret(b"notice", data)
        return None
    if event != b"application":
        if ctx.succeeded():
            return event
        return b"error:" + data
    if data == b"caller":
        return ctx.get_secret(b"caller")
    if data == b"send":
        ctx.send_delegate(params, b"hello")
        return b"sent"
    if data == b"get":
        ctx.get_contract(params)
        return None
    if data == b"batch":
        ctx.reply(b"first")
        return b"second"
    if data == b"subscribe":
        ctx.subscribe(params)
        return None
    if data == b"unsubscribe":
        ctx.unsubscribe(params)
        return None
    if data == b"delta":
        ctx.delta_contract(params, b"!")
        return None
    if data == b"notice":
        if ctx.has_secret(b"notice"):
            return ctx.get_secret(b"notice")
        return b""
    if len(data) == 256:
        ctx.update_contract(params, data)
        return None
    if len(data) > 256:
        ctx.put_contract(data, b"test", params)
        return None
    if data == b"related":
        ctx.update_contract(params, data, b"")
        ctx.put_contract(data, b"", data, {params: data, data: None})
        ctx.delta_related(params, params, data)
        ctx.update_related(params, params, data)
        ctx.update_related(params, params, data, b"")
        return None
    if data == b"ask":
        ctx.ask(12, b"Choose", b"yes", b"no")
        return None
    if data == b"context":
        ctx.context_updated(data)
        return ctx.event_context()
    return event + data
"""
BACKGROUND = """
@background(installed=True, node_started=True, wakeups={"refresh": 120})
"""


class EventTests(unittest.TestCase):
    def test_build(self):
        for backend in (static, embedded, pocketpy):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                project = backend.create(Path(tmp) / "d", BACKGROUND + SOURCE,
                                         "delegate")
                code = (project / "src/lib.rs").read_text()
                self.assertIn("capabilities = [Background]", code)
                self.assertIn("lifecycle = [Installed, NodeStarted]", code)
                self.assertIn("wakeups = [r#refresh = 120]", code)
                self.assertIn("process_event(", code)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest_events(self):
        with TemporaryDirectory() as tmp:
            project = wasm.create(Path(tmp) / "d", "delegate",
                                  backend="pocketpy",
                                  source=BACKGROUND + SOURCE)
            code = wasm.build(project)
            self.assertIn(b"freenet-manifest", code)
            self.assertIn(b'"tag":"refresh"', code)
            self.assertIn(b"blueloveTH", code)

    def test_background_declarations(self):
        for options in ('installed=False', 'unknown=True',
                        'wakeups={"pulse": 59}', 'wakeups={"x": 604801}',
                        'wakeups={"x": 60, "x": 120}', 'wakeups={"a-b": 60}',
                        'wakeups={"self": 60}', 'wakeups={}', 'f()'):
            with self.subTest(options=options), self.assertRaises(ValueError):
                static.translate(f"@background({options})\n" + SOURCE,
                                 "delegate")

    def test_invalid_operations(self):
        for body in ('ctx.get_contract(42)', 'ctx.ask(b"id", b"no")',
                     'ctx.ask(0)', 'ctx.unsubscribe()', 't.reply(b"x")',
                     'ctx.send_delegate(p)', 'ctx.reply(payload=m)',
                     'ctx.put_contract(m,p,m,{p: True})',
                     'ctx.update_related(m,m)', 'ctx.delta_related(m,m)'):
            hook = f"def process(m,p,ctx,e): {body}; return None"
            with self.subTest(body=body), self.assertRaises(ValueError):
                static.translate(hook, "delegate")

    def test_callbacks_require_event_argument(self):
        hook = "def process(m,p,ctx): ctx.reply(m); return m"
        with self.assertRaises(ValueError):
            static.translate(hook, "delegate")
        with self.assertRaises(ValueError):
            pocketpy.translate(hook, "delegate")
        old = static.translate("def process(m,p,ctx): return m", "delegate")
        self.assertNotIn("process_event", old)
        self.assertNotIn("manifest(", static.translate(SOURCE, "delegate"))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1",
                         "Set FREENET_TEST_RUST=1 to run Cargo")
    def test_generated_events(self):
        for mode in ("static", "embedded"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                project = wasm.create(Path(tmp) / "d", "delegate",
                                      backend=mode, source=BACKGROUND + SOURCE)
                code = wasm.build(project)
                self.assertIn(b"freenet-manifest", code)
                self.assertIn(b'"tag":"refresh"', code)
                with (project / "src/lib.rs").open("a") as source:
                    source.write(RUST)
                subprocess.run(["cargo", "test", "--lib", "--locked"],
                               cwd=project, check=True)


RUST = """
#[test]
fn events() {
    use InboundDelegateMsg as In;
    let msg = In::Lifecycle(LifecycleEvent::NodeStarted {
        down_since_ms: Some(200),
    });
    let started = Event::read(&msg).unwrap();
    assert_eq!(started.kind, b"node_started");
    assert_eq!(started.down_since, Some(200));
    let installed = In::Lifecycle(LifecycleEvent::Installed);
    assert_eq!(Event::read(&installed).unwrap().kind, b"installed");
    let wakeup = In::WakeupFired { tag: b"refresh".to_vec() };
    assert_eq!(Event::read(&wakeup).unwrap().data, b"refresh");
    let deny = In::UnsubscribeContractResponse(UnsubscribeContractResponse {
        contract_id: ContractInstanceId::new([2; 32]),
        context: DelegateContext::default(),
        result: Err("denied".into()),
    });
    let status = Event::read(&deny).unwrap();
    assert_eq!(status.contract, &[2; 32]);
    assert_eq!(status.kind, b"unsubscribe");
    assert_eq!(status.data, b"denied");
    assert!(!status.success);
    let user = In::UserResponse(UserInputResponse {
        request_id: 12, response: ClientResponse::new(vec![8]),
        context: DelegateContext::default(),
    });
    let event = Event::read(&user).unwrap();
    assert_eq!(event.request_id, 12);
    assert_eq!(event.data, &[8]);
    assert!(matches!(ask(12, b"hello", vec![]),
                     Some(OutboundDelegateMsg::RequestUserInput(_))));
    assert!(ask(-1, b"", vec![]).is_none());
    assert!(ask(1, &[255], vec![]).is_none());
    assert!(context_updated(&vec![0; DelegateContext::MAX_SIZE]).is_none());
    assert!(send_delegate(&[0; 63], b"").is_none());
    assert!(contract_id(&[0; 31]).is_none());
    let id = ContractInstanceId::new([1; 32]);
    let related = vec![(id, None), (id, Some(vec![1].into()))];
    assert!(put_contract(b"", b"", b"", related).is_none());
    let req = put_contract(b"a", b"b", b"c", vec![(id, None)]).unwrap();
    let mut states = req.related_contracts.states();
    assert_eq!(states.next(), Some((&id, &None)));
    assert!(states.next().is_none());
}
"""
