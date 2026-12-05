import io
import json
import unittest
from http.client import HTTPException

from unittest.mock import Mock, patch
from roleshuttle.go_stage import DEFAULT_TASK_TIMEOUT, MAX_RESPONSE, GoStage, GoStreamLimitError, GoTerminalLength, parse_stream


def event(**values):
    return b"data: "+json.dumps(values).encode()+b"\n\n"


class GoStreamTests(unittest.TestCase):
    def test_complete_stream_requires_terminal_and_preserves_usage(self):
        signal=[]
        data=(event(id="go-123",model="fixture",choices=[{"delta":{"role":"assistant"}}])
              +event(id="go-123",model="fixture",choices=[{"delta":{"content":"part"}}])
              +event(id="go-123",model="fixture",choices=[{"delta":{"content":" two"}}])
              +event(id="go-123",model="fixture",choices=[{"finish_reason":"stop","delta":{}}])
              +event(id="go-123",model="fixture",choices=[],usage={"cost":0})
              +b"data: [DONE]\n\n")
        out=parse_stream(io.BytesIO(data),"fixture",signal.append)
        self.assertEqual(signal,["go-123"])
        self.assertEqual(out["choices"][0]["message"]["content"],"part two")
        self.assertEqual(out["usage"],{"cost":0})

    def test_four_mib_stream_boundary_preserves_terminal_result(self):
        terminal = (event(model="fixture", choices=[{"finish_reason": "stop"}], usage={"cost": 0})
                    + b"data: [DONE]\n\n")
        self.assertEqual(MAX_RESPONSE, 4 * 1024 * 1024)
        padding = b":" + b"x" * (MAX_RESPONSE - len(terminal) - 2) + b"\n"
        result = parse_stream(io.BytesIO(padding + terminal), "fixture", lambda _: None)
        self.assertEqual(result["usage"], {"cost": 0})

    def test_length_requires_model_identity_and_subscription_receipt_before_switch(self):
        started = {"id": "provider-completion", "model": "fixture",
                   "choices": [{"finish_reason": "length"}],
                   "usage": {"opencode": {"billing_source": "go-plus"}, "cost": 0}}
        with self.assertRaises(GoTerminalLength) as full:
            GoStage.validate_completion(started, "fixture")
        self.assertEqual(full.exception.receipt, {
            "response_id": "provider-completion", "finish_reason": "length",
            "billing_source": "go-plus", "balance_cost": 0,
        })
        for bad in ({"id": None}, {"id": "contains spaces"}, {"model": "other"}, {"usage": {}},
                    {"usage": {"opencode": {"billing_source": "go-plus"}, "cost": 1}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as rejected:
                GoStage.validate_completion({**started, **bad}, "fixture")
            self.assertNotIsInstance(rejected.exception, GoTerminalLength)

    def test_transport_distinguishes_size_deadline_and_socket_timeout(self):
        class Response(io.BytesIO):
            status = 200

            def getheader(self, name, default=None):
                return "text/event-stream" if name == "Content-Type" else default

        stage = GoStage("fixture-key")
        self.assertEqual(DEFAULT_TASK_TIMEOUT, 150)
        self.assertEqual(stage.task_timeout, 150)
        connection = Mock()
        with patch("roleshuttle.go_stage.HTTPSConnection", return_value=connection) as connect:
            connection.getresponse.return_value = Response(b"x" * (MAX_RESPONSE + 1))
            with self.assertRaisesRegex(GoStreamLimitError, "4 MiB") as size:
                stage.stream_request({}, "s", "fixture", lambda _: None, lambda: False)
            self.assertEqual(size.exception.reason, "size_limit")
            connect.assert_called_once_with("opencode.ai", timeout=150)

            connection.getresponse.return_value = Response()
            with patch("roleshuttle.go_stage.time.monotonic", side_effect=[0, 0, 150]):
                with self.assertRaisesRegex(GoStreamLimitError, "timed out") as deadline:
                    stage.stream_request({}, "s", "fixture", lambda _: None, lambda: False)
            self.assertEqual(deadline.exception.reason, "timeout")

            connection.getresponse.side_effect = TimeoutError
            with self.assertRaisesRegex(GoStreamLimitError, "timed out") as socket_error:
                stage.stream_request({}, "s", "fixture", lambda _: None, lambda: False)
            self.assertEqual(socket_error.exception.reason, "timeout")

    def test_incomplete_stream_is_never_a_result(self):
        data=event(id="go-123",model="fixture",choices=[{"delta":{"content":"partial"}}])
        with self.assertRaisesRegex(ValueError,"terminal"):
            parse_stream(io.BytesIO(data),"fixture",lambda _:None)

    def test_only_failure_before_post_is_reported_as_not_submitted(self):
        stage = GoStage("fixture-key")
        for step, error, reason in (
            ("connect", TimeoutError(), "connect_timeout"),
            ("connect", ConnectionRefusedError(), "connect_error"),
            ("request", TimeoutError(), None),
            ("request", ConnectionResetError(), None),
        ):
            with self.subTest(step=step, error=type(error).__name__):
                connection = Mock()
                getattr(connection, step).side_effect = error
                connection.getresponse.side_effect = HTTPException
                with patch("roleshuttle.go_stage.HTTPSConnection", return_value=connection):
                    with self.assertRaises(ValueError) as raised:
                        stage.stream_request({}, "s", "fixture", lambda _: None, lambda: False)
                connection.connect.assert_called_once()
                if reason:
                    connection.request.assert_not_called()
                    self.assertEqual(raised.exception.not_submitted_reason, reason)
                else:
                    connection.request.assert_called_once()
                    self.assertFalse(hasattr(raised.exception, "not_submitted_reason"))
                connection.close.assert_called_once()

    def test_stream_limit_preserves_matching_terminal_subscription_receipt(self):
        class Response(io.BytesIO):
            status = 200

            def getheader(self, name, default=None):
                return "text/event-stream" if name == "Content-Type" else default

        class TimedOutResponse(Response):
            def readline(self, *args):
                line = super().readline(*args)
                if not line:
                    raise TimeoutError
                return line

        identity = {"id": "go-fixture", "model": "fixture"}
        prefix = (event(**identity, choices=[{"delta": {"content": "patch"}}])
                  + event(**identity, choices=[{"finish_reason": "stop"}]))
        go_usage = {"cost": 0, "opencode": {"billing_source": "go"}}
        receipt = {"response_id": "go-fixture", "finish_reason": "stop",
                   "billing_source": "go", "balance_cost": 0}
        for usage_frame, expected in (
            (event(**identity, choices=[], usage=go_usage), receipt),
            (b"", None),
            (event(choices=[], usage=go_usage), None),
            (event(**identity, choices=[], usage={**go_usage, "cost": 1}), None),
        ):
            with self.subTest(usage_frame=usage_frame):
                connection = Mock()
                connection.getresponse.return_value = Response(prefix + usage_frame + b"x" * MAX_RESPONSE)
                with patch("roleshuttle.go_stage.HTTPSConnection", return_value=connection):
                    with self.assertRaises(GoStreamLimitError) as raised:
                        GoStage("fixture-key").stream_request({}, "s", "fixture", lambda _: None, lambda: False)
                self.assertEqual(raised.exception.reason, "size_limit")
                self.assertEqual(raised.exception.terminal_receipt, expected)
        connection = Mock()
        connection.getresponse.return_value = TimedOutResponse(prefix + event(**identity, choices=[], usage=go_usage))
        with patch("roleshuttle.go_stage.HTTPSConnection", return_value=connection):
            with self.assertRaises(GoStreamLimitError) as raised:
                GoStage("fixture-key").stream_request({}, "s", "fixture", lambda _: None, lambda: False)
        self.assertEqual(raised.exception.reason, "timeout")
        self.assertEqual(raised.exception.terminal_receipt, receipt)

    def test_model_mismatch_stops_before_active_confirmation(self):
        signal=[]
        data=event(id="go-123",model="other",choices=[{"delta":{"content":"invalid"}}])
        with self.assertRaises(ValueError):
            parse_stream(io.BytesIO(data),"fixture",signal.append)
        self.assertEqual(signal,[])

    def test_cancel_closes_only_active_socket_without_provider_ack(self):
        from threading import Event
        from unittest.mock import patch
        from roleshuttle.go_stage import GoClientDisconnected, GoStage
        stopped=Event()
        active=Event()
        log_id = "01a2195c-1234-7c21-97f9-000000000000"
        recorded = []
        frame=event(id="go-456",model="fixture",choices=[{"delta":{"content":"first"}}])
        class Socket:
            def shutdown(self,_):
                stopped.set()
        class Response(io.BytesIO):
            status=200
            def getheader(self, name, default=None):
                return {"x-opencode-log-id": log_id.upper(),
                        "Content-Type": "text/event-stream"}.get(name, default)
            def readline(self,*args):
                line=super().readline(*args)
                if not line:
                    if not stopped.wait(5):
                        raise ValueError("No local cancellation")
                return line
        class Connection:
            sock=Socket()
            def connect(self):
                pass
            def request(self,*args,**kwargs):
                pass
            def getresponse(self):
                return Response(frame)
            def close(self):
                pass
        stage=GoStage("fixture-key")
        with patch("roleshuttle.go_stage.HTTPSConnection",return_value=Connection()):
            with self.assertRaises(GoClientDisconnected) as raised:
                stage.stream_request({}, "s", "fixture", lambda _: active.set(), active.is_set,
                                     on_request=recorded.append)
        self.assertEqual(recorded, [log_id])
        self.assertEqual(raised.exception.response_id,"go-456")
        self.assertTrue(stopped.is_set())

    def test_normal_terminal_with_pending_cancel_preserves_result(self):
        from unittest.mock import patch
        from roleshuttle.go_stage import GoStage
        data=(event(id="go-789",model="fixture",choices=[{"delta":{"content":"full"}}])
              +event(id="go-789",model="fixture",choices=[{"delta":{},"finish_reason":"stop"}])
              +event(id="go-789",model="fixture",choices=[],usage={"cost":0})
              +b"data: [DONE]\n\n")
        class Response(io.BytesIO):
            status=200
            def getheader(self,*args):
                return "text/event-stream"
            def readline(self,*args):
                line=super().readline(*args)
                if b'"usage"' in line:
                    import time
                    time.sleep(.3)
                return line
        from unittest.mock import Mock
        connection=Mock()
        connection.getresponse.return_value=Response(data)
        stage=GoStage("fixture-key")
        with patch("roleshuttle.go_stage.HTTPSConnection",return_value=connection):
            response=stage.stream_request({},"s","fixture",lambda _:None,lambda: True)
        self.assertEqual(response["choices"][0]["message"]["content"],"full")
        connection.sock.shutdown.assert_not_called()

    def test_log_header_is_optional_and_recorded_even_for_failed_requests(self):
        from unittest.mock import Mock, patch
        from roleshuttle.go_stage import GoStage

        log_id = "01a2195c-1234-7c21-97f9-000000000000"
        for header, expected in ((log_id, [log_id]), ("", []), ("../invalid", [])):
            with self.subTest(header=header):
                recorded = []

                class Response(io.BytesIO):
                    status = 429

                    def getheader(self, name, default=None):
                        return header if name == "x-opencode-log-id" else default

                connection = Mock()
                connection.getresponse.return_value = Response()
                with patch("roleshuttle.go_stage.HTTPSConnection", return_value=connection):
                    with self.assertRaisesRegex(ValueError, "successful event stream"):
                        GoStage("fixture-key").stream_request(
                            {}, "s", "fixture", lambda _: None, lambda: False, on_request=recorded.append)
                self.assertEqual(recorded, expected)
