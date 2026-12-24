"""Tests for the pure/local-only parts of TeikrClient.

These exercise construction, file polling, and graceful failure without a
live Teikr server -- there's no public endpoint to test against (unlike
Gutenberg/LibriVox/Wiktionary), so anything that requires a real socket
connection is out of scope here and left to manual verification against a
running server.
"""

import pytest

import extensions.teikr_client as teikr_client
from extensions.teikr_client import ImageGenerationType, TeikrClient


def make_client(**overrides):
    return TeikrClient(**{"host": "localhost", "port": 6000, "password": "secret", **overrides})


class TestClientId:
    """Teikr's only fallback for a run's origin is the peer host, which
    says nothing when both ends are on loopback."""

    def test_default_id_is_derived_and_named_for_this_app(self):
        client = make_client()
        assert client._client_id.startswith(teikr_client.CLIENT_NAME)

    def test_the_name_teikr_shows_is_unchanged(self):
        assert teikr_client.CLIENT_NAME == "spracherwerb"

    def test_default_id_is_stable_across_instances(self):
        assert make_client()._client_id == make_client()._client_id

    def test_a_given_id_wins(self):
        assert make_client(client_id="my-laptop")._client_id == "my-laptop"

    def test_a_given_id_is_trimmed_to_the_server_limit(self):
        client_id = make_client(client_id="x" * 200)._client_id
        assert len(client_id) == teikr_client.MAX_CLIENT_ID_LEN

    @pytest.mark.parametrize("blank", [None, "", "  "])
    def test_a_blank_id_falls_back_to_the_derived_one(self, blank):
        assert make_client(client_id=blank)._client_id.startswith(teikr_client.CLIENT_NAME)


class TestConnection:
    def test_uses_the_given_address_and_password(self, monkeypatch):
        calls = []
        monkeypatch.setattr(teikr_client, "Client",
                            lambda address, authkey: calls.append((address, authkey)))
        make_client(host="example.internal", port=1234).start()
        assert calls == [(("example.internal", 1234), b"secret")]

    def test_the_reachability_check_asks_the_same_server(self, monkeypatch):
        calls = []

        def refuse(address, authkey):
            calls.append((address, authkey))
            raise ConnectionRefusedError

        monkeypatch.setattr(teikr_client, "Client", refuse)
        assert make_client(host="example.internal", port=1234).is_reachable() is False
        assert calls == [(("example.internal", 1234), b"secret")]


class TestSendAttachesTheClientId:
    """Attached in send() rather than per command, so no message goes out
    anonymous -- including any command added later."""

    class FakeConn:
        def __init__(self):
            self.sent = []

        def send(self, msg):
            self.sent.append(msg)

        def recv(self):
            return "valid"

    def _client(self):
        client = make_client(client_id="test-client")
        client._conn = self.FakeConn()
        return client

    def test_dict_messages_carry_the_id(self):
        client = self._client()
        client.send({"command": "run"})
        assert client._conn.sent[0]["client_id"] == "test-client"

    def test_the_caller_dict_is_not_mutated(self):
        client = self._client()
        message = {"command": "run"}
        client.send(message)
        assert message == {"command": "run"}

    def test_an_explicit_id_in_the_message_is_left_alone(self):
        client = self._client()
        client.send({"command": "run", "client_id": "someone-else"})
        assert client._conn.sent[0]["client_id"] == "someone-else"

    def test_non_dict_messages_pass_through_unchanged(self):
        client = self._client()
        client.send(TeikrClient.COMMAND_VALIDATE)
        assert client._conn.sent == [TeikrClient.COMMAND_VALIDATE]


class TestValidateImageForType:
    def test_redo_prompt_raises_not_implemented(self):
        client = make_client()
        with pytest.raises(NotImplementedError):
            client.validate_image_for_type(ImageGenerationType.REDO_PROMPT, "some/image.png")

    def test_a_rejected_run_opens_no_connection(self, monkeypatch):
        client = make_client()
        started = []
        monkeypatch.setattr(client, "start", lambda *a, **k: started.append(True))
        with pytest.raises(NotImplementedError):
            client._run_internal(ImageGenerationType.REDO_PROMPT, "some/image.png")
        assert started == []

    def test_other_types_are_a_no_op(self):
        client = make_client()
        # Should not raise for any non-REDO_PROMPT type.
        client.validate_image_for_type(ImageGenerationType.REVERT_TO_SIMPLE_GEN, None)
        client.validate_image_for_type(ImageGenerationType.LAST_SETTINGS, None)


class TestCloseAndValidateConnection:
    class FakeConn:
        def __init__(self, response="valid", send_error=None):
            self.response = response
            self.send_error = send_error
            self.sent = []
            self.closed = 0

        def send(self, msg):
            if self.send_error is not None:
                raise self.send_error
            self.sent.append(msg)

        def recv(self):
            return self.response

        def close(self):
            self.closed += 1

    def test_close_twice_is_a_no_op(self):
        client = make_client()
        conn = self.FakeConn()
        client._conn = conn
        client.close()
        client.close()
        assert conn.sent == [TeikrClient.COMMAND_CLOSE_CONNECTION]
        assert conn.closed == 1
        assert client._conn is None

    def test_close_releases_the_socket_when_the_send_fails(self):
        client = make_client()
        conn = self.FakeConn(send_error=OSError("broken pipe"))
        client._conn = conn
        with pytest.raises(OSError):
            client.close()
        assert conn.closed == 1
        assert client._conn is None

    def test_failed_validation_reports_the_response_and_closes_once(self):
        client = make_client()
        conn = self.FakeConn(response="nope")
        client._conn = conn
        with pytest.raises(Exception, match="failed validation: nope"):
            client.validate_connection()
        assert conn.sent == [TeikrClient.COMMAND_VALIDATE,
                             TeikrClient.COMMAND_CLOSE_CONNECTION]
        assert conn.closed == 1

    def test_a_broken_connection_reports_the_original_error(self):
        client = make_client()
        conn = self.FakeConn(send_error=OSError("broken pipe"))
        client._conn = conn
        with pytest.raises(Exception, match="broken pipe"):
            client.validate_connection()
        assert conn.closed == 1


class TestWaitForFile:
    def test_returns_the_path_when_the_file_already_exists(self, tmp_path):
        client = make_client()
        target = tmp_path / "myword.png"
        target.write_bytes(b"fake-image-bytes")

        result = client._wait_for_file(str(tmp_path), "myword", timeout=5, poll_interval=0.1)

        assert result == str(target)

    def test_matches_any_recognized_image_extension(self, tmp_path):
        client = make_client()
        target = tmp_path / "myword.jpeg"
        target.write_bytes(b"fake-image-bytes")

        result = client._wait_for_file(str(tmp_path), "myword", timeout=5, poll_interval=0.1)

        assert result == str(target)

    def test_returns_none_when_the_file_never_appears(self, tmp_path):
        client = make_client()

        result = client._wait_for_file(str(tmp_path), "never_appears", timeout=0.3, poll_interval=0.1)

        assert result is None

    def test_does_not_match_a_different_filename(self, tmp_path):
        client = make_client()
        (tmp_path / "other_word.png").write_bytes(b"fake-image-bytes")

        result = client._wait_for_file(str(tmp_path), "myword", timeout=0.3, poll_interval=0.1)

        assert result is None


class TestGenerateImage:
    def test_returns_none_when_the_run_request_fails(self, monkeypatch, tmp_path):
        client = make_client()

        def boom(*args, **kwargs):
            raise Exception("connection refused")

        monkeypatch.setattr(client, "run", boom)

        result = client.generate_image("a prompt", str(tmp_path), "myword")

        assert result is None

    def test_polls_for_the_file_after_a_successful_run_request(self, monkeypatch, tmp_path):
        client = make_client()
        monkeypatch.setattr(client, "run", lambda *args, **kwargs: None)
        (tmp_path / "myword.png").write_bytes(b"fake-image-bytes")

        result = client.generate_image(
            "a prompt", str(tmp_path), "myword", timeout=5, poll_interval=0.1)

        assert result == str(tmp_path / "myword.png")
